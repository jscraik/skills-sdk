"""Check Python source structure, typing, imports, and suppression comments."""

from __future__ import annotations

import ast
import io
import tokenize
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path

MIN_MODULE_LINES = 150
MAX_MODULE_LINES = 500
MAX_FUNCTION_LINES = 15
MAX_CONTROL_DEPTH = 3
MAX_FUNCTION_COMPLEXITY = 5
MAX_PUBLIC_PARAMETERS = 5
FUNCTION_NODES = (ast.FunctionDef, ast.AsyncFunctionDef)
SCOPE_NODES = (*FUNCTION_NODES, ast.ClassDef, ast.Lambda)
CONTROL_BLOCKS = (ast.If, ast.For, ast.AsyncFor, ast.While, ast.With, ast.AsyncWith, ast.Try, ast.TryStar, ast.Match)
DECISIONS = (ast.If, ast.IfExp, ast.For, ast.AsyncFor, ast.While, ast.ExceptHandler)
SUPPRESSION_FRAGMENTS = (
    "type:" + " ignore",
    "pyright:" + " ignore",
    "mypy: ignore-errors",
    "mypy: disable-error-code",
    "noqa",
    "pylint:" + " disable",
    "pragma:" + " no cover",
    "fmt:" + " off",
    "fmt:" + " skip",
)


CORE_FORBIDDEN_IMPORTS = (
    "skills_sdk.adapters",
    "skills_sdk.cli",
    "skills_sdk.distribution",
    "skills_sdk.evaluation",
    "skills_sdk.host",
    "skills_sdk.host_adapters",
    "skills_sdk.intake",
    "skills_sdk.lifecycle",
    "skills_sdk.packaging",
    "skills_sdk.providers",
    "skills_sdk.validation",
)
FORBIDDEN_IMPORTS_BY_LAYER = {
    "core": CORE_FORBIDDEN_IMPORTS,
    "models": CORE_FORBIDDEN_IMPORTS,
    "validation": (
        "skills_sdk.cli",
        "skills_sdk.distribution",
        "skills_sdk.evaluation",
        "skills_sdk.host",
        "skills_sdk.host_adapters",
        "skills_sdk.intake",
        "skills_sdk.lifecycle",
        "skills_sdk.packaging",
    ),
    "intake": (
        "skills_sdk.cli",
        "skills_sdk.distribution",
        "skills_sdk.host",
        "skills_sdk.host_adapters",
        "skills_sdk.lifecycle",
        "skills_sdk.packaging",
    ),
    "packaging": (
        "skills_sdk.cli",
        "skills_sdk.distribution",
        "skills_sdk.host",
        "skills_sdk.host_adapters",
        "skills_sdk.lifecycle",
    ),
    "distribution": (
        "skills_sdk.cli",
        "skills_sdk.host",
        "skills_sdk.host_adapters",
        "skills_sdk.lifecycle",
        "skills_sdk.providers",
    ),
    "lifecycle": (
        "skills_sdk.cli",
        "skills_sdk.host",
        "skills_sdk.host_adapters",
        "skills_sdk.providers",
    ),
    "evaluation": (
        "skills_sdk.cli",
        "skills_sdk.distribution",
        "skills_sdk.host",
        "skills_sdk.host_adapters",
        "skills_sdk.lifecycle",
    ),
    "host": (
        "skills_sdk.cli",
        "skills_sdk.distribution",
        "skills_sdk.lifecycle",
        "skills_sdk.packaging",
    ),
}


@dataclass(frozen=True)
class Finding:
    path: str
    line: int
    code: str
    message: str

    def render(self) -> str:
        return f"{self.path}:{self.line}: {self.code}: {self.message}"


def _iter_files(root: Path, directories: Sequence[str], suffixes: tuple[str, ...]) -> Iterable[Path]:
    for directory in directories:
        yield from _files_with_suffixes(root / directory, suffixes)


def _files_with_suffixes(directory: Path, suffixes: tuple[str, ...]) -> Iterable[Path]:
    if directory.is_dir():
        yield from sorted(path for path in directory.rglob("*") if path.is_file() and path.suffix in suffixes)


def _relative(root: Path, path: Path) -> str:
    return path.relative_to(root).as_posix()


