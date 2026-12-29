"""Call graph construction, Tarjan SCC discovery, and cross-module project resolution."""

from __future__ import annotations

import ast
import posixpath
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from ._content_dataflow_expr import (
    _AST_MATCH_BINDING_TYPES,
    _AST_MATCH_TYPES,
    _call_name,
    _collect_match_pattern_names,
    _extract_attr_chain,
    _subscript_root_name,
    collect_assigned_and_mutated_names,
)
from ._content_dataflow_lattice import (
    _MUTATING_METHODS,
    AbstractVal,
    CallEdge,
    CallGraph,
    ContentInferenceRecord,
    ContentReferenceLocation,
)
from .content import ContentDef, ContentType
from .decompiler.content_resolver import allowed_content_types_for_call_arg

_MAX_SCC_ITERATIONS = 8


@dataclass(frozen=True)
class _ParamSink:
    """Content-typed call sink inside a function depending on parameters."""

    opcode: str
    arg_expr: str
    arg_val: AbstractVal
    allowed: tuple[ContentType, ...] | None
    loc: ContentReferenceLocation
    is_direct_lookup: bool = False


@dataclass(frozen=True)
class _FunctionSummary:
    """Reusable summary of a module-level function's content & return behavior."""

    name: str
    param_names: tuple[str, ...]
    default_vals: tuple[AbstractVal | None, ...]
    has_vararg: bool
    has_kwarg: bool
    global_writes: tuple[str, ...]
    is_recursive: bool
    return_val: AbstractVal
    param_sinks: tuple[_ParamSink, ...]
    static_content_refs: tuple[tuple[ContentDef, ContentReferenceLocation], ...]
    static_unknowns: tuple[
        tuple[str, str, str, ContentReferenceLocation, tuple[ContentDef, ...]], ...
    ]
    static_inferences: tuple[ContentInferenceRecord, ...]
    iteration_count: int = 1


class _SummaryCollectorAcc:
    """Local accumulator used while computing a function summary."""

    def __init__(self) -> None:
        self.content_refs: list[tuple[ContentDef, ContentReferenceLocation]] = []
        self.unknowns: list[
            tuple[str, str, str, ContentReferenceLocation, tuple[ContentDef, ...]]
        ] = []
        self.inferences: list[ContentInferenceRecord] = []

    def add_content(self, cdef: ContentDef, loc: ContentReferenceLocation) -> None:
        self.content_refs.append((cdef, loc))

    def add_unknown(
        self,
        token: str,
        reason: str,
        message: str,
        loc: ContentReferenceLocation,
        candidates: tuple[ContentDef, ...] = (),
    ) -> None:
        self.unknowns.append((token, reason, message, loc, candidates))

    def add_inference(self, record: ContentInferenceRecord) -> None:
        self.inferences.append(record)


def _tarjan_sccs(
    nodes: Sequence[str],
    adj: dict[str, set[str]],
) -> tuple[tuple[tuple[str, ...], ...], set[str]]:
    """Return SCCs in bottom-up topological order and set of recursive function names."""
    index_counter = 0
    indices: dict[str, int] = {}
    lowlink: dict[str, int] = {}
    stack: list[str] = []
    on_stack: set[str] = set()
    sccs: list[tuple[str, ...]] = []
    recursive: set[str] = set()

    def _strongconnect(v: str) -> None:
        nonlocal index_counter
        indices[v] = index_counter
        lowlink[v] = index_counter
        index_counter += 1
        stack.append(v)
        on_stack.add(v)

        for w in sorted(adj.get(v, ())):
            if w not in indices:
                _strongconnect(w)
                lowlink[v] = min(lowlink[v], lowlink[w])
            elif w in on_stack:
                lowlink[v] = min(lowlink[v], indices[w])

        if lowlink[v] == indices[v]:
            comp: list[str] = []
            while True:
                w = stack.pop()
                on_stack.remove(w)
                comp.append(w)
                if w == v:
                    break
            comp_tuple = tuple(sorted(comp))
            sccs.append(comp_tuple)
            if len(comp_tuple) > 1 or (v in adj.get(v, ())):
                recursive.update(comp_tuple)

    for n in nodes:
        if n not in indices:
            _strongconnect(n)

    return tuple(sccs), recursive


def _collect_direct_calls_in_stmts(
    stmts: Sequence[ast.stmt],
    *,
    skip_nested_defs: bool = True,
) -> list[ast.Call]:
    calls: list[ast.Call] = []

    def _walk_node(node: ast.AST) -> None:
        if skip_nested_defs and isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            return
        if isinstance(node, ast.Call):
            calls.append(node)
        for child in ast.iter_child_nodes(node):
            _walk_node(child)

    for stmt in stmts:
        _walk_node(stmt)
    return calls


def build_call_graph(source_or_tree: str | ast.Module) -> CallGraph:
    """Build an intra-module static CallGraph with Tarjan SCC decomposition."""
    tree = (
        ast.parse(source_or_tree)
        if isinstance(source_or_tree, str)
        else source_or_tree
    )
    fn_counts: dict[str, int] = {}
    fn_defs: dict[str, ast.FunctionDef] = {}
    rebound_names: set[str] = set()
    for stmt in tree.body:
        if isinstance(stmt, ast.FunctionDef):
            fn_counts[stmt.name] = fn_counts.get(stmt.name, 0) + 1
            fn_defs[stmt.name] = stmt
        else:
            rebound_names.update(collect_assigned_and_mutated_names([stmt]))

    unique_fns: dict[str, ast.FunctionDef] = {
        name: fdef
        for name, fdef in fn_defs.items()
        if fn_counts[name] == 1 and name not in rebound_names
    }
    fn_order = tuple(unique_fns.keys())
    adj: dict[str, set[str]] = {name: set() for name in fn_order}
    edges: list[CallEdge] = []

    def _scan_scope(caller_name: str, stmts: Sequence[ast.stmt], shadowed: set[str]) -> None:
        for call in _collect_direct_calls_in_stmts(stmts, skip_nested_defs=True):
            line = getattr(call, "lineno", 1)
            cname = _call_name(call.func)
            if (
                isinstance(call.func, ast.Name)
                and cname is not None
                and cname in unique_fns
                and cname not in shadowed
            ):
                adj.setdefault(caller_name, set()).add(cname)
                edges.append(CallEdge(caller=caller_name, callee=cname, line=line, resolved=True))
            elif cname is not None:
                # Exclude known Mindustry intrinsics/lookup/mutating methods from unresolved user-call edges
                if (
                    isinstance(call.func, ast.Attribute)
                    and isinstance(call.func.value, ast.Name)
                    and (
                        call.func.value.id == "lookup"
                        or call.func.attr in _MUTATING_METHODS
                        or allowed_content_types_for_call_arg(cname, 0, len(call.args)) is not None
                    )
                ):
                    continue
                if allowed_content_types_for_call_arg(cname, 0, len(call.args)) is not None:
                    continue
                if cname in ("print", "format", "printchar", "select"):
                    continue
                edges.append(CallEdge(caller=caller_name, callee=cname, line=line, resolved=False))
            else:
                edges.append(CallEdge(caller=caller_name, callee="<dynamic>", line=line, resolved=False))

    mod_shadowed: set[str] = set()
    _scan_scope("<module>", tree.body, mod_shadowed)
    for fname, fdef in unique_fns.items():
        param_and_local = {a.arg for a in fdef.args.args} | collect_assigned_and_mutated_names(fdef.body)
        _scan_scope(fname, fdef.body, param_and_local)

    sccs, recursive = _tarjan_sccs(fn_order, adj)
    return CallGraph(
        functions=fn_order,
        edges=tuple(edges),
        sccs=sccs,
        recursive_functions=tuple(sorted(recursive)),
    )


# ---------------------------------------------------------------------------
# Static Cross-Module Resolver & Unified Project Call Graph
# ---------------------------------------------------------------------------

_STDLIB_MODULES: frozenset[str] = sys.stdlib_module_names


@dataclass(frozen=True)
class _ResolvedBinding:
    """Resolved static import binding inside a module or function scope."""

    kind: str  # "function", "constant", "module", "unresolved"
    local_name: str
    target_module: str
    target_symbol: str | None = None
    import_loc: ContentReferenceLocation | None = None
    import_expr: str = ""
    reason: str = ""


@dataclass(frozen=True)
class _ConditionalBinding:
    """Merged conditional binding with multiple static target candidates."""

    local_name: str
    bindings: tuple[_ResolvedBinding, ...]


_CONDITIONAL_UNBOUND = object()


@dataclass(frozen=True)
class _RawImportRecord:
    """AST-free representation of a static import statement."""

    stmt_key: tuple[int, int]
    is_from: bool
    module: str | None
    level: int
    names: tuple[tuple[str, str | None], ...]
    line: int
    col: int
    end_line: int | None
    end_col: int | None
    scope_fn: str | None
    unconditional: bool
    is_type_checking: bool
    expr_text: str


@dataclass(frozen=True)
class _RawCallRecord:
    """AST-free representation of a static call expression."""

    parts: tuple[str, ...] | None
    call_name: str | None
    n_args: int
    is_lookup_attr: bool
    is_mutating_attr: bool
    is_dynamic_import: bool
    line: int


@dataclass(frozen=True)
class _ImportOp:
    import_idx: int


@dataclass(frozen=True)
class _AssignOp:
    names: tuple[str, ...]


@dataclass(frozen=True)
class _CallOp:
    call: _RawCallRecord


@dataclass(frozen=True)
class _IfOp:
    then_ops: tuple[Any, ...]
    else_ops: tuple[Any, ...]


@dataclass(frozen=True)
class _BranchOp:
    sub_ops: tuple[tuple[Any, ...], ...]


