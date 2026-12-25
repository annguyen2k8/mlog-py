"""DSL symbol detection and automatic import generation for Mindustry Logic decompiler.

Extracts all Mindustry Logic DSL symbols (intrinsics, enums, constants) actually used
in a decompiled program to produce self-contained Python DSL code with minimal imports.
SSOT: src.metadata.DSL_SYMBOLS and src.metadata.ALL_REGISTRY_ENUMS.
"""

import ast
from collections.abc import Iterable
from typing import Any, Callable, Optional, Union

from ..metadata import DSL_SYMBOLS

# Standard Python built-in functions that do not require importing from mlog
PYTHON_BUILTIN_FUNCTIONS: set[str] = {"min", "max"}


def _collect_expr_symbols(
    expr: Any,
    symbols: set[str],
    defined_funcs: Optional[set[str]] = None,
    defined_vars: Optional[set[str]] = None,
) -> None:
    """Recursively collect DSL symbols from an Expression IR node."""
    if expr is None:
        return

    cls_name = expr.__class__.__name__

    if cls_name == "CallExpr":
        func = getattr(expr, "func", "")
        if (
            func in DSL_SYMBOLS
            and func not in PYTHON_BUILTIN_FUNCTIONS
            and (not defined_funcs or func not in defined_funcs)
            and (not defined_vars or func not in defined_vars)
        ):
            symbols.add(func)
        for arg in getattr(expr, "args", []):
            _collect_expr_symbols(arg, symbols, defined_funcs, defined_vars)

    elif cls_name == "BinaryExpr":
        _collect_expr_symbols(getattr(expr, "left", None), symbols, defined_funcs, defined_vars)
        _collect_expr_symbols(getattr(expr, "right", None), symbols, defined_funcs, defined_vars)

    elif cls_name == "UnaryExpr":
        _collect_expr_symbols(getattr(expr, "operand", None), symbols, defined_funcs, defined_vars)

    elif cls_name == "VariableExpr":
        name = getattr(expr, "name", "")
        if "." in name:
            root = name.split(".", 1)[0]
            if (
                root in DSL_SYMBOLS
                and (not defined_funcs or root not in defined_funcs)
                and (not defined_vars or root not in defined_vars)
            ):
                symbols.add(root)
        elif (
            name == "null"
            and (not defined_funcs or name not in defined_funcs)
            and (not defined_vars or name not in defined_vars)
        ):
            symbols.add(name)

    elif cls_name == "UnknownExpr":
        raw = getattr(expr, "raw_text", "")
        if (
            raw in DSL_SYMBOLS
            and raw not in PYTHON_BUILTIN_FUNCTIONS
            and (not defined_funcs or raw not in defined_funcs)
            and (not defined_vars or raw not in defined_vars)
        ):
            symbols.add(raw)

    elif cls_name == "FormattedStringExpr":
        for part in getattr(expr, "parts", []):
            if hasattr(part, "to_python"):
                _collect_expr_symbols(part, symbols, defined_funcs, defined_vars)

    elif cls_name == "IfExpExpr":
        _collect_expr_symbols(getattr(expr, "test", None), symbols, defined_funcs, defined_vars)
        _collect_expr_symbols(getattr(expr, "body", None), symbols, defined_funcs, defined_vars)
        _collect_expr_symbols(getattr(expr, "orelse", None), symbols, defined_funcs, defined_vars)