def _suppression_findings(relative: str, content: str) -> list[Finding]:
    findings: list[Finding] = []
    try:
        for token in tokenize.generate_tokens(io.StringIO(content).readline):
            if token.type == tokenize.COMMENT:
                findings.extend(_comment_findings(relative, token))
    except (IndentationError, tokenize.TokenError) as error:
        findings.append(Finding(relative, 1, "tokenize", str(error)))
    return findings


def _comment_findings(relative: str, token: tokenize.TokenInfo) -> Iterable[Finding]:
    normalized = token.string.casefold()
    for fragment in SUPPRESSION_FRAGMENTS:
        if fragment in normalized:
            yield Finding(relative, token.start[0], "suppression", f"forbidden comment contains {fragment!r}")


def _annotation_missing(argument: ast.arg) -> bool:
    return argument.annotation is None and argument.arg not in {"self", "cls"}


def _qualified_name(node: ast.expr) -> str | None:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        owner = _qualified_name(node.value)
        return f"{owner}.{node.attr}" if owner else node.attr
    if isinstance(node, ast.Call):
        return _qualified_name(node.func)
    return None


def _module_aliases(tree: ast.AST, module: str) -> Iterable[str]:
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            yield from _aliases_for(node.names, module)


def _member_aliases(tree: ast.AST, module: str, member: str) -> Iterable[str]:
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module == module:
            yield from _aliases_for(node.names, member)


def _aliases_for(aliases: list[ast.alias], name: str) -> Iterable[str]:
    return (alias.asname or alias.name for alias in aliases if alias.name == name)


def _suppression_decorator_names(tree: ast.AST) -> set[str]:
    modules = {"typing", *_module_aliases(tree, "typing")}
    return {*(f"{module}.no_type_check" for module in modules), *_member_aliases(tree, "typing", "no_type_check")}


def _xfail_decorator_names(tree: ast.AST) -> set[str]:
    modules = {"pytest", *_module_aliases(tree, "pytest")}
    marks = {*(f"{module}.mark" for module in modules), *_member_aliases(tree, "pytest", "mark")}
    return {f"{mark}.xfail" for mark in marks}


def _broad_exception_names(tree: ast.AST) -> set[str]:
    names = {"BaseException", "Exception"}
    modules = {"builtins", *_module_aliases(tree, "builtins")}
    for exception in ("BaseException", "Exception"):
        names.update(f"{module}.{exception}" for module in modules)
        names.update(_member_aliases(tree, "builtins", exception))
    return names


def _public_function_findings(relative: str, node: ast.FunctionDef | ast.AsyncFunctionDef) -> Iterable[Finding]:
    if node.name.startswith("_"):
        return
    for message in _missing_annotations(node):
        yield Finding(relative, node.lineno, "public-typing", message)
    parameter_count = len(_named_parameters(node.args)) + int(node.args.vararg is not None)
    parameter_count += int(node.args.kwarg is not None)
    if parameter_count > MAX_PUBLIC_PARAMETERS:
        yield Finding(
            relative, node.lineno, "public-parameters", f"{parameter_count} parameters exceeds {MAX_PUBLIC_PARAMETERS}"
        )


def _named_parameters(arguments: ast.arguments) -> list[ast.arg]:
    return [*arguments.posonlyargs, *arguments.args, *arguments.kwonlyargs]


def _missing_annotations(node: ast.FunctionDef | ast.AsyncFunctionDef) -> Iterable[str]:
    if _missing_parameter_annotations(node.args):
        yield "public parameters require annotations"
    if node.args.kwarg and not node.args.kwarg.annotation:
        yield "public keyword parameters require annotations"
    if node.returns is None:
        yield "public return type is required"


def _missing_parameter_annotations(arguments: ast.arguments) -> bool:
    if arguments.vararg and arguments.vararg.annotation is None:
        return True
    return any(_annotation_missing(argument) for argument in _named_parameters(arguments))


def _function_body_nodes(node: ast.AST) -> Iterable[ast.AST]:
    if not isinstance(node, SCOPE_NODES):
        yield node
        for child in ast.iter_child_nodes(node):
            yield from _function_body_nodes(child)


def _irrefutable_pattern(pattern: ast.pattern) -> bool:
    if isinstance(pattern, ast.MatchAs):
        return pattern.pattern is None or _irrefutable_pattern(pattern.pattern)
    if isinstance(pattern, ast.MatchOr):
        return any(_irrefutable_pattern(option) for option in pattern.patterns)
    return False


