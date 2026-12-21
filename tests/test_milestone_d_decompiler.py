"""Regression tests for Milestone D1 decompiler correctness (D1.1, D1.2, D1.3)."""

import ast
import unittest

from mlog import compile_py
from mlog.decompiler import (
    AssignNode,
    BinaryExpr,
    ConstantExpr,
    DataflowTransformer,
    IfNode,
    InstructionNode,
    PassNode,
    StructuredProgram,
    UnstructuredNode,
    VariableExpr,
    WhileNode,
    decompile,
    decompile_with_source_map,
)
from mlog.decompiler.instruction import MlogInstruction
from mlog.decompiler.structured_ir import BreakNode
from mlog.errors import SourceLocation


def _assert_all_reads_assigned(testcase: unittest.TestCase, py_code: str, prefix: str = "tmp_val_") -> None:
    """Verify every read of a `prefix*` variable is preceded by an assignment in AST."""
    tree = ast.parse(py_code)
    assigned = set()

    def check_node(node: ast.AST) -> None:
        if isinstance(node, ast.Assign):
            check_node(node.value)
            for tgt in node.targets:
                if isinstance(tgt, ast.Name):
                    assigned.add(tgt.id)
            return
        if isinstance(node, ast.AugAssign):
            check_node(node.value)
            if isinstance(node.target, ast.Name):
                assigned.add(node.target.id)
            return
        if isinstance(node, ast.FunctionDef):
            fn_assigned = set(assigned) | {arg.arg for arg in node.args.args}
            _check_stmts(node.body, fn_assigned)
            return
        if isinstance(node, ast.If):
            check_node(node.test)
            _check_stmts(node.body, set(assigned))
            _check_stmts(node.orelse, set(assigned))
            return
        if isinstance(node, ast.While):
            check_node(node.test)
            _check_stmts(node.body, set(assigned))
            _check_stmts(node.orelse, set(assigned))
            return
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load):
            if node.id.startswith(prefix):
                testcase.assertIn(
                    node.id,
                    assigned,
                    f"Unassigned temporary {node.id!r} read in:\n{py_code}",
                )
            return
        for child in ast.iter_child_nodes(node):
            check_node(child)

    def _check_stmts(stmts, scope_assigned):
        nonlocal assigned
        prev = assigned
        assigned = scope_assigned
        try:
            for s in stmts:
                check_node(s)
        finally:
            assigned = prev

    _check_stmts(tree.body, assigned)