@dataclass(frozen=True)
class _LocalModuleStaticData:
    """AST-free purely local static summary of a single Python file."""

    rel_path: str
    module_id: str
    is_package: bool
    pkg_parts: tuple[str, ...]
    fn_names: tuple[str, ...]
    const_candidates: tuple[str, ...]
    rebound_names: tuple[str, ...]
    static_all: tuple[str, ...] | None
    type_checking_names: tuple[str, ...]
    raw_imports: tuple[_RawImportRecord, ...]
    top_ops: tuple[Any, ...]
    fn_ops: tuple[tuple[str, tuple[Any, ...]], ...]
    fn_assigned: tuple[tuple[str, tuple[str, ...]], ...]
    fn_globals: tuple[tuple[str, tuple[str, ...]], ...]
    fn_local_import_names: tuple[tuple[str, tuple[str, ...]], ...]
    fn_params: tuple[tuple[str, tuple[str, ...]], ...] = ()


@dataclass
class _ModuleStaticInfo:
    """Static module inventory built strictly from AST and project paths."""

    module_id: str
    rel_path: str
    tree: ast.Module | None
    is_package: bool
    pkg_parts: tuple[str, ...]
    unique_fns: dict[str, ast.FunctionDef]
    const_candidates: set[str]
    rebound_names: set[str]
    name_bindings: dict[str, _ResolvedBinding]
    prefix_bindings: dict[tuple[str, ...], _ResolvedBinding]
    import_edges: list[CallEdge]
    local_import_scopes: dict[str, tuple[dict[str, _ResolvedBinding], dict[tuple[str, ...], _ResolvedBinding]]]
    fn_names: frozenset[str] = frozenset()
    static_all: tuple[str, ...] | None = None
    type_checking_names: frozenset[str] = frozenset()
    stmt_imports: dict[tuple[int, int], list[_ResolvedBinding]] = field(default_factory=dict)
    stmt_prefix_imports: dict[tuple[int, int], dict[tuple[str, ...], _ResolvedBinding]] = field(default_factory=dict)
    stmt_unbound_names: dict[tuple[int, int], set[str]] = field(default_factory=dict)
    fn_assigned_map: dict[str, frozenset[str]] = field(default_factory=dict)
    fn_globals_map: dict[str, frozenset[str]] = field(default_factory=dict)
    fn_local_import_names_map: dict[str, frozenset[str]] = field(default_factory=dict)
    fn_params_map: dict[str, frozenset[str]] = field(default_factory=dict)
    static_data: _LocalModuleStaticData | None = None


@dataclass
class _ProjectModuleResolution:
    """Resolved module table, import bindings, and cross-module call graph."""

    modules_by_id: dict[str, _ModuleStaticInfo]
    mod_by_rel_path: dict[str, str]
    ambiguous_modules: set[str]
    call_graph: CallGraph
    fn_key_to_loc: dict[str, tuple[str, str]]  # canonical_fn_id -> (module_id, fn_name)
    resolved_import_deps: dict[str, set[str]]  # caller_mod_id -> set of imported/called project mod_ids
    missing_import_specs: dict[str, tuple[tuple[str, str], ...]]  # caller_mod_id -> sorted (target, reason)
    incoming_callers: dict[str, set[str]]  # callee_mod_id -> set of caller_mod_ids
    call_edges_by_caller: dict[str, tuple[str, ...]] = field(default_factory=dict)
    modules_with_sinks: frozenset[str] = frozenset()


def _attach_module_tree(info: _ModuleStaticInfo, tree: ast.Module) -> None:
    """Attach an AST module to *info* and index its unique top-level functions."""
    info.tree = tree
    if info.fn_names:
        fns: dict[str, ast.FunctionDef] = {}
        for stmt in tree.body:
            if isinstance(stmt, ast.FunctionDef) and stmt.name in info.fn_names:
                fns[stmt.name] = stmt
        info.unique_fns = fns


def _rel_path_to_module_id(rel_path: str) -> tuple[str, bool, tuple[str, ...]]:
    clean = rel_path.replace("\\", "/")
    if ".." in clean:
        clean = posixpath.normpath(clean)
    parts = [p for p in clean.split("/") if p and p != "."]
    if not parts:
        return ("<module>", False, ())
    if parts[-1] == "__init__.py" and len(parts) > 1:
        mod_parts = tuple(parts[:-1])
        return (".".join(mod_parts), True, mod_parts)
    parts[-1] = parts[-1].removesuffix(".py")
    if not parts[-1]:
        return ("<module>", False, ())
    if parts[-1] == "__init__" and len(parts) > 1:
        mod_parts = tuple(parts[:-1])
        return (".".join(mod_parts), True, mod_parts)
    return (".".join(parts), False, tuple(parts[:-1]))


def _classify_import_target(
    caller_info: _ModuleStaticInfo,
    mod_name: str | None,
    level: int,
    modules_by_id: Mapping[str, _ModuleStaticInfo],
    ambiguous_modules: set[str],
    namespace_pkgs: frozenset[str] = frozenset(),
) -> tuple[str, str]:
    """Return ``(resolved_mod_name, status)`` without executing code or accessing sys.path outside project."""
    if level > 0:
        up = level - 1
        if up >= len(caller_info.pkg_parts):
            raw = ("." * level) + (mod_name or "")
            return (raw, "out_of_project")
        base = caller_info.pkg_parts[: len(caller_info.pkg_parts) - up]
        tail = tuple(mod_name.split(".")) if mod_name else ()
        full = ".".join((*base, *tail))
        if not full:
            return ("." * level, "out_of_project")
        if full in ambiguous_modules:
            return (full, "ambiguous_module")
        if full in modules_by_id:
            return (full, "resolved")
        if full in namespace_pkgs:
            return (full, "namespace_package")
        return (full, "missing_module")

    target = mod_name or ""
    if target in ("mlog", "src.mlog") or target.startswith(("mlog.", "src.mlog.")):
        return (target, "framework_mlog")
    if target in ambiguous_modules:
        return (target, "ambiguous_module")
    if target in modules_by_id:
        return (target, "resolved")
    if target in namespace_pkgs:
        return (target, "namespace_package")
    top = target.split(".")[0] if target else ""
    if top in _STDLIB_MODULES:
        return (target, "external_module")
    return (target, "missing_or_external_module")


def _format_import_stmt(stmt: ast.Import | ast.ImportFrom) -> str:
    names = ", ".join(f"{a.name} as {a.asname}" if a.asname else a.name for a in stmt.names)
    if isinstance(stmt, ast.Import):
        return f"import {names}"
    return f"from {'.' * stmt.level}{stmt.module or ''} import {names}"


def _classify_if_test(
    test: ast.expr,
    type_checking_names: frozenset[str],
) -> bool | None:
    if isinstance(test, ast.Constant) and isinstance(test.value, bool):
        return test.value
    if isinstance(test, ast.Name) and test.id in type_checking_names:
        return False
    if (
        isinstance(test, ast.Attribute)
        and isinstance(test.value, ast.Name)
        and test.value.id in ("typing", "typing_extensions")
        and test.attr == "TYPE_CHECKING"
    ):
        return False
    if isinstance(test, ast.UnaryOp) and isinstance(test.op, ast.Not):
        inner = _classify_if_test(test.operand, type_checking_names)
        return (not inner) if inner is not None else None
    return None


def _extract_static_all_list(val: ast.expr) -> tuple[str, ...] | None:
    if not isinstance(val, (ast.List, ast.Tuple)):
        return None
    items: list[str] = []
    for elt in val.elts:
        if not isinstance(elt, ast.Constant) or not isinstance(elt.value, str):
            return None
        items.append(elt.value)
    return tuple(dict.fromkeys(items))


def _collect_target_names_fast(target: ast.AST, out: set[str]) -> None:
    if isinstance(target, ast.Name):
        out.add(target.id)
    elif isinstance(target, (ast.Tuple, ast.List)):
        for elt in target.elts:
            _collect_target_names_fast(elt, out)
    elif isinstance(target, ast.Starred):
        _collect_target_names_fast(target.value, out)
    elif isinstance(target, ast.Subscript):
        root = _subscript_root_name(target.value)
        if root is not None:
            out.add(root)