def _decision_count(node: ast.AST) -> int:
    if isinstance(node, ast.BoolOp):
        return len(node.values) - 1
    if isinstance(node, ast.comprehension):
        return 1 + len(node.ifs)
    if isinstance(node, ast.match_case):
        return int(not _irrefutable_pattern(node.pattern)) + int(node.guard is not None)
    return int(isinstance(node, DECISIONS))


def _is_elif(node: ast.AST, parent: ast.AST) -> bool:
    return isinstance(node, ast.If) and isinstance(parent, ast.If) and node.col_offset == parent.col_offset


def _control_depth(node: ast.AST, parent: ast.AST, depth: int) -> int:
    if isinstance(node, SCOPE_NODES):
        return depth
    depth += int(isinstance(node, CONTROL_BLOCKS) and not _is_elif(node, parent))
    return max((_control_depth(child, node, depth) for child in ast.iter_child_nodes(node)), default=depth)


def _function_style_findings(relative: str, node: ast.FunctionDef | ast.AsyncFunctionDef) -> Iterable[Finding]:
    size = (node.end_lineno or node.lineno) - node.lineno + 1
    depth = max(_control_depth(statement, node, 0) for statement in node.body)
    complexity = _cyclomatic_complexity(node)
    for code, label, actual, maximum in (
        ("function-size", "lines", size, MAX_FUNCTION_LINES),
        ("function-depth", "control-flow depth", depth, MAX_CONTROL_DEPTH),
        ("function-complexity", "cyclomatic complexity", complexity, MAX_FUNCTION_COMPLEXITY),
    ):
        if actual > maximum:
            yield Finding(relative, node.lineno, code, f"{node.name}: {label} {actual} exceeds {maximum}")


def _cyclomatic_complexity(node: ast.FunctionDef | ast.AsyncFunctionDef) -> int:
    return 1 + sum(_decision_count(child) for statement in node.body for child in _function_body_nodes(statement))


def _import_targets(node: ast.Import | ast.ImportFrom, relative: str) -> tuple[str, ...]:
    if isinstance(node, ast.Import):
        return tuple(alias.name for alias in node.names)
    return _from_import_targets(node, _import_base(node, relative))


def _from_import_targets(node: ast.ImportFrom, base: str) -> tuple[str, ...]:
    prefix = f"{base}." if base else ""
    targets = tuple(f"{prefix}{alias.name}" for alias in node.names if alias.name != "*")
    return targets or (base,)


def _import_base(node: ast.ImportFrom, relative: str) -> str:
    module = node.module or ""
    if node.level == 0:
        return module
    containing_package = Path(relative).with_suffix("").parts[1:-1]
    retained_parts = max(0, len(containing_package) - node.level + 1)
    target_parts = (*containing_package[:retained_parts], *module.split("."))
    return ".".join(part for part in target_parts if part)


def _forbidden_imports(relative: str) -> tuple[str, ...]:
    """Read the layer rules for paths inside the SDK package."""
    prefix, has_package, package_path = relative.partition("src/skills_sdk/")
    if prefix or not has_package:
        return ()
    layer, separator, _ = package_path.partition("/")
    return FORBIDDEN_IMPORTS_BY_LAYER.get(layer, ()) if separator else ()


def _forbids_root_sdk_import(relative: str) -> bool:
    return relative.startswith(("src/skills_sdk/core/", "src/skills_sdk/models/", "src/skills_sdk/validation/"))


def _catches_broad_exception(node: ast.expr | None, broad_names: set[str]) -> bool:
    if node is None:
        return True
    if isinstance(node, ast.Tuple):
        return any(_catches_broad_exception(item, broad_names) for item in node.elts)
    return _qualified_name(node) in broad_names


def _python_findings(root: Path, path: Path) -> list[Finding]:
    relative = _relative(root, path)
    content = path.read_text(encoding="utf-8")
    findings = _suppression_findings(relative, content)
    line_count = len(content.splitlines())
    try:
        tree = ast.parse(content, filename=relative)
    except SyntaxError as error:
        findings.extend(_module_size_findings(relative, line_count))
        return [*findings, Finding(relative, error.lineno or 1, "syntax", error.msg)]
    findings.extend(_module_size_findings(relative, line_count, _allows_short_module(path, tree)))
    findings.extend(_syntax_tree_findings(relative, tree))
    findings.extend(_dependency_findings(relative, tree))
    return findings