def _collect_instruction_symbols(instr: Any, symbols: set[str]) -> None:
    """Collect DSL symbols required by a single raw MlogInstruction."""
    if instr is None:
        return
    if getattr(instr, "is_jump", False):
        symbols.add("jump")
        return
    op = getattr(instr, "opcode", "")
    args = getattr(instr, "args", ())
    if op == "set":
        if len(args) == 2:
            dest = args[0]
            if not (dest.isidentifier() and not dest.startswith("@")):
                symbols.add("set")
        else:
            symbols.add("set")
    elif op == "op":
        # Only add op if it is not a min/max op
        op_name = args[0] if len(args) > 0 else ""
        if op_name not in PYTHON_BUILTIN_FUNCTIONS:
            symbols.add("op")
    elif op in ("noop", "stop", "end", "wait"):
        symbols.add(op)
    elif op == "draw":
        symbols.add("draw")
        if (
            len(args) >= 4
            and args[0] == "print"
            and (
                args[3].startswith("@")
                or args[3]
                in (
                    "center",
                    "top",
                    "bottom",
                    "left",
                    "right",
                    "topLeft",
                    "topRight",
                    "bottomLeft",
                    "bottomRight",
                )
            )
        ):
            symbols.add("Align")
    elif op in DSL_SYMBOLS and op not in PYTHON_BUILTIN_FUNCTIONS:
        symbols.add(op)


def _collect_scope_defined_vars(nodes: Iterable[Any], defined_vars: set[str]) -> None:
    """Collect user-defined names in the current IR scope without crossing FunctionDef boundaries."""
    for node in nodes:
        if node is None:
            continue
        cls_name = node.__class__.__name__
        if cls_name in ("AssignNode", "CallNode"):
            target = getattr(node, "target", None)
            if isinstance(target, str) and target.isidentifier() and not target.startswith("@"):
                defined_vars.add(target)
        elif cls_name == "FunctionDef":
            name = getattr(node, "name", None)
            if isinstance(name, str) and name.isidentifier():
                defined_vars.add(name)
        elif cls_name == "IfNode":
            _collect_scope_defined_vars(getattr(node, "then_body", ()), defined_vars)
            _collect_scope_defined_vars(getattr(node, "else_body", ()), defined_vars)
        elif cls_name == "WhileNode":
            _collect_scope_defined_vars(getattr(node, "body", ()), defined_vars)


def _collect_defined_vars(nodes: Iterable[Any], defined_vars: set[str]) -> None:
    """Collect user-defined variable and parameter names from StructuredNodes."""
    for node in nodes:
        if node is None:
            continue
        cls_name = node.__class__.__name__
        if cls_name in ("AssignNode", "CallNode"):
            target = getattr(node, "target", None)
            if isinstance(target, str) and target.isidentifier() and not target.startswith("@"):
                defined_vars.add(target)
        elif cls_name == "IfNode":
            _collect_defined_vars(getattr(node, "then_body", ()), defined_vars)
            _collect_defined_vars(getattr(node, "else_body", ()), defined_vars)
        elif cls_name == "WhileNode":
            _collect_defined_vars(getattr(node, "body", ()), defined_vars)
        elif cls_name == "FunctionDef":
            for param in getattr(node, "param_names", ()):
                defined_vars.add(param)
            _collect_defined_vars(getattr(node, "body", ()), defined_vars)