def _extract_local_module_static(
    rel_path: str,
    mod_rel: str,
    tree: ast.Module,
) -> _LocalModuleStaticData:
    """Single-pass AST extraction of local symbols, static ``__all__``, imports, and calls."""
    mod_id, is_pkg, pkg_parts = _rel_path_to_module_id(mod_rel)

    fn_counts: dict[str, int] = {}
    assign_counts: dict[str, int] = {}
    all_assign_expr: ast.expr | None = None
    non_simple_writes: set[str] = set()
    global_writes: set[str] = set()
    import_name_counts: dict[str, int] = {}
    tc_candidates: set[str] = set()

    def _collect_writes_and_globals(node: ast.AST, *, globals_out: set[str] | None, writes_out: set[str] | None) -> None:
        stack: list[ast.AST] = [node]
        while stack:
            cur = stack.pop()
            if isinstance(cur, (ast.Name, ast.Constant, ast.Load, ast.Store, ast.Del)):
                continue
            if isinstance(cur, ast.Global) and globals_out is not None:
                globals_out.update(cur.names)
            elif writes_out is not None:
                if isinstance(cur, ast.Assign):
                    for t in cur.targets:
                        _collect_target_names_fast(t, writes_out)
                elif isinstance(cur, (ast.AnnAssign, ast.AugAssign)):
                    _collect_target_names_fast(cur.target, writes_out)
                elif isinstance(cur, ast.Delete):
                    for t in cur.targets:
                        _collect_target_names_fast(t, writes_out)
                elif isinstance(cur, (ast.For, ast.AsyncFor)):
                    _collect_target_names_fast(cur.target, writes_out)
                elif isinstance(cur, (ast.With, ast.AsyncWith)):
                    for item in cur.items:
                        if item.optional_vars is not None:
                            _collect_target_names_fast(item.optional_vars, writes_out)
                elif isinstance(cur, ast.NamedExpr):
                    writes_out.add(cur.target.id)
                elif isinstance(cur, ast.ExceptHandler) and cur.name:  # noqa: SIM114 - keep separate so mypy narrows ExceptHandler.name to str
                    writes_out.add(cur.name)
                elif isinstance(cur, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    writes_out.add(cur.name)
                elif isinstance(cur, ast.Import):
                    for alias in cur.names:
                        writes_out.add(alias.asname or alias.name.split(".")[0])
                elif isinstance(cur, ast.ImportFrom):
                    if cur.module not in ("mlog", "mlog.content", "src.mlog", "src.mlog.content"):
                        for alias in cur.names:
                            if alias.name != "*":
                                writes_out.add(alias.asname or alias.name)
                elif _AST_MATCH_BINDING_TYPES and isinstance(cur, _AST_MATCH_BINDING_TYPES):
                    _collect_match_pattern_names(cur, writes_out)
                elif isinstance(cur, ast.Nonlocal):
                    writes_out.update(cur.names)
                elif (
                    isinstance(cur, ast.Call)
                    and isinstance(cur.func, ast.Attribute)
                    and isinstance(cur.func.value, ast.Name)
                    and cur.func.attr in _MUTATING_METHODS
                ):
                    writes_out.add(cur.func.value.id)
            stack.extend(ast.iter_child_nodes(cur))

    top_fn_defs: list[ast.FunctionDef] = []
    def _scan_top_stmts(stmts: Sequence[ast.stmt], *, top_level: bool) -> None:
        nonlocal all_assign_expr
        for stmt in stmts:
            if top_level and isinstance(stmt, ast.FunctionDef):
                fn_counts[stmt.name] = fn_counts.get(stmt.name, 0) + 1
                top_fn_defs.append(stmt)
            elif isinstance(stmt, ast.Import):
                for alias in stmt.names:
                    lname = alias.asname or alias.name.split(".")[0]
                    import_name_counts[lname] = import_name_counts.get(lname, 0) + 1
            elif isinstance(stmt, ast.ImportFrom):
                if stmt.level == 0 and stmt.module in ("typing", "typing_extensions"):
                    for alias in stmt.names:
                        lname = alias.asname or alias.name
                        import_name_counts[lname] = import_name_counts.get(lname, 0) + 1
                        if alias.name == "TYPE_CHECKING":
                            tc_candidates.add(lname)
                elif stmt.module not in ("mlog", "mlog.content", "src.mlog", "src.mlog.content", "content"):
                    for alias in stmt.names:
                        if alias.name != "*":
                            lname = alias.asname or alias.name
                            import_name_counts[lname] = import_name_counts.get(lname, 0) + 1
            elif top_level and isinstance(stmt, ast.Assign) and len(stmt.targets) == 1 and isinstance(stmt.targets[0], ast.Name):
                tname = stmt.targets[0].id
                assign_counts[tname] = assign_counts.get(tname, 0) + 1
                if tname == "__all__":
                    all_assign_expr = stmt.value
                _collect_writes_and_globals(stmt.value, globals_out=None, writes_out=non_simple_writes)
            elif top_level and isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name) and stmt.value is not None:
                tname = stmt.target.id
                assign_counts[tname] = assign_counts.get(tname, 0) + 1
                if tname == "__all__":
                    all_assign_expr = stmt.value
                _collect_writes_and_globals(stmt.value, globals_out=None, writes_out=non_simple_writes)
            elif isinstance(stmt, ast.If):
                static_cond = _classify_if_test(stmt.test, frozenset(tc_candidates))
                if static_cond is True:
                    _scan_top_stmts(stmt.body, top_level=False)
                elif static_cond is False:
                    _scan_top_stmts(stmt.orelse, top_level=False)
                else:
                    _collect_writes_and_globals(stmt, globals_out=None, writes_out=non_simple_writes)
            else:
                _collect_writes_and_globals(stmt, globals_out=None, writes_out=non_simple_writes)

    _scan_top_stmts(tree.body, top_level=True)

    raw_imports: list[_RawImportRecord] = []

    def _collect_expr_calls(
        expr: ast.AST | None,
        ops_out: list[Any],
        assigned_out: set[str] | None = None,
    ) -> None:
        if expr is None or isinstance(expr, (ast.Name, ast.Constant)):
            return
        # Pre-order DFS collecting ast.Call nodes while skipping nested defs
        stack: list[ast.AST] = [expr]
        calls: list[ast.Call] = []
        while stack:
            cur = stack.pop()
            if isinstance(cur, (ast.Name, ast.Constant, ast.Load, ast.Store, ast.Del, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                continue
            if isinstance(cur, ast.Call):
                calls.append(cur)
            elif assigned_out is not None and isinstance(cur, ast.NamedExpr):
                assigned_out.add(cur.target.id)
            children = list(ast.iter_child_nodes(cur))
            if children:
                stack.extend(reversed(children))
        for call in calls:
            parts_list = _extract_attr_chain(call.func)
            cname = _call_name(call.func)
            is_lookup = (
                isinstance(call.func, ast.Attribute)
                and isinstance(call.func.value, ast.Name)
                and call.func.value.id == "lookup"
            )
            is_mut = (
                isinstance(call.func, ast.Attribute)
                and isinstance(call.func.value, ast.Name)
                and call.func.attr in _MUTATING_METHODS
            )
            if is_mut and assigned_out is not None and isinstance(call.func, ast.Attribute) and isinstance(call.func.value, ast.Name):
                assigned_out.add(call.func.value.id)
            is_dyn_imp = cname in ("__import__", "importlib.import_module", "import_module")
            ops_out.append(
                _CallOp(
                    _RawCallRecord(
                        parts=tuple(parts_list) if parts_list is not None else None,
                        call_name=cname,
                        n_args=len(call.args),
                        is_lookup_attr=is_lookup,
                        is_mutating_attr=is_mut,
                        is_dynamic_import=is_dyn_imp,
                        line=getattr(call, "lineno", 1),
                    )
                )
            )

    def _scan_stmt_list(
        stmts: Sequence[ast.stmt],
        *,
        scope_fn: str | None,
        unconditional: bool,
        fn_assigned_out: set[str] | None,
        fn_globals_out: set[str] | None,
        fn_import_names_out: set[str] | None,
    ) -> tuple[Any, ...]:
        ops: list[Any] = []
        for stmt in stmts:
            if isinstance(stmt, ast.FunctionDef):
                if scope_fn is not None:
                    if fn_assigned_out is not None:
                        fn_assigned_out.add(stmt.name)
                    ops.append(_AssignOp((stmt.name,)))
                continue
            if isinstance(stmt, (ast.AsyncFunctionDef, ast.ClassDef)):
                if fn_assigned_out is not None:
                    fn_assigned_out.add(stmt.name)
                ops.append(_AssignOp((stmt.name,)))
                continue
            if isinstance(stmt, ast.Global):
                if fn_globals_out is not None:
                    fn_globals_out.update(stmt.names)
                continue
            if isinstance(stmt, ast.Import):
                names_t = tuple((a.name, a.asname) for a in stmt.names)
                if fn_import_names_out is not None:
                    for a in stmt.names:
                        if a.name != "*":
                            fn_import_names_out.add(a.asname or a.name.split(".")[0])
                idx = len(raw_imports)
                raw_imports.append(
                    _RawImportRecord(
                        stmt_key=(getattr(stmt, "lineno", 0), getattr(stmt, "col_offset", 0)),
                        is_from=False,
                        module=None,
                        level=0,
                        names=names_t,
                        line=getattr(stmt, "lineno", 1),
                        col=getattr(stmt, "col_offset", 0),
                        end_line=getattr(stmt, "end_lineno", None),
                        end_col=getattr(stmt, "end_col_offset", None),
                        scope_fn=scope_fn,
                        unconditional=unconditional,
                        is_type_checking=False,
                        expr_text=_format_import_stmt(stmt),
                    )
                )
                ops.append(_ImportOp(idx))
                continue
            if isinstance(stmt, ast.ImportFrom):
                names_t = tuple((a.name, a.asname) for a in stmt.names)
                if fn_import_names_out is not None:
                    for a in stmt.names:
                        if a.name != "*":
                            fn_import_names_out.add(a.asname or a.name)
                idx = len(raw_imports)
                raw_imports.append(
                    _RawImportRecord(
                        stmt_key=(getattr(stmt, "lineno", 0), getattr(stmt, "col_offset", 0)),
                        is_from=True,
                        module=stmt.module,
                        level=stmt.level,
                        names=names_t,
                        line=getattr(stmt, "lineno", 1),
                        col=getattr(stmt, "col_offset", 0),
                        end_line=getattr(stmt, "end_lineno", None),
                        end_col=getattr(stmt, "end_col_offset", None),
                        scope_fn=scope_fn,
                        unconditional=unconditional,
                        is_type_checking=False,
                        expr_text=_format_import_stmt(stmt),
                    )
                )
                ops.append(_ImportOp(idx))
                continue
            if isinstance(stmt, ast.If):
                _collect_expr_calls(stmt.test, ops, fn_assigned_out)
                static_cond = _classify_if_test(stmt.test, type_checking_names)
                if static_cond is True:
                    ops.extend(
                        _scan_stmt_list(
                            stmt.body,
                            scope_fn=scope_fn,
                            unconditional=unconditional,
                            fn_assigned_out=fn_assigned_out,
                            fn_globals_out=fn_globals_out,
                            fn_import_names_out=fn_import_names_out,
                        )
                    )
                elif static_cond is False:
                    # Record dead-branch imports inside `if TYPE_CHECKING:` for CallGraph visibility only
                    for dead_s in stmt.body:
                        if isinstance(dead_s, ast.Import):
                            raw_imports.append(
                                _RawImportRecord(
                                    stmt_key=(getattr(dead_s, "lineno", 0), getattr(dead_s, "col_offset", 0)),
                                    is_from=False,
                                    module=None,
                                    level=0,
                                    names=tuple((a.name, a.asname) for a in dead_s.names),
                                    line=getattr(dead_s, "lineno", 1),
                                    col=getattr(dead_s, "col_offset", 0),
                                    end_line=getattr(dead_s, "end_lineno", None),
                                    end_col=getattr(dead_s, "end_col_offset", None),
                                    scope_fn=scope_fn,
                                    unconditional=False,
                                    is_type_checking=True,
                                    expr_text=_format_import_stmt(dead_s),
                                )
                            )
                        elif isinstance(dead_s, ast.ImportFrom):
                            raw_imports.append(
                                _RawImportRecord(
                                    stmt_key=(getattr(dead_s, "lineno", 0), getattr(dead_s, "col_offset", 0)),
                                    is_from=True,
                                    module=dead_s.module,
                                    level=dead_s.level,
                                    names=tuple((a.name, a.asname) for a in dead_s.names),
                                    line=getattr(dead_s, "lineno", 1),
                                    col=getattr(dead_s, "col_offset", 0),
                                    end_line=getattr(dead_s, "end_lineno", None),
                                    end_col=getattr(dead_s, "end_col_offset", None),
                                    scope_fn=scope_fn,
                                    unconditional=False,
                                    is_type_checking=True,
                                    expr_text=_format_import_stmt(dead_s),
                                )
                            )
                    ops.extend(
                        _scan_stmt_list(
                            stmt.orelse,
                            scope_fn=scope_fn,
                            unconditional=unconditional,
                            fn_assigned_out=fn_assigned_out,
                            fn_globals_out=fn_globals_out,
                            fn_import_names_out=fn_import_names_out,
                        )
                    )
                else:
                    then_ops = _scan_stmt_list(
                        stmt.body,
                        scope_fn=scope_fn,
                        unconditional=False,
                        fn_assigned_out=fn_assigned_out,
                        fn_globals_out=fn_globals_out,
                        fn_import_names_out=fn_import_names_out,
                    )
                    else_ops = _scan_stmt_list(
                        stmt.orelse,
                        scope_fn=scope_fn,
                        unconditional=False,
                        fn_assigned_out=fn_assigned_out,
                        fn_globals_out=fn_globals_out,
                        fn_import_names_out=fn_import_names_out,
                    )
                    ops.append(_IfOp(then_ops, else_ops))
                continue
            if isinstance(stmt, ast.Assign):
                _collect_expr_calls(stmt.value, ops, fn_assigned_out)
                wn: set[str] = set()
                for t in stmt.targets:
                    _collect_target_names_fast(t, wn)
                _collect_writes_and_globals(stmt.value, globals_out=fn_globals_out, writes_out=wn if fn_assigned_out is not None else None)
                if fn_assigned_out is not None:
                    fn_assigned_out.update(wn)
                if wn:
                    ops.append(_AssignOp(tuple(sorted(wn))))
                continue
            if isinstance(stmt, ast.AnnAssign):
                if stmt.value is not None:
                    _collect_expr_calls(stmt.value, ops, fn_assigned_out)
                wn = set()
                _collect_target_names_fast(stmt.target, wn)
                if fn_assigned_out is not None:
                    fn_assigned_out.update(wn)
                if wn:
                    ops.append(_AssignOp(tuple(sorted(wn))))
                continue
            if isinstance(stmt, ast.AugAssign):
                _collect_expr_calls(stmt.value, ops, fn_assigned_out)
                wn = set()
                _collect_target_names_fast(stmt.target, wn)
                if fn_assigned_out is not None:
                    fn_assigned_out.update(wn)
                if wn:
                    ops.append(_AssignOp(tuple(sorted(wn))))
                continue
            if isinstance(stmt, ast.Delete):
                wn = set()
                for t in stmt.targets:
                    _collect_target_names_fast(t, wn)
                if fn_assigned_out is not None:
                    fn_assigned_out.update(wn)
                if wn:
                    ops.append(_AssignOp(tuple(sorted(wn))))
                continue
            if isinstance(stmt, (ast.For, ast.AsyncFor)):
                _collect_expr_calls(stmt.iter, ops, fn_assigned_out)
                wn = set()
                _collect_target_names_fast(stmt.target, wn)
                if fn_assigned_out is not None:
                    fn_assigned_out.update(wn)
                if wn:
                    ops.append(_AssignOp(tuple(sorted(wn))))
                b_ops = _scan_stmt_list(
                    stmt.body,
                    scope_fn=scope_fn,
                    unconditional=False,
                    fn_assigned_out=fn_assigned_out,
                    fn_globals_out=fn_globals_out,
                    fn_import_names_out=fn_import_names_out,
                )
                o_ops = _scan_stmt_list(
                    stmt.orelse,
                    scope_fn=scope_fn,
                    unconditional=False,
                    fn_assigned_out=fn_assigned_out,
                    fn_globals_out=fn_globals_out,
                    fn_import_names_out=fn_import_names_out,
                )
                ops.append(_BranchOp((b_ops, o_ops) if o_ops else (b_ops,)))
                continue
            if isinstance(stmt, ast.While):
                _collect_expr_calls(stmt.test, ops, fn_assigned_out)
                b_ops = _scan_stmt_list(
                    stmt.body,
                    scope_fn=scope_fn,
                    unconditional=False,
                    fn_assigned_out=fn_assigned_out,
                    fn_globals_out=fn_globals_out,
                    fn_import_names_out=fn_import_names_out,
                )
                o_ops = _scan_stmt_list(
                    stmt.orelse,
                    scope_fn=scope_fn,
                    unconditional=False,
                    fn_assigned_out=fn_assigned_out,
                    fn_globals_out=fn_globals_out,
                    fn_import_names_out=fn_import_names_out,
                )
                ops.append(_BranchOp((b_ops, o_ops) if o_ops else (b_ops,)))
                continue
            if isinstance(stmt, (ast.With, ast.AsyncWith)):
                wn = set()
                for item in stmt.items:
                    _collect_expr_calls(item.context_expr, ops, fn_assigned_out)
                    if item.optional_vars is not None:
                        _collect_target_names_fast(item.optional_vars, wn)
                if fn_assigned_out is not None:
                    fn_assigned_out.update(wn)
                if wn:
                    ops.append(_AssignOp(tuple(sorted(wn))))
                b_ops = _scan_stmt_list(
                    stmt.body,
                    scope_fn=scope_fn,
                    unconditional=False,
                    fn_assigned_out=fn_assigned_out,
                    fn_globals_out=fn_globals_out,
                    fn_import_names_out=fn_import_names_out,
                )
                ops.append(_BranchOp((b_ops,)))
                continue
            if _AST_MATCH_TYPES and isinstance(stmt, _AST_MATCH_TYPES):
                match_stmt_s: Any = stmt
                _collect_expr_calls(match_stmt_s.subject, ops, fn_assigned_out)
                match_suites: list[tuple[Any, ...]] = []
                for case in match_stmt_s.cases:
                    pat_names: set[str] = set()
                    _collect_match_pattern_names(case.pattern, pat_names)
                    if pat_names:
                        if fn_assigned_out is not None:
                            fn_assigned_out.update(pat_names)
                        ops.append(_AssignOp(tuple(sorted(pat_names))))
                    if case.guard is not None:
                        _collect_expr_calls(case.guard, ops, fn_assigned_out)
                    match_suites.append(
                        _scan_stmt_list(
                            case.body,
                            scope_fn=scope_fn,
                            unconditional=False,
                            fn_assigned_out=fn_assigned_out,
                            fn_globals_out=fn_globals_out,
                            fn_import_names_out=fn_import_names_out,
                        )
                    )
                ops.append(_BranchOp(tuple(match_suites)))
                continue
            if isinstance(stmt, ast.Try) or type(stmt).__name__ == "TryStar":
                try_stmt: Any = stmt
                sub_suites: list[tuple[Any, ...]] = [
                    _scan_stmt_list(
                        try_stmt.body,
                        scope_fn=scope_fn,
                        unconditional=False,
                        fn_assigned_out=fn_assigned_out,
                        fn_globals_out=fn_globals_out,
                        fn_import_names_out=fn_import_names_out,
                    )
                ]
                for h in try_stmt.handlers:
                    if h.name:
                        if fn_assigned_out is not None:
                            fn_assigned_out.add(h.name)
                        ops.append(_AssignOp((h.name,)))
                    sub_suites.append(
                        _scan_stmt_list(
                            h.body,
                            scope_fn=scope_fn,
                            unconditional=False,
                            fn_assigned_out=fn_assigned_out,
                            fn_globals_out=fn_globals_out,
                            fn_import_names_out=fn_import_names_out,
                        )
                    )
                if try_stmt.orelse:
                    sub_suites.append(
                        _scan_stmt_list(
                            try_stmt.orelse,
                            scope_fn=scope_fn,
                            unconditional=False,
                            fn_assigned_out=fn_assigned_out,
                            fn_globals_out=fn_globals_out,
                            fn_import_names_out=fn_import_names_out,
                        )
                    )
                if try_stmt.finalbody:
                    sub_suites.append(
                        _scan_stmt_list(
                            try_stmt.finalbody,
                            scope_fn=scope_fn,
                            unconditional=False,
                            fn_assigned_out=fn_assigned_out,
                            fn_globals_out=fn_globals_out,
                            fn_import_names_out=fn_import_names_out,
                        )
                    )
                ops.append(_BranchOp(tuple(sub_suites)))
                continue

            # Leaf statements (Expr, Return, Raise, Assert, etc.)
            _collect_expr_calls(stmt, ops, fn_assigned_out)
            if fn_assigned_out is not None or fn_globals_out is not None:
                _collect_writes_and_globals(stmt, globals_out=fn_globals_out, writes_out=fn_assigned_out)

        return tuple(ops)

    type_checking_names: frozenset[str] = frozenset(
        n for n in tc_candidates if n not in assign_counts and n not in non_simple_writes and n not in fn_counts
    )

    fn_ops_list: list[tuple[str, tuple[Any, ...]]] = []
    fn_assigned_list: list[tuple[str, tuple[str, ...]]] = []
    fn_globals_list: list[tuple[str, tuple[str, ...]]] = []
    fn_imp_list: list[tuple[str, tuple[str, ...]]] = []
    fn_params_list: list[tuple[str, tuple[str, ...]]] = []

    for stmt in top_fn_defs:
        if fn_counts.get(stmt.name, 0) != 1:
            _collect_writes_and_globals(stmt, globals_out=global_writes, writes_out=None)
            continue
        f_assigned: set[str] = set()
        f_globals: set[str] = set()
        f_imps: set[str] = set()
        f_ops = _scan_stmt_list(
            stmt.body,
            scope_fn=stmt.name,
            unconditional=True,
            fn_assigned_out=f_assigned,
            fn_globals_out=f_globals,
            fn_import_names_out=f_imps,
        )
        global_writes.update(f_globals)
        f_pnames: list[str] = [a.arg for a in (*stmt.args.posonlyargs, *stmt.args.args, *stmt.args.kwonlyargs)]
        if stmt.args.vararg is not None:
            f_pnames.append(stmt.args.vararg.arg)
        if stmt.args.kwarg is not None:
            f_pnames.append(stmt.args.kwarg.arg)
        fn_ops_list.append((stmt.name, f_ops))
        fn_assigned_list.append((stmt.name, tuple(sorted(f_assigned))))
        fn_globals_list.append((stmt.name, tuple(sorted(f_globals))))
        fn_imp_list.append((stmt.name, tuple(sorted(f_imps))))
        fn_params_list.append((stmt.name, tuple(sorted(f_pnames))))

    rebound_names: set[str] = set(non_simple_writes) | global_writes
    for name, cnt in assign_counts.items():
        if cnt > 1 or name in fn_counts or name in import_name_counts:
            rebound_names.add(name)
    for name, cnt in import_name_counts.items():
        if cnt > 1 or name in fn_counts or name in assign_counts:
            rebound_names.add(name)
    for name, cnt in fn_counts.items():
        if cnt > 1:
            rebound_names.add(name)

    unique_fn_names = {
        name for name, cnt in fn_counts.items() if cnt == 1 and name not in rebound_names
    }
    const_candidates = {
        name
        for name, cnt in assign_counts.items()
        if cnt == 1 and name != "__all__" and name not in rebound_names and name not in unique_fn_names
    }
    static_all: tuple[str, ...] | None = None
    if (
        all_assign_expr is not None
        and assign_counts.get("__all__", 0) == 1
        and "__all__" not in non_simple_writes
        and "__all__" not in global_writes
        and "__all__" not in fn_counts
        and "__all__" not in import_name_counts
    ):
        static_all = _extract_static_all_list(all_assign_expr)

    # Keep raw_imports indices stable for _ImportOp references; Pass 1 skips non-unique scope_fns
    fn_ops_list = [x for x in fn_ops_list if x[0] in unique_fn_names]
    fn_assigned_list = [x for x in fn_assigned_list if x[0] in unique_fn_names]
    fn_globals_list = [x for x in fn_globals_list if x[0] in unique_fn_names]
    fn_imp_list = [x for x in fn_imp_list if x[0] in unique_fn_names]
    fn_params_list = [x for x in fn_params_list if x[0] in unique_fn_names]

    top_ops = _scan_stmt_list(
        tree.body,
        scope_fn=None,
        unconditional=True,
        fn_assigned_out=None,
        fn_globals_out=None,
        fn_import_names_out=None,
    )

    return _LocalModuleStaticData(
        rel_path=rel_path,
        module_id=mod_id,
        is_package=is_pkg,
        pkg_parts=pkg_parts,
        fn_names=tuple(sorted(unique_fn_names)),
        const_candidates=tuple(sorted(const_candidates)),
        rebound_names=tuple(sorted(rebound_names)),
        static_all=static_all,
        type_checking_names=tuple(sorted(type_checking_names)),
        raw_imports=tuple(raw_imports),
        top_ops=top_ops,
        fn_ops=tuple(fn_ops_list),
        fn_assigned=tuple(fn_assigned_list),
        fn_globals=tuple(fn_globals_list),
        fn_local_import_names=tuple(fn_imp_list),
        fn_params=tuple(fn_params_list),
    )


def _extract_module_static_info(
    rel_path: str,
    mod_id: str,
    is_pkg: bool,
    pkg_parts: tuple[str, ...],
    tree: ast.Module,
) -> _ModuleStaticInfo:
    sdata = _extract_local_module_static(rel_path, rel_path, tree)
    info = _ModuleStaticInfo(
        module_id=mod_id,
        rel_path=rel_path,
        tree=tree,
        is_package=is_pkg,
        pkg_parts=pkg_parts,
        unique_fns={},
        const_candidates=set(sdata.const_candidates),
        rebound_names=set(sdata.rebound_names),
        name_bindings={},
        prefix_bindings={},
        import_edges=[],
        local_import_scopes={},
        fn_names=frozenset(sdata.fn_names),
        static_all=sdata.static_all,
        type_checking_names=frozenset(sdata.type_checking_names),
        fn_assigned_map={fn: frozenset(ns) for fn, ns in sdata.fn_assigned},
        fn_globals_map={fn: frozenset(ns) for fn, ns in sdata.fn_globals},
        fn_local_import_names_map={fn: frozenset(ns) for fn, ns in sdata.fn_local_import_names},
        fn_params_map={fn: frozenset(ns) for fn, ns in sdata.fn_params},
        static_data=sdata,
    )
    _attach_module_tree(info, tree)
    return info


def resolve_project_modules(
    files_by_rel: Mapping[str, ast.Module | _LocalModuleStaticData],
    *,
    module_path_aliases: Mapping[str, str] | None = None,
) -> _ProjectModuleResolution:
    """Resolve intra-project static imports and build the unified cross-module CallGraph."""
    raw_entries: list[tuple[str, str, bool, tuple[str, ...], ast.Module | None, _LocalModuleStaticData]] = []
    mod_id_counts: dict[str, int] = {}
    for rel_path in sorted(files_by_rel.keys()):
        mod_rel = module_path_aliases.get(rel_path, rel_path) if module_path_aliases else rel_path
        item = files_by_rel[rel_path]
        if isinstance(item, _LocalModuleStaticData):
            sdata = item
            tree: ast.Module | None = None
            mod_id, is_pkg, pkg_parts = sdata.module_id, sdata.is_package, sdata.pkg_parts
        else:
            tree = item
            sdata = _extract_local_module_static(rel_path, mod_rel, tree)
            mod_id, is_pkg, pkg_parts = sdata.module_id, sdata.is_package, sdata.pkg_parts
        mod_id_counts[mod_id] = mod_id_counts.get(mod_id, 0) + 1
        raw_entries.append((rel_path, mod_id, is_pkg, pkg_parts, tree, sdata))

    ambiguous_modules: set[str] = {mid for mid, cnt in mod_id_counts.items() if cnt > 1}
    modules_by_id: dict[str, _ModuleStaticInfo] = {}
    mod_by_rel_path: dict[str, str] = {}
    namespace_pkgs_set: set[str] = set()

    for rel_path, mod_id, is_pkg, pkg_parts, tree, sdata in raw_entries:
        if mod_id in ambiguous_modules:
            # Disambiguate colliding paths safely using synthetic file-scoped ID so analysis stays valid
            unique_mid = f"<collision:{rel_path}>"
        else:
            unique_mid = mod_id
            for i in range(1, len(pkg_parts) + 1):
                prefix_pkg = ".".join(pkg_parts[:i])
                namespace_pkgs_set.add(prefix_pkg)
        info = _ModuleStaticInfo(
            module_id=unique_mid,
            rel_path=rel_path,
            tree=tree,
            is_package=is_pkg,
            pkg_parts=pkg_parts,
            unique_fns={},
            const_candidates=set(sdata.const_candidates),
            rebound_names=set(sdata.rebound_names),
            name_bindings={},
            prefix_bindings={},
            import_edges=[],
            local_import_scopes={},
            fn_names=frozenset(sdata.fn_names),
            static_all=sdata.static_all,
            type_checking_names=frozenset(sdata.type_checking_names),
            fn_assigned_map={fn: frozenset(ns) for fn, ns in sdata.fn_assigned},
            fn_globals_map={fn: frozenset(ns) for fn, ns in sdata.fn_globals},
            fn_local_import_names_map={fn: frozenset(ns) for fn, ns in sdata.fn_local_import_names},
            fn_params_map={fn: frozenset(ns) for fn, ns in sdata.fn_params},
            static_data=sdata,
        )
        if tree is not None:
            _attach_module_tree(info, tree)
        modules_by_id[unique_mid] = info
        mod_by_rel_path[rel_path] = unique_mid

    namespace_pkgs: frozenset[str] = frozenset(
        p for p in namespace_pkgs_set if p not in modules_by_id and p not in ambiguous_modules
    )

    # Pass 1: Process Import & ImportFrom module/package bindings & queue symbol resolution
    # Queue tuples: (import_idx, rec, target_mod, sym_name, local_name, is_wildcard_all)
    pending_from_by_mod: dict[
        str,
        list[tuple[int, _RawImportRecord, str, str, str, bool]],
    ] = {mid: [] for mid in modules_by_id}
    raw_reexport_index: dict[str, dict[str, tuple[str, _RawImportRecord, str]]] = {
        mid: {} for mid in modules_by_id
    }
    wildcard_reexport_sources: dict[str, list[tuple[str, _RawImportRecord]]] = {
        mid: [] for mid in modules_by_id
    }
    wildcard_conflicts: dict[str, set[str]] = {mid: set() for mid in modules_by_id}

    for mid, info in modules_by_id.items():
        mod_sdata = info.static_data
        assert mod_sdata is not None
        local_wild_seen: dict[str, str] = {}

        for imp_idx, rec in enumerate(mod_sdata.raw_imports):
            if rec.scope_fn is not None and rec.scope_fn not in info.fn_names:
                continue
            caller_label = f"{mid}:{rec.scope_fn}" if rec.scope_fn else mid
            loc = ContentReferenceLocation(
                filename=info.rel_path,
                line=rec.line,
                column=rec.col,
                opcode="import",
                end_line=rec.end_line,
                end_column=rec.end_col,
            )
            if rec.is_type_checking:
                for aname, _asname in rec.names:
                    tgt = f"{'.' * rec.level}{rec.module or ''}.{aname}" if rec.is_from else aname
                    info.import_edges.append(
                        CallEdge(
                            caller=caller_label,
                            callee=tgt,
                            line=rec.line,
                            resolved=False,
                            caller_module=mid,
                            callee_module=None,
                            kind="import",
                            reason="type_checking_import",
                        )
                    )
                continue

            stmt_bindings = info.stmt_imports.setdefault(rec.stmt_key, [])
            stmt_prefixes = info.stmt_prefix_imports.setdefault(rec.stmt_key, {})
            stmt_unbounds = info.stmt_unbound_names.setdefault(rec.stmt_key, set())
            is_top_uncond = rec.scope_fn is None and rec.unconditional

            if rec.scope_fn is not None and rec.unconditional:
                l_names, l_prefixes = info.local_import_scopes.setdefault(rec.scope_fn, ({}, {}))
            else:
                l_names, l_prefixes = None, None

            if not rec.is_from:
                for aname, asname in rec.names:
                    tmod, status = _classify_import_target(
                        info, aname, 0, modules_by_id, ambiguous_modules, namespace_pkgs
                    )
                    if status == "framework_mlog":
                        continue
                    if status == "resolved":
                        info.import_edges.append(
                            CallEdge(
                                caller=caller_label,
                                callee=tmod,
                                line=rec.line,
                                resolved=True,
                                caller_module=mid,
                                callee_module=tmod,
                                kind="import",
                            )
                        )
                        if asname is not None or "." not in tmod:
                            lname = asname or tmod
                            b = _ResolvedBinding(
                                kind="module",
                                local_name=lname,
                                target_module=tmod,
                                import_loc=loc,
                                import_expr=rec.expr_text,
                            )
                            stmt_bindings.append(b)
                            if is_top_uncond:
                                info.name_bindings[lname] = b
                            elif l_names is not None:
                                l_names[lname] = b
                        else:
                            parts = tuple(tmod.split("."))
                            # Register full dotted prefix and intermediate packages if present
                            for end_i in range(2, len(parts) + 1):
                                sub_p = parts[:end_i]
                                sub_mod = ".".join(sub_p)
                                if sub_mod in ambiguous_modules:
                                    info.import_edges.append(
                                        CallEdge(
                                            caller=caller_label,
                                            callee=sub_mod,
                                            line=rec.line,
                                            resolved=False,
                                            caller_module=mid,
                                            callee_module=None,
                                            kind="import",
                                            reason="ambiguous_module",
                                        )
                                    )
                                    continue
                                if sub_mod in modules_by_id:
                                    pb = _ResolvedBinding(
                                        kind="module",
                                        local_name=parts[0],
                                        target_module=sub_mod,
                                        import_loc=loc,
                                        import_expr=rec.expr_text,
                                    )
                                    stmt_prefixes[sub_p] = pb
                                    if is_top_uncond:
                                        info.prefix_bindings[sub_p] = pb
                                    elif l_prefixes is not None:
                                        l_prefixes[sub_p] = pb
                                    if sub_mod != tmod:
                                        info.import_edges.append(
                                            CallEdge(
                                                caller=caller_label,
                                                callee=sub_mod,
                                                line=rec.line,
                                                resolved=True,
                                                caller_module=mid,
                                                callee_module=sub_mod,
                                                kind="import",
                                            )
                                        )
                            if parts[0] in modules_by_id:
                                rb_root = _ResolvedBinding(
                                    kind="module",
                                    local_name=parts[0],
                                    target_module=parts[0],
                                    import_loc=loc,
                                    import_expr=rec.expr_text,
                                )
                                stmt_bindings.append(rb_root)
                                if is_top_uncond and parts[0] not in info.name_bindings:
                                    info.name_bindings[parts[0]] = rb_root
                                elif l_names is not None and parts[0] not in l_names:
                                    l_names[parts[0]] = rb_root
                    else:
                        lname = asname or aname.split(".")[0]
                        stmt_unbounds.add(lname)
                        info.import_edges.append(
                            CallEdge(
                                caller=caller_label,
                                callee=tmod,
                                line=rec.line,
                                resolved=False,
                                caller_module=mid,
                                callee_module=None,
                                kind="import",
                                reason=status,
                            )
                        )
            else:
                tmod, status = _classify_import_target(
                    info, rec.module, rec.level, modules_by_id, ambiguous_modules, namespace_pkgs
                )
                if status == "framework_mlog" or (
                    status != "resolved" and rec.level == 0 and rec.module == "content"
                ):
                    continue
                if status == "namespace_package" or (
                    status != "resolved"
                    and rec.level > 0
                    and not rec.module
                    and (rec.level - 1) < len(info.pkg_parts)
                ):
                    if status == "namespace_package":
                        base_parts = tuple(tmod.split("."))
                    else:
                        base_parts = info.pkg_parts[: len(info.pkg_parts) - (rec.level - 1)]
                    if base_parts:
                        for aname, asname in rec.names:
                            if aname == "*":
                                info.import_edges.append(
                                    CallEdge(
                                        caller=caller_label,
                                        callee=f"{'.'.join(base_parts)}.*",
                                        line=rec.line,
                                        resolved=False,
                                        caller_module=mid,
                                        callee_module=None,
                                        kind="import",
                                        reason="wildcard_import",
                                    )
                                )
                                continue
                            cand = ".".join((*base_parts, aname))
                            lname = asname or aname
                            if cand in ambiguous_modules:
                                stmt_unbounds.add(lname)
                                info.import_edges.append(
                                    CallEdge(
                                        caller=caller_label,
                                        callee=cand,
                                        line=rec.line,
                                        resolved=False,
                                        caller_module=mid,
                                        callee_module=None,
                                        kind="import",
                                        reason="ambiguous_module",
                                    )
                                )
                            elif cand in modules_by_id:
                                b = _ResolvedBinding(
                                    kind="module",
                                    local_name=lname,
                                    target_module=cand,
                                    import_loc=loc,
                                    import_expr=rec.expr_text,
                                )
                                stmt_bindings.append(b)
                                if is_top_uncond:
                                    info.name_bindings[lname] = b
                                elif l_names is not None:
                                    l_names[lname] = b
                                info.import_edges.append(
                                    CallEdge(
                                        caller=caller_label,
                                        callee=cand,
                                        line=rec.line,
                                        resolved=True,
                                        caller_module=mid,
                                        callee_module=cand,
                                        kind="import",
                                    )
                                )
                            else:
                                stmt_unbounds.add(lname)
                                info.import_edges.append(
                                    CallEdge(
                                        caller=caller_label,
                                        callee=cand,
                                        line=rec.line,
                                        resolved=False,
                                        caller_module=mid,
                                        callee_module=None,
                                        kind="import",
                                        reason="missing_module",
                                    )
                                )
                        continue
                if status != "resolved":
                    for aname, asname in rec.names:
                        if aname != "*":
                            stmt_unbounds.add(asname or aname)
                    info.import_edges.append(
                        CallEdge(
                            caller=caller_label,
                            callee=tmod,
                            line=rec.line,
                            resolved=False,
                            caller_module=mid,
                            callee_module=None,
                            kind="import",
                            reason=status,
                        )
                    )
                    continue

                for aname, asname in rec.names:
                    if aname == "*":
                        tinfo = modules_by_id[tmod]
                        if tinfo.static_all is None:
                            info.import_edges.append(
                                CallEdge(
                                    caller=caller_label,
                                    callee=f"{tmod}.*",
                                    line=rec.line,
                                    resolved=False,
                                    caller_module=mid,
                                    callee_module=tmod,
                                    kind="import",
                                    reason="wildcard_import",
                                )
                            )
                        else:
                            if is_top_uncond:
                                wildcard_reexport_sources[mid].append((tmod, rec))
                            if not tinfo.static_all:
                                info.import_edges.append(
                                    CallEdge(
                                        caller=caller_label,
                                        callee=f"{tmod}.*",
                                        line=rec.line,
                                        resolved=True,
                                        caller_module=mid,
                                        callee_module=tmod,
                                        kind="import",
                                    )
                                )
                            else:
                                for wsym in tinfo.static_all:
                                    if is_top_uncond:
                                        prev_src = local_wild_seen.get(wsym)
                                        if prev_src is not None and prev_src != tmod:
                                            wildcard_conflicts[mid].add(wsym)
                                        else:
                                            local_wild_seen[wsym] = tmod
                                        if wsym in info.const_candidates or wsym in info.fn_names:
                                            wildcard_conflicts[mid].add(wsym)
                                    pending_from_by_mod[mid].append((imp_idx, rec, tmod, wsym, wsym, True))
                        continue
                    lname = asname or aname
                    if is_top_uncond:
                        raw_reexport_index[mid][lname] = (tmod, rec, aname)
                    pending_from_by_mod[mid].append((imp_idx, rec, tmod, aname, lname, False))

    for mid, conflicts in wildcard_conflicts.items():
        if conflicts:
            modules_by_id[mid].rebound_names.update(conflicts)

    def _resolve_member(
        mod_id: str,
        member: str,
        visited: set[tuple[str, str]],
        origin_loc: ContentReferenceLocation,
        origin_expr: str,
        *,
        allow_pkg_submodule: bool = True,
    ) -> _ResolvedBinding | None:
        if (mod_id, member) in visited or mod_id not in modules_by_id:
            return None
        visited.add((mod_id, member))
        target_info = modules_by_id[mod_id]
        if member in target_info.fn_names and member not in target_info.rebound_names:
            return _ResolvedBinding(
                kind="function",
                local_name=member,
                target_module=mod_id,
                target_symbol=member,
                import_loc=origin_loc,
                import_expr=origin_expr,
            )
        if member in target_info.const_candidates and member not in target_info.rebound_names:
            return _ResolvedBinding(
                kind="constant",
                local_name=member,
                target_module=mod_id,
                target_symbol=member,
                import_loc=origin_loc,
                import_expr=origin_expr,
            )
        if member in target_info.name_bindings and member not in target_info.rebound_names:
            nb = target_info.name_bindings[member]
            if nb.kind == "module":
                return _ResolvedBinding(
                    kind="module",
                    local_name=member,
                    target_module=nb.target_module,
                    import_loc=origin_loc,
                    import_expr=origin_expr,
                )
        reexp = raw_reexport_index.get(mod_id, {}).get(member)
        if reexp is not None and member not in target_info.rebound_names:
            sub_mod, _sub_rec, sub_sym = reexp
            return _resolve_member(
                sub_mod,
                sub_sym,
                visited,
                origin_loc,
                origin_expr,
                allow_pkg_submodule=True,
            )
        if member not in target_info.rebound_names:
            for src_mod, _wrec in reversed(wildcard_reexport_sources.get(mod_id, ())):
                src_info = modules_by_id.get(src_mod)
                if src_info is not None and src_info.static_all is not None and member in src_info.static_all:
                    return _resolve_member(
                        src_mod,
                        member,
                        visited,
                        origin_loc,
                        origin_expr,
                        allow_pkg_submodule=False,
                    )
        if allow_pkg_submodule and target_info.is_package:
            sub_id = f"{mod_id}.{member}"
            if sub_id in modules_by_id:
                return _ResolvedBinding(
                    kind="module",
                    local_name=member,
                    target_module=sub_id,
                    import_loc=origin_loc,
                    import_expr=origin_expr,
                )
        return None

    # Pass 2: Materialize resolved from-import & static-__all__ wildcard symbols
    for mid, items in pending_from_by_mod.items():
        caller_info = modules_by_id[mid]
        for _imp_idx, rec, tmod, sym, lname, is_wild in items:
            loc = ContentReferenceLocation(
                filename=caller_info.rel_path,
                line=rec.line,
                column=rec.col,
                opcode="import",
                end_line=rec.end_line,
                end_column=rec.end_col,
            )
            caller_lbl = f"{mid}:{rec.scope_fn}" if rec.scope_fn else mid
            resolved_b = _resolve_member(
                tmod,
                sym,
                set(),
                loc,
                rec.expr_text,
                allow_pkg_submodule=not is_wild,
            )
            is_top_uncond = rec.scope_fn is None and rec.unconditional
            if resolved_b is not None:
                bound = _ResolvedBinding(
                    kind=resolved_b.kind,
                    local_name=lname,
                    target_module=resolved_b.target_module,
                    target_symbol=resolved_b.target_symbol,
                    import_loc=loc,
                    import_expr=rec.expr_text,
                )
                caller_info.stmt_imports.setdefault(rec.stmt_key, []).append(bound)
                if is_top_uncond:
                    caller_info.name_bindings[lname] = bound
                elif rec.scope_fn is not None and rec.unconditional:
                    l_names, _ = caller_info.local_import_scopes.setdefault(rec.scope_fn, ({}, {}))
                    l_names[lname] = bound
                caller_info.import_edges.append(
                    CallEdge(
                        caller=caller_lbl,
                        callee=f"{resolved_b.target_module}:{resolved_b.target_symbol}"
                        if resolved_b.target_symbol
                        else resolved_b.target_module,
                        line=rec.line,
                        resolved=True,
                        caller_module=mid,
                        callee_module=resolved_b.target_module,
                        kind="import",
                    )
                )
            else:
                caller_info.stmt_unbound_names.setdefault(rec.stmt_key, set()).add(lname)
                reason = (
                    "rebound_symbol"
                    if sym in modules_by_id[tmod].rebound_names
                    else "missing_symbol"
                )
                caller_info.import_edges.append(
                    CallEdge(
                        caller=caller_lbl,
                        callee=f"{tmod}.{sym}",
                        line=rec.line,
                        resolved=False,
                        caller_module=mid,
                        callee_module=tmod,
                        kind="import",
                        reason=reason,
                    )
                )

    # Helper for resolving module/member chains against active scope bindings
    def _resolve_chain_candidates(
        caller_info: _ModuleStaticInfo,
        parts: tuple[str, ...],
        active_names: Mapping[str, Any],
        active_prefixes: Mapping[tuple[str, ...], Any],
        shadowed: set[str],
    ) -> tuple[list[_ResolvedBinding], str]:
        if not parts or parts[0] in shadowed:
            return ([], "shadowed")
        root = parts[0]
        if len(parts) == 1:
            slot = active_names.get(root)
            if slot is _CONDITIONAL_UNBOUND:
                return ([], "conditional_import")
            if isinstance(slot, _ConditionalBinding):
                fn_cands = [b for b in slot.bindings if b.kind == "function" and b.target_symbol is not None]
                return (fn_cands, "" if fn_cands else "non_callable_import")
            if isinstance(slot, _ResolvedBinding):
                if slot.kind == "function" and slot.target_symbol is not None:
                    return ([slot], "")
                return ([], "non_callable_import")
            if root in caller_info.fn_names and root not in caller_info.rebound_names:
                return (
                    [
                        _ResolvedBinding(
                            kind="function",
                            local_name=root,
                            target_module=caller_info.module_id,
                            target_symbol=root,
                        )
                    ],
                    "",
                )
            return ([], "unresolved_call")

        prefix_tuple = parts[:-1]
        sym_name = parts[-1]
        p_slot = active_prefixes.get(prefix_tuple)
        if p_slot is _CONDITIONAL_UNBOUND:
            return ([], "conditional_import")
        if isinstance(p_slot, (_ResolvedBinding, _ConditionalBinding)):
            p_cands = p_slot.bindings if isinstance(p_slot, _ConditionalBinding) else (p_slot,)
            out_b: list[_ResolvedBinding] = []
            for pb in p_cands:
                res = _resolve_member(
                    pb.target_module,
                    sym_name,
                    set(),
                    pb.import_loc or ContentReferenceLocation(caller_info.rel_path, 1),
                    pb.import_expr,
                    allow_pkg_submodule=False,
                )
                if res is not None and res.kind == "function":
                    out_b.append(res)
            return (out_b, "" if out_b else "missing_symbol")

        root_slot = active_names.get(root)
        if root_slot is _CONDITIONAL_UNBOUND:
            return ([], "conditional_import")
        if not isinstance(root_slot, (_ResolvedBinding, _ConditionalBinding)):
            return ([], "unresolved_call")
        root_cands = root_slot.bindings if isinstance(root_slot, _ConditionalBinding) else (root_slot,)
        out_fin: list[_ResolvedBinding] = []
        for cur_b in root_cands:
            if cur_b.kind != "module":
                continue
            cur_mod = cur_b.target_module
            ok_chain = True
            for seg in parts[1:-1]:
                step_res = _resolve_member(
                    cur_mod,
                    seg,
                    set(),
                    cur_b.import_loc or ContentReferenceLocation(caller_info.rel_path, 1),
                    cur_b.import_expr,
                    allow_pkg_submodule=False,
                )
                if step_res is None or step_res.kind != "module":
                    ok_chain = False
                    break
                cur_mod = step_res.target_module
            if ok_chain:
                fin = _resolve_member(
                    cur_mod,
                    sym_name,
                    set(),
                    cur_b.import_loc or ContentReferenceLocation(caller_info.rel_path, 1),
                    cur_b.import_expr,
                    allow_pkg_submodule=False,
                )
                if fin is not None and fin.kind == "function":
                    out_fin.append(fin)
        return (out_fin, "" if out_fin else "missing_symbol")

    # Pass 3: Build canonical cross-module function graph + Tarjan SCCs
    fn_order: list[str] = []
    fn_key_to_loc: dict[str, tuple[str, str]] = {}
    for mid, info in modules_by_id.items():
        for fname in sorted(info.fn_names):
            ckey = f"{mid}:{fname}"
            fn_order.append(ckey)
            fn_key_to_loc[ckey] = (mid, fname)

    adj: dict[str, set[str]] = {ckey: set() for ckey in fn_order}
    call_edges: list[CallEdge] = []
    import_edges: list[CallEdge] = []
    resolved_import_deps: dict[str, set[str]] = {mid: set() for mid in modules_by_id}
    missing_specs: dict[str, list[tuple[str, str]]] = {mid: [] for mid in modules_by_id}
    incoming_callers: dict[str, set[str]] = {mid: set() for mid in modules_by_id}
    modules_with_sinks: set[str] = set()

    def _merge_binding_maps(
        m1: dict[str, Any],
        s1: set[str],
        m2: dict[str, Any],
        s2: set[str],
    ) -> dict[str, Any]:
        merged: dict[str, Any] = {}
        for k in m1.keys() | m2.keys():
            if k in s1 or k in s2 or k not in m1 or k not in m2:
                merged[k] = _CONDITIONAL_UNBOUND
                continue
            v1, v2 = m1[k], m2[k]
            if v1 is _CONDITIONAL_UNBOUND or v2 is _CONDITIONAL_UNBOUND:
                merged[k] = _CONDITIONAL_UNBOUND
                continue
            c1 = v1.bindings if isinstance(v1, _ConditionalBinding) else (v1,)
            c2 = v2.bindings if isinstance(v2, _ConditionalBinding) else (v2,)
            by_target: dict[tuple[str, str, str | None], _ResolvedBinding] = {}
            for b in (*c1, *c2):
                by_target.setdefault((b.kind, b.target_module, b.target_symbol), b)
            uniq = tuple(by_target.values())
            if len(uniq) == 1:
                merged[k] = uniq[0]
            else:
                merged[k] = _ConditionalBinding(local_name=uniq[0].local_name, bindings=uniq)
        return merged

    def _merge_prefix_maps(
        p1: dict[tuple[str, ...], Any],
        s1: set[str],
        p2: dict[tuple[str, ...], Any],
        s2: set[str],
    ) -> dict[tuple[str, ...], Any]:
        merged: dict[tuple[str, ...], Any] = {}
        for k in p1.keys() | p2.keys():
            if k[0] in s1 or k[0] in s2 or k not in p1 or k not in p2:
                merged[k] = _CONDITIONAL_UNBOUND
                continue
            v1, v2 = p1[k], p2[k]
            if v1 is _CONDITIONAL_UNBOUND or v2 is _CONDITIONAL_UNBOUND:
                merged[k] = _CONDITIONAL_UNBOUND
                continue
            c1 = v1.bindings if isinstance(v1, _ConditionalBinding) else (v1,)
            c2 = v2.bindings if isinstance(v2, _ConditionalBinding) else (v2,)
            by_target: dict[tuple[str, str, str | None], _ResolvedBinding] = {}
            for b in (*c1, *c2):
                by_target.setdefault((b.kind, b.target_module, b.target_symbol), b)
            uniq = tuple(by_target.values())
            merged[k] = uniq[0] if len(uniq) == 1 else _ConditionalBinding(local_name=k[0], bindings=uniq)
        return merged

    for mid, info in modules_by_id.items():
        _raw_sdata3 = info.static_data
        assert _raw_sdata3 is not None
        mod_sdata3: _LocalModuleStaticData = _raw_sdata3
        for ie in info.import_edges:
            import_edges.append(ie)
            if ie.resolved and ie.callee_module and ie.callee_module in modules_by_id:
                if ie.callee_module != mid:
                    resolved_import_deps[mid].add(ie.callee_module)
            elif not ie.resolved:
                missing_specs[mid].append((ie.callee, ie.reason or "unresolved_import"))

        def _eval_scope_ops(
            ops: tuple[Any, ...],
            caller_key: str,
            active_names: dict[str, Any],
            active_prefixes: dict[tuple[str, ...], Any],
            shadowed: set[str],
            *,
            mid: str = mid,
            info: _ModuleStaticInfo = info,
            mod_sdata3: _LocalModuleStaticData = mod_sdata3,
        ) -> None:
            for op in ops:
                if isinstance(op, _ImportOp):
                    rec = mod_sdata3.raw_imports[op.import_idx]
                    for b in info.stmt_imports.get(rec.stmt_key, ()):
                        active_names[b.local_name] = b
                        shadowed.discard(b.local_name)
                    for ptup, pb in info.stmt_prefix_imports.get(rec.stmt_key, {}).items():
                        active_prefixes[ptup] = pb
                        shadowed.discard(ptup[0])
                    for uname in info.stmt_unbound_names.get(rec.stmt_key, ()):
                        active_names.pop(uname, None)
                        shadowed.add(uname)
                elif isinstance(op, _AssignOp):
                    for wn in op.names:
                        shadowed.add(wn)
                        active_names.pop(wn, None)
                elif isinstance(op, _CallOp):
                    call = op.call
                    if call.is_dynamic_import and call.call_name is not None:
                        info.import_edges.append(
                            CallEdge(
                                caller=caller_key,
                                callee=call.call_name,
                                line=call.line,
                                resolved=False,
                                caller_module=mid,
                                callee_module=None,
                                kind="import",
                                reason="dynamic_import",
                            )
                        )
                        import_edges.append(info.import_edges[-1])
                        missing_specs[mid].append((call.call_name, "dynamic_import"))
                    if call.parts is not None:
                        rbs, _reason = _resolve_chain_candidates(
                            info, call.parts, active_names, active_prefixes, shadowed
                        )
                        if rbs:
                            for rb in rbs:
                                if rb.target_symbol is not None:
                                    callee_key = f"{rb.target_module}:{rb.target_symbol}"
                                    if callee_key in fn_key_to_loc:
                                        adj.setdefault(caller_key, set()).add(callee_key)
                                        call_edges.append(
                                            CallEdge(
                                                caller=caller_key,
                                                callee=callee_key,
                                                line=call.line,
                                                resolved=True,
                                                caller_module=mid,
                                                callee_module=rb.target_module,
                                                kind="call",
                                            )
                                        )
                                        if rb.target_module != mid:
                                            resolved_import_deps[mid].add(rb.target_module)
                                            incoming_callers[rb.target_module].add(mid)
                            continue
                    if call.call_name is not None:
                        if caller_key != mid and (
                            call.is_lookup_attr
                            or call.call_name.endswith(
                                (".get", ".require", ".by_token", ".by_logic_id")
                            )
                            or (
                                not call.is_mutating_attr
                                and any(
                                    allowed_content_types_for_call_arg(call.call_name, ia, call.n_args) is not None
                                    for ia in range(min(call.n_args, 8))
                                )
                            )
                        ):
                            modules_with_sinks.add(mid)
                        if call.is_lookup_attr or call.is_mutating_attr:
                            continue
                        if call.call_name in ("print", "format", "printchar", "select", "__import__", "importlib.import_module"):
                            continue
                        if allowed_content_types_for_call_arg(call.call_name, 0, call.n_args) is not None:
                            continue
                        call_edges.append(
                            CallEdge(
                                caller=caller_key,
                                callee=call.call_name,
                                line=call.line,
                                resolved=False,
                                caller_module=mid,
                                callee_module=None,
                                kind="call",
                                reason=(
                                    "shadowed"
                                    if call.parts and call.parts[0] in shadowed
                                    else (
                                        "conditional_import"
                                        if call.parts and active_names.get(call.parts[0]) is _CONDITIONAL_UNBOUND
                                        else "unresolved_call"
                                    )
                                ),
                            )
                        )
                    else:
                        if caller_key != mid:
                            modules_with_sinks.add(mid)
                        call_edges.append(
                            CallEdge(
                                caller=caller_key,
                                callee="<dynamic>",
                                line=call.line,
                                resolved=False,
                                caller_module=mid,
                                callee_module=None,
                                kind="call",
                                reason="dynamic_call",
                            )
                        )
                elif isinstance(op, _IfOp):
                    t_names = dict(active_names)
                    t_prefs = dict(active_prefixes)
                    t_shad = set(shadowed)
                    _eval_scope_ops(op.then_ops, caller_key, t_names, t_prefs, t_shad)

                    e_names = dict(active_names)
                    e_prefs = dict(active_prefixes)
                    e_shad = set(shadowed)
                    _eval_scope_ops(op.else_ops, caller_key, e_names, e_prefs, e_shad)

                    merged_names = _merge_binding_maps(t_names, t_shad, e_names, e_shad)
                    merged_prefs = _merge_prefix_maps(t_prefs, t_shad, e_prefs, e_shad)
                    active_names.clear()
                    active_names.update(merged_names)
                    active_prefixes.clear()
                    active_prefixes.update(merged_prefs)
                    shadowed.clear()
                    shadowed.update(
                        (t_shad | e_shad) - {k for k, v in merged_names.items() if v is not _CONDITIONAL_UNBOUND}
                    )
                elif isinstance(op, _BranchOp):
                    orig_names = dict(active_names)
                    orig_prefs = dict(active_prefixes)
                    orig_shad = set(shadowed)
                    all_branch_names: list[tuple[dict[str, Any], dict[tuple[str, ...], Any], set[str]]] = []
                    for sub in op.sub_ops:
                        b_names = dict(orig_names)
                        b_prefs = dict(orig_prefs)
                        b_shad = set(orig_shad)
                        _eval_scope_ops(sub, caller_key, b_names, b_prefs, b_shad)
                        all_branch_names.append((b_names, b_prefs, b_shad))
                    for b_names, b_prefs, b_shad in all_branch_names:
                        shadowed.update(b_shad)
                        for k in b_names:
                            if k not in orig_names:
                                active_names[k] = _CONDITIONAL_UNBOUND
                    for k in list(active_names.keys()):
                        if k in shadowed:
                            active_names.pop(k, None)

        top_active: dict[str, Any] = {}
        top_prefs: dict[tuple[str, ...], Any] = {}
        top_shad: set[str] = set()
        _eval_scope_ops(mod_sdata3.top_ops, mid, top_active, top_prefs, top_shad)

        fn_ops_dict = dict(mod_sdata3.fn_ops)
        for fname in sorted(info.fn_names):
            f_assigned = info.fn_assigned_map.get(fname, frozenset())
            f_imp_names = info.fn_local_import_names_map.get(fname, frozenset())
            f_params = info.fn_params_map.get(fname, frozenset())
            f_shad: set[str] = set(info.rebound_names) | set(f_assigned) | set(f_params)
            f_active: dict[str, Any] = {
                k: v
                for k, v in info.name_bindings.items()
                if k not in info.rebound_names and k not in f_shad and k not in f_imp_names
            }
            f_prefs: dict[tuple[str, ...], Any] = {
                k: v
                for k, v in info.prefix_bindings.items()
                if k[0] not in info.rebound_names and k[0] not in f_shad and k[0] not in f_imp_names
            }
            _eval_scope_ops(fn_ops_dict.get(fname, ()), f"{mid}:{fname}", f_active, f_prefs, f_shad)

    call_edges_by_caller_mut: dict[str, list[str]] = {}
    for edge in call_edges:
        if edge.resolved and edge.kind == "call":
            call_edges_by_caller_mut.setdefault(edge.caller, []).append(edge.callee)

    sccs, recursive = _tarjan_sccs(fn_order, adj)
    cg = CallGraph(
        functions=tuple(fn_order),
        edges=tuple(call_edges),
        sccs=sccs,
        recursive_functions=tuple(sorted(recursive)),
        modules=tuple(modules_by_id.keys()),
        import_edges=tuple(import_edges),
    )
    return _ProjectModuleResolution(
        modules_by_id=modules_by_id,
        mod_by_rel_path=mod_by_rel_path,
        ambiguous_modules=ambiguous_modules,
        call_graph=cg,
        fn_key_to_loc=fn_key_to_loc,
        resolved_import_deps=resolved_import_deps,
        missing_import_specs={
            mid: tuple(sorted(set(specs))) for mid, specs in missing_specs.items()
        },
        incoming_callers=incoming_callers,
        call_edges_by_caller={k: tuple(v) for k, v in call_edges_by_caller_mut.items()},
        modules_with_sinks=frozenset(modules_with_sinks),
    )


def build_project_call_graph(
    files_by_rel: Mapping[str, str | ast.Module],
    *,
    module_path_aliases: Mapping[str, str] | None = None,
) -> CallGraph:
    """Build a unified cross-module static CallGraph for a Python project."""
    parsed: dict[str, ast.Module] = {}
    for rel_path, src_or_tree in files_by_rel.items():
        parsed[rel_path] = (
            ast.parse(src_or_tree, filename=rel_path)
            if isinstance(src_or_tree, str)
            else src_or_tree
        )
    return resolve_project_modules(parsed, module_path_aliases=module_path_aliases).call_graph