class TestD11DataflowLatchTemporaries(unittest.TestCase):
    """D1.1: Loop latch temporaries shared across guard and back-edge must not be dropped."""

    def test_for_range_expr_inside_function_assigns_tmp_val_before_latch(self):
        src = (
            "from mlog import stop\n"
            "def combine(u, v):\n"
            "    return (u + 2) * (v + 3)\n"
            "n = 4\n"
            "acc = 0\n"
            "for i in range(0, n + 1):\n"
            "    p = (i + 1) * (i + 2)\n"
            "    if i % 2 == 0:\n"
            "        r = p + combine(i, i + 1)\n"
            "    else:\n"
            "        r = p + combine(i + 2, i + 3)\n"
            "    acc += r\n"
            "stop()\n"
        )
        for opt in (False, True):
            with self.subTest(optimize=opt):
                mlog = compile_py(src, allow_functions=True, optimize=opt).mlog
                py = decompile(mlog)
                _assert_all_reads_assigned(self, py)
                recompiled = compile_py(py, allow_functions=True)
                self.assertTrue(recompiled.mlog.strip())

    def test_for_range_expr_minimal_function_and_top_level(self):
        src_fn = (
            "from mlog import read, print\n"
            "def sum_to(k):\n"
            "    s = 0\n"
            "    for i in range(0, k + 1):\n"
            "        s += i\n"
            "    return s\n"
            'n = read("cell1", 0)\n'
            "print(sum_to(n))\n"
        )
        src_top = (
            "from mlog import read, print\n"
            'n = read("cell1", 0)\n'
            "s = 0\n"
            "for i in range(0, n + 1):\n"
            "    s += i\n"
            "print(s)\n"
        )
        for name, src in (("fn", src_fn), ("top", src_top)):
            for opt in (False, True):
                with self.subTest(case=name, optimize=opt):
                    mlog = compile_py(src, allow_functions=True, optimize=opt).mlog
                    py = decompile(mlog)
                    _assert_all_reads_assigned(self, py)
                    compile_py(py, allow_functions=True)

    def test_guarded_loop_with_internal_header_jump_preserves_bound_temp(self):
        mlog = (
            "read n cell1 0\n"
            "set i 0\n"
            "op add __tmp0 n 1\n"
            "jump 9 greaterThanEq i __tmp0\n"
            "jump 7 equal i 2\n"
            "jump 4 always 0 0\n"
            "op add s s i\n"
            "op add i i 1\n"
            "jump 4 lessThan i __tmp0\n"
            "print s\n"
        )
        py = decompile(mlog)
        _assert_all_reads_assigned(self, py)
        self.assertIn("= n + 1", py)
        compile_py(py)

    def test_dataflow_counts_uses_across_nested_if_and_while(self):
        # Temporary used in outer IfNode condition AND nested WhileNode latch
        tmp = "__tmp0"
        assign_tmp = AssignNode(
            target=tmp,
            value=BinaryExpr("+", VariableExpr("n"), ConstantExpr(1)),
            source_addresses=[0],
        )
        latch_break = IfNode(
            condition_str="i >= __tmp0",
            condition_expr=BinaryExpr(">=", VariableExpr("i"), VariableExpr(tmp)),
            then_body=[BreakNode(loop_id=1, source_addresses=[3])],
            else_body=[],
            source_addresses=[3],
        )
        while_node = WhileNode(
            condition_str="True",
            condition_expr=ConstantExpr(True),
            body=[latch_break],
            loop_id=1,
            source_addresses=[2],
        )
        outer_if = IfNode(
            condition_str="i < __tmp0",
            condition_expr=BinaryExpr("<", VariableExpr("i"), VariableExpr(tmp)),
            then_body=[while_node],
            else_body=[],
            source_addresses=[1],
        )
        prog = StructuredProgram(body=[assign_tmp, outer_if], is_fully_structured=True)
        out = DataflowTransformer().transform_program(prog)
        self.assertIsInstance(out.body[0], AssignNode)
        self.assertEqual(out.body[0].target, tmp)

    def test_dataflow_counts_uses_across_while_cond_and_body(self):
        tmp = "__tmp0"
        assign_tmp = AssignNode(
            target=tmp,
            value=BinaryExpr("+", VariableExpr("n"), ConstantExpr(1)),
            source_addresses=[0],
        )
        inner_if = IfNode(
            condition_str="x == __tmp0",
            condition_expr=BinaryExpr("==", VariableExpr("x"), VariableExpr(tmp)),
            then_body=[PassNode()],
            else_body=[],
            source_addresses=[2],
        )
        while_node = WhileNode(
            condition_str="i < __tmp0",
            condition_expr=BinaryExpr("<", VariableExpr("i"), VariableExpr(tmp)),
            body=[inner_if],
            loop_id=1,
            source_addresses=[1],
        )
        prog = StructuredProgram(body=[assign_tmp, while_node], is_fully_structured=True)
        out = DataflowTransformer().transform_program(prog)
        self.assertIsInstance(out.body[0], AssignNode)
        self.assertEqual(out.body[0].target, tmp)

    def test_dataflow_respects_unstructured_node_reads_and_writes(self):
        loc = SourceLocation(filename="t.mlog", line=1, col=1)
        read_instr = MlogInstruction(address=1, opcode="print", args=("__tmp0",), loc=loc)
        assign_tmp = AssignNode(
            target="__tmp0",
            value=BinaryExpr("+", VariableExpr("a"), ConstantExpr(1)),
            source_addresses=[0],
        )
        unstruct = UnstructuredNode(reason="test", instructions=[read_instr])
        use2 = AssignNode(target="y", value=VariableExpr("__tmp0"), source_addresses=[2])
        out = DataflowTransformer().transform_scope([assign_tmp, unstruct, use2])
        self.assertIsInstance(out[0], AssignNode)
        self.assertEqual(out[0].target, "__tmp0")

        # Intervening write in UnstructuredNode must block inlining across it
        write_instr = MlogInstruction(address=1, opcode="set", args=("a", "99"), loc=loc)
        assign_tmp2 = AssignNode(
            target="__tmp1",
            value=BinaryExpr("+", VariableExpr("a"), ConstantExpr(1)),
            source_addresses=[0],
        )
        unstruct_w = UnstructuredNode(reason="test", instructions=[write_instr])
        use_after = AssignNode(target="z", value=VariableExpr("__tmp1"), source_addresses=[2])
        out_w = DataflowTransformer().transform_scope([assign_tmp2, unstruct_w, use_after])
        self.assertIsInstance(out_w[0], AssignNode)
        self.assertEqual(out_w[0].target, "__tmp1")