def _collect_node_symbols(
    node: Any,
    symbols: set[str],
    defined_funcs: Optional[set[str]] = None,
    defined_vars: Optional[set[str]] = None,
) -> None:
    """Collect DSL symbols from a StructuredNode or FunctionDef using lexical scope bindings."""
    if node is None:
        return

    cls_name = node.__class__.__name__

    if cls_name == "AssignNode":
        target = getattr(node, "target", "")
        if not target.isidentifier() or target.startswith("@"):
            symbols.add("set")
        _collect_expr_symbols(getattr(node, "value", None), symbols, defined_funcs, defined_vars)

    elif cls_name == "ExprStmtNode":
        _collect_expr_symbols(getattr(node, "expr", None), symbols, defined_funcs, defined_vars)

    elif cls_name == "CallNode":
        func_name = getattr(node, "func_name", "")
        if (
            func_name in DSL_SYMBOLS
            and func_name not in PYTHON_BUILTIN_FUNCTIONS
            and (not defined_funcs or func_name not in defined_funcs)
            and (not defined_vars or func_name not in defined_vars)
        ):
            symbols.add(func_name)
        for arg in getattr(node, "args", []):
            _collect_expr_symbols(arg, symbols, defined_funcs, defined_vars)

    elif cls_name == "ReturnNode":
        _collect_expr_symbols(getattr(node, "value", None), symbols, defined_funcs, defined_vars)

    elif cls_name == "IfNode":
        _collect_expr_symbols(getattr(node, "condition_expr", None), symbols, defined_funcs, defined_vars)
        for child in getattr(node, "then_body", []):
            _collect_node_symbols(child, symbols, defined_funcs, defined_vars)
        for child in getattr(node, "else_body", []):
            _collect_node_symbols(child, symbols, defined_funcs, defined_vars)

    elif cls_name == "WhileNode":
        _collect_expr_symbols(getattr(node, "condition_expr", None), symbols, defined_funcs, defined_vars)
        for child in getattr(node, "body", []):
            _collect_node_symbols(child, symbols, defined_funcs, defined_vars)

    elif cls_name == "FunctionDef":
        fn_bound: set[str] = set(defined_vars or ())
        if defined_funcs:
            fn_bound.update(defined_funcs)
        for param in getattr(node, "param_names", ()):
            if isinstance(param, str) and param:
                fn_bound.add(param)
        body = getattr(node, "body", ()) or ()
        _collect_scope_defined_vars(body, fn_bound)
        for child in body:
            _collect_node_symbols(child, symbols, defined_funcs, fn_bound)

    elif cls_name == "InstructionNode":
        _collect_instruction_symbols(getattr(node, "instruction", None), symbols)

    elif cls_name == "UnstructuredNode":
        for instr in getattr(node, "instructions", []):
            _collect_instruction_symbols(instr, symbols)


def collect_used_dsl_symbols(program: Any) -> set[str]:
    """Collect all DSL symbols referenced in a StructuredProgram or FunctionProgram IR."""
    symbols: set[str] = set()
    functions = getattr(program, "functions", ()) or ()
    defined_funcs: set[str] = {
        getattr(func, "name", "")
        for func in functions
        if getattr(func, "name", "")
    }

    stmts = getattr(program, "global_statements", None)
    if stmts is None:
        stmts = getattr(program, "body", ()) or ()

    module_defined_vars: set[str] = set(getattr(program, "defined_variables", ()) or ())
    _collect_scope_defined_vars(stmts, module_defined_vars)
    module_bound: set[str] = defined_funcs | module_defined_vars

    for func in functions:
        _collect_node_symbols(func, symbols, defined_funcs, module_bound)

    for stmt in stmts:
        _collect_node_symbols(stmt, symbols, defined_funcs, module_bound)

    return (symbols - PYTHON_BUILTIN_FUNCTIONS) - defined_funcs


class _LexicalScope:
    """Represents a single Python lexical scope for free-symbol analysis."""

    def __init__(
        self,
        is_module: bool = False,
        is_class: bool = False,
        is_comprehension: bool = False,
    ) -> None:
        self.is_module = is_module
        self.is_class = is_class
        self.is_comprehension = is_comprehension
        self.param_names: set[str] = set()
        self.assigned_names: set[str] = set()
        self.assigned_so_far: set[str] = set()
        self.used_names: set[str] = set()
        self.global_names: set[str] = set()
        self.nonlocal_names: set[str] = set()
        self.children: list[_LexicalScope] = []


def _propagate_globals(scope: _LexicalScope, module_scope: _LexicalScope) -> None:
    """Propagate assignments to names declared ``global`` into module scope."""
    if not scope.is_module:
        global_assigned = scope.assigned_names & scope.global_names
        if global_assigned:
            module_scope.assigned_names.update(global_assigned)
    for child in scope.children:
        _propagate_globals(child, module_scope)


