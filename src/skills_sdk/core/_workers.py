"""Bound synchronous SDK work, including rejected submissions and late completions."""

from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from contextvars import copy_context
from threading import BoundedSemaphore, Lock


class WorkerUnavailable(RuntimeError):
    """The executor could not accept this submission."""


def _run_accepted[T](pending: Future[Callable[[], T]]) -> T:
    return pending.result()()


class BoundedWorkers:
    """Retire failed queues while keeping previously accepted work charged."""

    def __init__(self, capacity: int, prefix: str) -> None:
        self._capacity = capacity
        self._prefix = prefix
        self._lock = Lock()
        self.slots = BoundedSemaphore(capacity)
        self._pool: ThreadPoolExecutor | None = self._new_pool()

    def _new_pool(self) -> ThreadPoolExecutor:
        return ThreadPoolExecutor(max_workers=self._capacity, thread_name_prefix=self._prefix)

    def close(self) -> None:
        """Stop submissions without cancelling accepted operations."""
        with self._lock:
            if self._pool is not None:
                self._pool.shutdown(wait=False)
                self._pool = None

    def _enqueue[T](self, pending: Future[Callable[[], T]]) -> Future[T]:
        with self._lock:
            if self._pool is None:
                raise WorkerUnavailable("worker closed")
            try:
                return self._pool.submit(copy_context().run, _run_accepted, pending)
            except RuntimeError as error:
                # submit may enqueue before thread startup fails. Cancel the
                # placeholder and never add another item to that queue.
                self._pool.shutdown(wait=False)
                self._pool = self._new_pool()
                raise WorkerUnavailable("worker unavailable") from error

    def submit[T](self, work: Callable[[], T]) -> Future[T] | None:
        """Release a slot on rejection or completion, even if the caller stops waiting."""
        if not self.slots.acquire(blocking=False):
            return None
        pending = Future[Callable[[], T]]()
        future = None
        try:
            future = self._enqueue(pending)
            future.add_done_callback(lambda _: self.slots.release())
            pending.set_result(work)
            return future
        finally:
            if future is None:
                pending.cancel()
                self.slots.release()