class TestD12StructurerTerminalBranches(unittest.TestCase):
    """D1.2: Conditional branches targeting n_instructions must preserve loc and semantics."""

    def test_conditional_branch_to_eof_inside_if_else_boundary(self):
        mlog = (
            "set x 1\n"
            "jump 4 equal x 0\n"
            "jump 5 equal z 0\n"
            "jump 5 always 0 0\n"
            "set y 3\n"
        )
        py, smap = decompile_with_source_map(mlog, filename="eof_else.mlog")
        ast.parse(py)
        self.assertNotIn("UNSTRUCTURED REGION", py)
        self.assertNotIn("missing 1 required positional argument", py)
        self.assertIn("if x != 0:", py)
        self.assertIn("if z == 0:", py)
        self.assertIn("end()", py)
        self.assertIn("else:", py)
        self.assertIn("y = 3", py)
        self.assertEqual(smap.missing_addresses(5), [])
        recompiled = compile_py(py, validate=True).mlog
        self.assertIn("end", recompiled)

    def test_conditional_branch_to_eof_when_stop_address_is_n_minus_1(self):
        mlog = (
            "set x 1\n"
            "set z 0\n"
            "jump 5 equal x 0\n"
            "jump 6 equal z 0\n"
            "set a 1\n"
            "set y 3\n"
        )
        py, smap = decompile_with_source_map(mlog, filename="eof_edge.mlog")
        ast.parse(py)
        self.assertNotIn("UNSTRUCTURED REGION", py)
        self.assertIn("end()", py)
        self.assertIn("a = 1", py)
        self.assertIn("y = 3", py)
        self.assertEqual(smap.missing_addresses(6), [])
        compile_py(py, validate=True)

    def test_conditional_branch_to_eof_inside_else_or_nested_if(self):
        mlog = (
            "set a 1\n"
            "set b 2\n"
            "jump 5 equal a 0\n"
            "jump 7 equal b 0\n"
            "jump 6 always 0 0\n"
            "set r 10\n"
            "set tail 99\n"
        )
        py = decompile(mlog)
        ast.parse(py)
        self.assertNotIn("UNSTRUCTURED REGION", py)
        self.assertIn("end()", py)
        compile_py(py, validate=True)


class TestD13DecompilerRegressionStructure(unittest.TestCase):
    """D1.3: Control-flow structure and roundtrip coverage across optimizer modes."""

    def test_range_expressions_nested_loops_break_continue_roundtrip(self):
        src = (
            "from mlog import stop\n"
            "n = 3\n"
            "total = 0\n"
            "for i in range(1, n + 2):\n"
            "    for j in range(i + 1, 0, -1):\n"
            "        if j == 2:\n"
            "            continue\n"
            "        if i + j > 5:\n"
            "            break\n"
            "        total += j\n"
            "stop()\n"
        )
        for opt in (False, True):
            with self.subTest(optimize=opt):
                mlog = compile_py(src, optimize=opt).mlog
                py = decompile(mlog)
                _assert_all_reads_assigned(self, py)
                self.assertNotIn("UNSTRUCTURED REGION", py)
                compile_py(py, validate=True)

    def test_unstructured_node_preserved_when_forward_jump_crosses_loop_scope(self):
        # Forward conditional jump inside a loop targeting after-loop non-exit instruction
        mlog = (
            "set i 0\n"
            "jump 6 greaterThanEq i 3\n"
            "jump 7 equal i 1\n"
            "op add i i 1\n"
            "jump 1 always 0 0\n"
            "set x 10\n"
            "set y 20\n"
        )
        py = decompile(mlog)
        ast.parse(py)
        self.assertIn("# [UNSTRUCTURED REGION]", py)
        compile_py(py, validate=True)


if __name__ == "__main__":
    unittest.main()