class _DSLSymbolASTVisitor(ast.NodeVisitor):
    """Lexical-scope-aware AST visitor collecting free symbol references."""

    def __init__(self) -> None:
        self.module_scope = _LexicalScope(is_module=True)
        self.scope_stack: list[_LexicalScope] = [self.module_scope]

    def visit(self, node: ast.AST) -> None:
        handler = _AST_DISPATCH.get(type(node))
        if handler is not None:
            handler(self, node)
            return
        super().visit(node)

    def _visit_noop(self, node: ast.AST) -> None:
        return None

    def _visit_module(self, node: ast.Module) -> None:
        visit = self.visit
        for stmt in node.body:
            visit(stmt)

    def _visit_expr_stmt(self, node: ast.Expr) -> None:
        self.visit(node.value)

    def _visit_return(self, node: ast.Return) -> None:
        if node.value is not None:
            self.visit(node.value)

    def _visit_while(self, node: ast.While) -> None:
        visit = self.visit
        visit(node.test)
        for stmt in node.body:
            visit(stmt)
        for stmt in node.orelse:
            visit(stmt)

    def _visit_binop(self, node: ast.BinOp) -> None:
        self.visit(node.left)
        self.visit(node.right)

    def _visit_boolop(self, node: ast.BoolOp) -> None:
        visit = self.visit
        for v in node.values:
            visit(v)

    def _visit_compare(self, node: ast.Compare) -> None:
        visit = self.visit
        visit(node.left)
        for comp in node.comparators:
            visit(comp)

    def _visit_unaryop(self, node: ast.UnaryOp) -> None:
        self.visit(node.operand)

    def _visit_call(self, node: ast.Call) -> None:
        visit = self.visit
        visit(node.func)
        for arg in node.args:
            visit(arg)
        for kw in node.keywords:
            visit(kw.value)

    def _visit_attribute(self, node: ast.Attribute) -> None:
        self.visit(node.value)

    def _visit_subscript(self, node: ast.Subscript) -> None:
        self.visit(node.value)
        self.visit(node.slice)

    def _visit_slice(self, node: ast.Slice) -> None:
        if node.lower is not None:
            self.visit(node.lower)
        if node.upper is not None:
            self.visit(node.upper)
        if node.step is not None:
            self.visit(node.step)

    def _visit_ifexp(self, node: ast.IfExp) -> None:
        self.visit(node.test)
        self.visit(node.body)
        self.visit(node.orelse)

    def _visit_joinedstr(self, node: ast.JoinedStr) -> None:
        visit = self.visit
        for v in node.values:
            visit(v)

    def _visit_formattedvalue(self, node: ast.FormattedValue) -> None:
        self.visit(node.value)
        if node.format_spec is not None:
            self.visit(node.format_spec)

    def _visit_sequence(self, node: Any) -> None:
        visit = self.visit
        for elt in node.elts:
            visit(elt)

    def _visit_dict(self, node: ast.Dict) -> None:
        visit = self.visit
        for k in node.keys:
            if k is not None:
                visit(k)
        for v in node.values:
            visit(v)

    def _visit_opt_value(self, node: Any) -> None:
        if node.value is not None:
            self.visit(node.value)

    def _visit_delete(self, node: ast.Delete) -> None:
        visit = self.visit
        for target in node.targets:
            visit(target)

    def _visit_raise(self, node: ast.Raise) -> None:
        if node.exc is not None:
            self.visit(node.exc)
        if node.cause is not None:
            self.visit(node.cause)

    def _visit_assert(self, node: ast.Assert) -> None:
        self.visit(node.test)
        if node.msg is not None:
            self.visit(node.msg)

    def _bind_name(self, name: str, scope: Optional[_LexicalScope] = None) -> None:
        target_scope = scope if scope is not None else self.scope_stack[-1]
        target_scope.assigned_names.add(name)
        if target_scope.is_module:
            target_scope.assigned_so_far.add(name)

    def _visit_func_def(self, node: Union[ast.FunctionDef, ast.AsyncFunctionDef]) -> None:
        enclosing = self.scope_stack[-1]
        for dec in node.decorator_list:
            self.visit(dec)
        args = node.args
        for default in args.defaults:
            self.visit(default)
        for default in args.kw_defaults:
            if default is not None:
                self.visit(default)
        for arg in (*args.posonlyargs, *args.args, *args.kwonlyargs):
            if arg.annotation is not None:
                self.visit(arg.annotation)
        if args.vararg and args.vararg.annotation is not None:
            self.visit(args.vararg.annotation)
        if args.kwarg and args.kwarg.annotation is not None:
            self.visit(args.kwarg.annotation)
        if node.returns is not None:
            self.visit(node.returns)

        self._bind_name(node.name)

        fn_scope = _LexicalScope()
        for arg in (*args.posonlyargs, *args.args, *args.kwonlyargs):
            fn_scope.param_names.add(arg.arg)
        if args.vararg:
            fn_scope.param_names.add(args.vararg.arg)
        if args.kwarg:
            fn_scope.param_names.add(args.kwarg.arg)

        enclosing.children.append(fn_scope)
        self.scope_stack.append(fn_scope)
        try:
            for stmt in node.body:
                self.visit(stmt)
        finally:
            self.scope_stack.pop()

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self._visit_func_def(node)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self._visit_func_def(node)

    def visit_Lambda(self, node: ast.Lambda) -> None:
        enclosing = self.scope_stack[-1]
        args = node.args
        for default in args.defaults:
            self.visit(default)
        for default in args.kw_defaults:
            if default is not None:
                self.visit(default)

        lam_scope = _LexicalScope()
        for arg in (*args.posonlyargs, *args.args, *args.kwonlyargs):
            lam_scope.param_names.add(arg.arg)
        if args.vararg:
            lam_scope.param_names.add(args.vararg.arg)
        if args.kwarg:
            lam_scope.param_names.add(args.kwarg.arg)

        enclosing.children.append(lam_scope)
        self.scope_stack.append(lam_scope)
        try:
            self.visit(node.body)
        finally:
            self.scope_stack.pop()

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        enclosing = self.scope_stack[-1]
        for dec in node.decorator_list:
            self.visit(dec)
        for base in node.bases:
            self.visit(base)
        for kw in node.keywords:
            self.visit(kw.value)

        self._bind_name(node.name)

        cls_scope = _LexicalScope(is_class=True)
        enclosing.children.append(cls_scope)
        self.scope_stack.append(cls_scope)
        try:
            for stmt in node.body:
                self.visit(stmt)
        finally:
            self.scope_stack.pop()

    def visit_Assign(self, node: ast.Assign) -> None:
        self.visit(node.value)
        for target in node.targets:
            self.visit(target)

    def visit_AnnAssign(self, node: ast.AnnAssign) -> None:
        self.visit(node.annotation)
        if node.value is not None:
            self.visit(node.value)
        self.visit(node.target)

    def visit_AugAssign(self, node: ast.AugAssign) -> None:
        self.visit(node.value)
        self.visit(node.target)

    def visit_NamedExpr(self, node: ast.NamedExpr) -> None:
        self.visit(node.value)
        target = node.target
        if type(target) is ast.Name:
            target_scope = self.scope_stack[-1]
            if target_scope.is_comprehension:
                for s in reversed(self.scope_stack[:-1]):
                    if not s.is_comprehension:
                        target_scope = s
                        break
            self._bind_name(target.id, target_scope)
        else:
            self.visit(target)

    def visit_If(self, node: ast.If) -> None:
        self.visit(node.test)
        scope = self.scope_stack[-1]
        if not scope.is_module:
            for stmt in node.body:
                self.visit(stmt)
            for stmt in node.orelse:
                self.visit(stmt)
            return

        before = set(scope.assigned_so_far)
        for stmt in node.body:
            self.visit(stmt)
        then_assigned = set(scope.assigned_so_far)

        scope.assigned_so_far = set(before)
        for stmt in node.orelse:
            self.visit(stmt)
        else_assigned = scope.assigned_so_far

        scope.assigned_so_far = then_assigned | else_assigned

    def _visit_try_stmt(self, node: Any) -> None:
        scope = self.scope_stack[-1]
        if not scope.is_module:
            for stmt in node.body:
                self.visit(stmt)
            for handler in node.handlers:
                self.visit(handler)
            for stmt in node.orelse:
                self.visit(stmt)
            for stmt in node.finalbody:
                self.visit(stmt)
            return

        before = set(scope.assigned_so_far)
        for stmt in node.body:
            self.visit(stmt)
        for stmt in node.orelse:
            self.visit(stmt)
        success_assigned = set(scope.assigned_so_far)

        handler_assigned: set[str] = set()
        for handler in node.handlers:
            scope.assigned_so_far = set(before)
            self.visit(handler)
            handler_assigned.update(scope.assigned_so_far)

        scope.assigned_so_far = success_assigned | handler_assigned
        for stmt in node.finalbody:
            self.visit(stmt)

    def visit_Try(self, node: ast.Try) -> None:
        self._visit_try_stmt(node)

    def visit_TryStar(self, node: Any) -> None:
        self._visit_try_stmt(node)

    def visit_For(self, node: ast.For) -> None:
        self.visit(node.iter)
        self.visit(node.target)
        for stmt in node.body:
            self.visit(stmt)
        for stmt in node.orelse:
            self.visit(stmt)

    def visit_AsyncFor(self, node: ast.AsyncFor) -> None:
        self.visit(node.iter)
        self.visit(node.target)
        for stmt in node.body:
            self.visit(stmt)
        for stmt in node.orelse:
            self.visit(stmt)

    def visit_With(self, node: ast.With) -> None:
        for item in node.items:
            self.visit(item.context_expr)
            if item.optional_vars is not None:
                self.visit(item.optional_vars)
        for stmt in node.body:
            self.visit(stmt)

    def visit_AsyncWith(self, node: ast.AsyncWith) -> None:
        for item in node.items:
            self.visit(item.context_expr)
            if item.optional_vars is not None:
                self.visit(item.optional_vars)
        for stmt in node.body:
            self.visit(stmt)

    def visit_ExceptHandler(self, node: ast.ExceptHandler) -> None:
        if node.type is not None:
            self.visit(node.type)
        if node.name:
            self._bind_name(node.name)
        for stmt in node.body:
            self.visit(stmt)

    def _visit_comprehension(self, node: Any, element_nodes: Iterable[ast.AST]) -> None:
        enclosing = self.scope_stack[-1]
        generators = getattr(node, "generators", ())
        if generators:
            self.visit(generators[0].iter)

        comp_scope = _LexicalScope(is_comprehension=True)
        enclosing.children.append(comp_scope)
        self.scope_stack.append(comp_scope)
        try:
            for idx, gen in enumerate(generators):
                if idx > 0:
                    self.visit(gen.iter)
                self.visit(gen.target)
                for cond in gen.ifs:
                    self.visit(cond)
            for elem in element_nodes:
                self.visit(elem)
        finally:
            self.scope_stack.pop()

    def visit_ListComp(self, node: ast.ListComp) -> None:
        self._visit_comprehension(node, (node.elt,))

    def visit_SetComp(self, node: ast.SetComp) -> None:
        self._visit_comprehension(node, (node.elt,))

    def visit_GeneratorExp(self, node: ast.GeneratorExp) -> None:
        self._visit_comprehension(node, (node.elt,))

    def visit_DictComp(self, node: ast.DictComp) -> None:
        self._visit_comprehension(node, (node.key, node.value))

    def visit_Global(self, node: ast.Global) -> None:
        self.scope_stack[-1].global_names.update(node.names)

    def visit_Nonlocal(self, node: ast.Nonlocal) -> None:
        self.scope_stack[-1].nonlocal_names.update(node.names)

    def visit_Name(self, node: ast.Name) -> None:
        scope = self.scope_stack[-1]
        ctx = type(node.ctx)
        if ctx is ast.Load:
            if not scope.is_module or node.id not in scope.assigned_so_far:
                scope.used_names.add(node.id)
        elif ctx is ast.Store or ctx is ast.Del:
            self._bind_name(node.id)

    def collect_free_names(self) -> set[str]:
        """Resolve and return all names referenced free across all lexical scopes."""
        _propagate_globals(self.module_scope, self.module_scope)
        module_bound = self.module_scope.param_names | (
            self.module_scope.assigned_names
            - self.module_scope.global_names
            - self.module_scope.nonlocal_names
        )
        free: set[str] = set()

        def _resolve(scope: _LexicalScope, enclosing_bound: set[str]) -> None:
            local_bound = scope.param_names | (
                scope.assigned_names - scope.global_names - scope.nonlocal_names
            )
            for name in scope.used_names:
                if not scope.is_module and name in local_bound:
                    continue
                if name in scope.global_names:
                    if name not in module_bound:
                        free.add(name)
                elif name in scope.nonlocal_names:
                    if name not in enclosing_bound:
                        free.add(name)
                elif not scope.is_module and name in enclosing_bound:
                    continue
                else:
                    free.add(name)

            next_enclosing = enclosing_bound if scope.is_class else (enclosing_bound | local_bound)
            for child in scope.children:
                _resolve(child, next_enclosing)

        _resolve(self.module_scope, set())
        return free