def _module_size_findings(relative: str, line_count: int, allows_short_module: bool = False) -> Iterable[Finding]:
    minimum = 0 if allows_short_module else MIN_MODULE_LINES
    if not minimum <= line_count <= MAX_MODULE_LINES:
        yield Finding(relative, 1, "module-size", f"{line_count} lines outside {minimum}-{MAX_MODULE_LINES}")


def _allows_short_module(path: Path, tree: ast.Module) -> bool:
    statements = tree.body[1:] if ast.get_docstring(tree) is not None else tree.body
    if not statements:
        return path.name == "__init__.py"
    return _only_reexports(statements)


def _only_reexports(statements: list[ast.stmt]) -> bool:
    imports = _import_statements(statements)
    if not imports or len(statements) != len(imports) + 1:
        return False
    exports = _literal_exports(statements[-1])
    return bool(exports) and exports <= _bound_import_names(imports)


def _import_statements(statements: list[ast.stmt]) -> list[ast.Import | ast.ImportFrom]:
    return [statement for statement in statements if isinstance(statement, (ast.Import, ast.ImportFrom))]


def _bound_import_names(imports: list[ast.Import | ast.ImportFrom]) -> set[str]:
    return {alias.asname or alias.name.partition(".")[0] for statement in imports for alias in statement.names}


def _literal_exports(statement: ast.stmt) -> set[str]:
    if not isinstance(statement, ast.Assign) or len(statement.targets) != 1:
        return set()
    target = statement.targets[0]
    if not isinstance(target, ast.Name) or target.id != "__all__":
        return set()
    return _literal_export_names(statement.value)


def _literal_export_names(value: ast.expr) -> set[str]:
    if not isinstance(value, (ast.List, ast.Tuple)):
        return set()
    names = {name for element in value.elts if (name := _export_name(element)) is not None}
    return names if len(names) == len(value.elts) else set()


def _export_name(value: ast.expr) -> str | None:
    if isinstance(value, ast.Constant) and isinstance(value.value, str) and value.value.isidentifier():
        return value.value
    return None


def _syntax_tree_findings(relative: str, tree: ast.AST) -> Iterable[Finding]:
    broad_exception_names = _broad_exception_names(tree)
    suppression_decorators = _suppression_decorator_names(tree)
    xfail_decorators = _xfail_decorator_names(tree)
    for node in ast.walk(tree):
        if isinstance(node, FUNCTION_NODES):
            yield from _public_function_findings(relative, node)
            yield from _function_style_findings(relative, node)
        if isinstance(node, (*FUNCTION_NODES, ast.ClassDef)):
            yield from _decorator_findings(relative, node, suppression_decorators, xfail_decorators)
        else:
            yield from _statement_findings(relative, node, broad_exception_names)


def _statement_findings(relative: str, node: ast.AST, broad_exceptions: set[str]) -> Iterable[Finding]:
    if isinstance(node, ast.Global):
        yield Finding(relative, node.lineno, "global-state", "global declarations are forbidden")
    elif isinstance(node, ast.ExceptHandler) and _catches_broad_exception(node.type, broad_exceptions):
        yield Finding(relative, node.lineno, "broad-except", "catch a specific exception")


def _decorator_findings(
    relative: str,
    node: ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef,
    suppression_decorators: set[str],
    xfail_decorators: set[str],
) -> Iterable[Finding]:
    names = {_qualified_name(decorator) for decorator in node.decorator_list}
    if names & suppression_decorators:
        yield Finding(relative, node.lineno, "suppression", "no_type_check decorators are forbidden")
    elif names & xfail_decorators:
        yield Finding(relative, node.lineno, "suppression", "pytest xfail decorators are forbidden")


def _dependency_findings(relative: str, tree: ast.AST) -> Iterable[Finding]:
    forbidden = _forbidden_imports(relative)
    child_prefixes = tuple(f"{namespace}." for namespace in forbidden)
    if _forbids_root_sdk_import(relative):
        forbidden = (*forbidden, "skills_sdk")
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            yield from _import_findings(relative, node, forbidden, child_prefixes)


def _import_findings(
    relative: str, node: ast.Import | ast.ImportFrom, forbidden: tuple[str, ...], child_prefixes: tuple[str, ...]
) -> Iterable[Finding]:
    for target in _import_targets(node, relative):
        if target in forbidden or target.startswith(child_prefixes):
            yield Finding(relative, node.lineno, "dependency-direction", f"forbidden import {target!r}")
