"""Keep rejected work out of synchronous SDK checks, including on thread startup failure."""

from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from contextvars import copy_context
from threading import BoundedSemaphore


class WorkerUnavailable(RuntimeError):
    """The executor could not accept this submission."""


def _enqueue[T](executor: ThreadPoolExecutor, pending: Future[Callable[[], T]]) -> Future[T]:
    # A pool can enqueue an item before raising on thread start. A rejected
    # submission must never receive the operation, even if a later retry drains it.
    def run() -> T:
        operation = pending.result()
        return operation()

    try:
        return executor.submit(copy_context().run, run)
    except RuntimeError as error:
        raise WorkerUnavailable("worker unavailable") from error


def submit_bounded[T](pool: ThreadPoolExecutor, slots: BoundedSemaphore, work: Callable[[], T]) -> Future[T] | None:
    """Release capacity on rejection or completion, even if the caller stops waiting."""
    if not slots.acquire(blocking=False):
        return None
    pending = Future[Callable[[], T]]()
    future = None
    try:
        future = _enqueue(pool, pending)
        future.add_done_callback(lambda _: slots.release())
        pending.set_result(work)
        return future
    finally:
        if future is None:
            pending.cancel()
            slots.release()