_AST_DISPATCH: dict[type, Callable[[_DSLSymbolASTVisitor, Any], None]] = {
    ast.Constant: _DSLSymbolASTVisitor._visit_noop,
    ast.Name: _DSLSymbolASTVisitor.visit_Name,
    ast.Attribute: _DSLSymbolASTVisitor._visit_attribute,
    ast.Call: _DSLSymbolASTVisitor._visit_call,
    ast.BinOp: _DSLSymbolASTVisitor._visit_binop,
    ast.Compare: _DSLSymbolASTVisitor._visit_compare,
    ast.BoolOp: _DSLSymbolASTVisitor._visit_boolop,
    ast.UnaryOp: _DSLSymbolASTVisitor._visit_unaryop,
    ast.Expr: _DSLSymbolASTVisitor._visit_expr_stmt,
    ast.Assign: _DSLSymbolASTVisitor.visit_Assign,
    ast.AugAssign: _DSLSymbolASTVisitor.visit_AugAssign,
    ast.AnnAssign: _DSLSymbolASTVisitor.visit_AnnAssign,
    ast.NamedExpr: _DSLSymbolASTVisitor.visit_NamedExpr,
    ast.Return: _DSLSymbolASTVisitor._visit_return,
    ast.If: _DSLSymbolASTVisitor.visit_If,
    ast.While: _DSLSymbolASTVisitor._visit_while,
    ast.For: _DSLSymbolASTVisitor.visit_For,
    ast.AsyncFor: _DSLSymbolASTVisitor.visit_AsyncFor,
    ast.With: _DSLSymbolASTVisitor.visit_With,
    ast.AsyncWith: _DSLSymbolASTVisitor.visit_AsyncWith,
    ast.Try: _DSLSymbolASTVisitor.visit_Try,
    ast.ExceptHandler: _DSLSymbolASTVisitor.visit_ExceptHandler,
    ast.FunctionDef: _DSLSymbolASTVisitor.visit_FunctionDef,
    ast.AsyncFunctionDef: _DSLSymbolASTVisitor.visit_AsyncFunctionDef,
    ast.Lambda: _DSLSymbolASTVisitor.visit_Lambda,
    ast.ClassDef: _DSLSymbolASTVisitor.visit_ClassDef,
    ast.ListComp: _DSLSymbolASTVisitor.visit_ListComp,
    ast.SetComp: _DSLSymbolASTVisitor.visit_SetComp,
    ast.GeneratorExp: _DSLSymbolASTVisitor.visit_GeneratorExp,
    ast.DictComp: _DSLSymbolASTVisitor.visit_DictComp,
    ast.Global: _DSLSymbolASTVisitor.visit_Global,
    ast.Nonlocal: _DSLSymbolASTVisitor.visit_Nonlocal,
    ast.Module: _DSLSymbolASTVisitor._visit_module,
    ast.Subscript: _DSLSymbolASTVisitor._visit_subscript,
    ast.Slice: _DSLSymbolASTVisitor._visit_slice,
    ast.IfExp: _DSLSymbolASTVisitor._visit_ifexp,
    ast.JoinedStr: _DSLSymbolASTVisitor._visit_joinedstr,
    ast.FormattedValue: _DSLSymbolASTVisitor._visit_formattedvalue,
    ast.List: _DSLSymbolASTVisitor._visit_sequence,
    ast.Tuple: _DSLSymbolASTVisitor._visit_sequence,
    ast.Set: _DSLSymbolASTVisitor._visit_sequence,
    ast.Dict: _DSLSymbolASTVisitor._visit_dict,
    ast.Starred: _DSLSymbolASTVisitor._visit_opt_value,
    ast.Await: _DSLSymbolASTVisitor._visit_opt_value,
    ast.Yield: _DSLSymbolASTVisitor._visit_opt_value,
    ast.YieldFrom: _DSLSymbolASTVisitor._visit_opt_value,
    ast.Delete: _DSLSymbolASTVisitor._visit_delete,
    ast.Raise: _DSLSymbolASTVisitor._visit_raise,
    ast.Assert: _DSLSymbolASTVisitor._visit_assert,
    ast.Pass: _DSLSymbolASTVisitor._visit_noop,
    ast.Break: _DSLSymbolASTVisitor._visit_noop,
    ast.Continue: _DSLSymbolASTVisitor._visit_noop,
    ast.Import: _DSLSymbolASTVisitor._visit_noop,
    ast.ImportFrom: _DSLSymbolASTVisitor._visit_noop,
    ast.Load: _DSLSymbolASTVisitor._visit_noop,
    ast.Store: _DSLSymbolASTVisitor._visit_noop,
    ast.Del: _DSLSymbolASTVisitor._visit_noop,
}
if hasattr(ast, "TryStar"):
    _AST_DISPATCH[ast.TryStar] = _DSLSymbolASTVisitor.visit_TryStar


def extract_dsl_symbols_from_ast(code: str) -> set[str]:
    """Parse generated Python code and extract all free DSL symbols from AST."""
    try:
        tree = ast.parse(code)
    except (SyntaxError, ValueError, RecursionError):
        return set()

    visitor = _DSLSymbolASTVisitor()
    visitor.visit(tree)
    free_names = (visitor.collect_free_names() & DSL_SYMBOLS) - PYTHON_BUILTIN_FUNCTIONS
    return free_names


def get_required_dsl_imports(program: Any, rendered_body: Optional[str] = None) -> set[str]:
    """Get complete, verified set of DSL symbols that need to be imported.

    Derives symbols from program IR and optionally verifies/augments via AST analysis
    of rendered Python body code.
    """
    symbols = collect_used_dsl_symbols(program)
    if rendered_body:
        ast_symbols = extract_dsl_symbols_from_ast(rendered_body)
        symbols.update(ast_symbols)
    symbols -= PYTHON_BUILTIN_FUNCTIONS
    return symbols


def format_import_header(symbols: Iterable[str]) -> str:
    """Format minimal canonical 'from mlog import ...' header string.

    Returns empty string if symbols is empty.
    """
    sorted_syms = sorted(set(symbols))
    if not sorted_syms:
        return ""
    return f"from mlog import {', '.join(sorted_syms)}"
