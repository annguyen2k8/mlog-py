"""Function and Procedure Recovery Engine for Mindustry Logic (mlog).

Performs whole-program CFG analysis to discover function boundaries, calling conventions,
call sites, return paths, parameters, and return values without guessing.
Guarantees semantic correctness and strict Zero Guessing.
"""

import ast
from dataclasses import dataclass, field

from .cfg import ControlFlowGraph, build_region_cfg
from .dataflow import DataflowTransformer
from .expression import (
    BinaryExpr,
    CallExpr,
    ConstantExpr,
    IfExpExpr,
    UnaryExpr,
    VariableExpr,
)
from .function_ir import CallNode, FunctionDef, FunctionProgram, Parameter, ReturnNode
from .instruction import MlogInstruction
from .semantics import (
    collect_program_defined_variables,
    get_instruction_dest_vars,
    get_instruction_read_vars as sem_get_instruction_read_vars,
    is_python_keyword,
)
from .structured_ir import (
    AssignNode,
    IfNode,
    StructuredNode,
    UnstructuredNode,
    WhileNode,
)
from .structurer import CFGStructurer


def _has_unstructured_jumps(nodes: list[StructuredNode]) -> bool:
    """Return True if any UnstructuredNode in *nodes* contains a jump instruction."""
    for n in nodes:
        if isinstance(n, UnstructuredNode):
            if any(instr.is_jump for instr in n.instructions):
                return True
        elif isinstance(n, IfNode):
            if _has_unstructured_jumps(n.then_body) or _has_unstructured_jumps(n.else_body):
                return True
        elif isinstance(n, WhileNode) and _has_unstructured_jumps(n.body):
            return True
    return False


def _extract_ast_called_names(source: str) -> set[str]:
    """Return root callable names invoked in Python snippet *source*."""
    called: set[str] = set()
    try:
        tree = ast.parse(source)
    except SyntaxError:
        # Parse individual lines so a single unparseable unstructured snippet
        # cannot suppress callable-shadowing detection in surrounding lines.
        for raw_line in source.splitlines():
            stripped = raw_line.strip()
            if not stripped or stripped.startswith("#"):
                continue
            try:
                line_tree = ast.parse(stripped)
            except SyntaxError:
                continue
            for node in ast.walk(line_tree):
                if isinstance(node, ast.Call):
                    cur: ast.AST = node.func
                    while isinstance(cur, ast.Attribute):
                        cur = cur.value
                    if isinstance(cur, ast.Name):
                        called.add(cur.id)
        return called

    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            cur = node.func
            while isinstance(cur, ast.Attribute):
                cur = cur.value
            if isinstance(cur, ast.Name):
                called.add(cur.id)
    return called


def _collect_called_names_from_nodes(
    nodes: list[StructuredNode],
    *,
    include_user_calls: bool = True,
) -> set[str]:
    """Return root callable names invoked inside *nodes*.

    When *include_user_calls* is False, recovered user function names in
    ``CallNode.func_name`` are excluded while callables inside ``CallNode.args``
    (e.g. ``raw("@unit")``) and all other nodes are still collected.
    """
    called: set[str] = set()
    for node in nodes:
        if isinstance(node, IfNode):
            called.update(_extract_ast_called_names(node.condition_text))
            called.update(
                _collect_called_names_from_nodes(
                    node.then_body, include_user_calls=include_user_calls
                )
            )
            called.update(
                _collect_called_names_from_nodes(
                    node.else_body, include_user_calls=include_user_calls
                )
            )
        elif isinstance(node, WhileNode):
            called.update(_extract_ast_called_names(node.condition_text))
            called.update(
                _collect_called_names_from_nodes(
                    node.body, include_user_calls=include_user_calls
                )
            )
        elif isinstance(node, CallNode):
            if include_user_calls:
                called.add(node.func_name)
            for arg in node.args:
                arg_src = arg.to_python() if hasattr(arg, "to_python") else str(arg)
                called.update(_extract_ast_called_names(arg_src))
        elif isinstance(node, ReturnNode):
            if node.value is not None:
                val_src = (
                    node.value.to_python()
                    if hasattr(node.value, "to_python")
                    else str(node.value)
                )
                called.update(_extract_ast_called_names(val_src))
        else:
            called.update(_extract_ast_called_names(node.to_python(0)))
    return called


def _is_numeric_suffix_variant(candidate: str, prefix: str) -> bool:
    """Return True if *candidate* equals ``f"{prefix}_{digits}"`` (ASCII decimal digits)."""
    if not candidate.startswith(prefix) or len(candidate) <= len(prefix) + 1:
        return False
    if candidate[len(prefix)] != "_":
        return False
    suffix = candidate[len(prefix) + 1 :]
    return suffix.isascii() and suffix.isdigit()


def _has_ret_label_collision(name: str, other_names: set[str]) -> bool:
    """Return True if *name* can collide with a compiler return-site label of *other_names*.

    ``Compiler`` names each function's link register ``__ret_<fn>`` and each call-site
    return label ``__ret_<fn>_<digits>`` (via ``new_label(f"ret_{fn}")``). Keeping
    recovered function names disjoint from ``<other>_<digits>`` prevents label/register
    collisions during recompilation.
    """
    for other in other_names:
        if _is_numeric_suffix_variant(name, other) or _is_numeric_suffix_variant(other, name):
            return True
    return False


def _collect_called_names(fn_def: FunctionDef) -> set[str]:
    """Return root callable names invoked inside ``fn_def`` (e.g. ``raw``, ``sensor``)."""
    return _collect_called_names_from_nodes(fn_def.body, include_user_calls=True)


@dataclass
class CallSiteInfo:
    """Metadata describing a verified function call site."""
    call_jump_address: int
    target_entry_address: int
    return_site_address: int
    return_var: str | None = None
    retval_var: str | None = None
    target_var: str | None = None
    parameter_set_addresses: list[int] = field(default_factory=list)
    arg_values: dict[str, str] = field(default_factory=dict)


@dataclass
class FunctionCandidate:
    """Metadata describing a recovered function candidate."""
    name: str
    entry_address: int
    end_address: int
    return_var: str | None = None
    retval_var: str | None = None
    return_addresses: list[int] = field(default_factory=list)
    call_sites: list[CallSiteInfo] = field(default_factory=list)
    parameters: list[str] = field(default_factory=list)
    body_instructions: list[MlogInstruction] = field(default_factory=list)
    has_return_value: bool = False
    convention: str = "counter"  # "counter", "direct", "terminal"


def is_special_register(var: str) -> bool:
    """Return True if var is a Mindustry special register or literal."""
    from .semantics import is_numeric_literal

    if var.startswith("@"):
        return True
    if var in ("true", "false", "null"):
        return True
    if var.startswith("__ret"):
        return True
    return is_numeric_literal(var)


def get_instruction_read_vars(
    instr: MlogInstruction,
    defined_variables: set[str] | None = None,
) -> list[str]:
    """Get all variable names read by an instruction."""
    return sem_get_instruction_read_vars(instr, defined_variables)


def get_instruction_dest_var(instr: MlogInstruction) -> str | None:
    """Get the destination variable written by an instruction, if any."""
    dests = get_instruction_dest_vars(instr)
    return dests[0] if dests else None


class FunctionAnalyzer:
    """Whole-program CFG analysis to discover and reconstruct functions."""

    def __init__(self, cfg: ControlFlowGraph):
        self.cfg = cfg
        self.instructions = cfg.instructions
        self.instr_by_addr: dict[int, MlogInstruction] = {i.address: i for i in cfg.instructions}
        self.n_instructions = len(cfg.instructions)
        self.defined_variables = collect_program_defined_variables(cfg.instructions)

    def analyze(self) -> FunctionProgram:
        """Execute full Phase 4 function discovery and program reconstruction."""
        if not self.instructions:
            return FunctionProgram(functions=[], global_statements=[])

        # Step 1: Detect main entry preamble jump (e.g. instruction 0: jump main always 0 0)
        main_entry_jump_addr: int | None = None
        global_start_addr = 0

        first_instr = self.instructions[0]
        if (
            first_instr.is_jump
            and first_instr.jump_type is not None
            and first_instr.jump_type.name == "UNCONDITIONAL"
            and first_instr.jump_target is not None
            and first_instr.jump_target > 1
        ):
            main_entry_jump_addr = 0
            global_start_addr = first_instr.jump_target

        # Step 2: Find all function candidates via calling convention handshakes
        candidates = self._discover_function_candidates(main_entry_jump_addr, global_start_addr)
        self.candidates = candidates

        if not candidates:
            # No functions proven: fallback to standard Phase 2-3 structured program
            structurer = CFGStructurer(self.cfg)
            structured = structurer.structure(recover_expressions=True)
            return FunctionProgram(
                functions=[],
                global_statements=structured.body,
                is_fully_structured=structured.is_fully_structured,
                unstructured_reasons=structured.unstructured_reasons,
                instruction_by_address=self.instr_by_addr,
            )

        # Step 3 & 4: Decompile and structure function bodies + global code.
        # 1. If a recovered parameter shadows a callable invoked inside the function
        #    body (e.g. a parameter named ``raw`` shadowing ``raw("@unit")``), keep
        #    that variable unpromoted as a global register so the exact MLog register
        #    semantics and recompilability are preserved without guessing.
        # 2. If a recovered function name (e.g. ``raw`` from ``__ret_raw``) shadows
        #    any non-user callable invoked in any function body or global code (or
        #    duplicates another recovered function name), fall back to a collision-free
        #    ``func_<entry_addr>`` name and re-reconstruct call sites.
        excluded_params: dict[int, set[str]] = {c.entry_address: set() for c in candidates}
        self._last_fn_intrinsic_calls: dict[int, set[str]] = {}
        self._last_fn_all_calls: dict[int, set[str]] = {}
        max_name_rounds = len(candidates) + 1
        recovered_functions: list[FunctionDef] = []
        fn_address_ranges: list[tuple[int, int]] = []
        global_statements: list[StructuredNode] = []
        is_fully_structured = True
        unstructured_reasons: list[str] = []

        for _ in range(max_name_rounds):
            max_param_rounds = max((len(c.parameters) for c in candidates), default=0) + 1
            for _ in range(max_param_rounds):
                recovered_functions = []
                fn_address_ranges = []
                is_fully_structured = True
                unstructured_reasons = []
                changed = False

                for cand in candidates:
                    fn_def, fn_structured, fn_reasons = self._reconstruct_function(cand)
                    if cand.parameters:
                        called = self._last_fn_all_calls.get(
                            cand.entry_address, _collect_called_names(fn_def)
                        )
                        shadowed = {p for p in cand.parameters if p in called}
                        if shadowed:
                            excluded_params[cand.entry_address].update(shadowed)
                            self._analyze_candidate_parameters_and_returns(
                                cand,
                                self._global_reads | excluded_params[cand.entry_address],
                            )
                            changed = True
                    recovered_functions.append(fn_def)
                    fn_address_ranges.append((cand.entry_address, cand.end_address))
                    if not fn_structured:
                        is_fully_structured = False
                        unstructured_reasons.extend(fn_reasons)

                if not changed:
                    break

            # Step 4: Reconstruct global statements, replacing call sites with CallNodes
            global_statements, global_structured, global_reasons = self._reconstruct_global_code(
                candidates,
                main_entry_jump_addr,
                global_start_addr,
                fn_address_ranges,
            )
            if not global_structured:
                is_fully_structured = False
                unstructured_reasons.extend(global_reasons)

            # Check whether any recovered function name shadows an intrinsic/builtin
            # callable invoked anywhere in the module (or duplicates another function).
            module_intrinsic_calls = _collect_called_names_from_nodes(
                global_statements, include_user_calls=False
            )
            for cand in candidates:
                module_intrinsic_calls.update(
                    self._last_fn_intrinsic_calls.get(cand.entry_address, set())
                )

            renamed = False
            taken_names: set[str] = set()
            all_cand_names = {c.name for c in candidates}
            for cand in candidates:
                other_names = taken_names | (all_cand_names - {cand.name})
                if (
                    cand.name in module_intrinsic_calls
                    or cand.name in taken_names
                    or _has_ret_label_collision(cand.name, taken_names)
                ):
                    reserved = module_intrinsic_calls | taken_names | all_cand_names
                    base = f"func_{cand.entry_address}"
                    new_name = base
                    suffix = 1
                    while (
                        new_name in reserved
                        or is_python_keyword(new_name)
                        or _has_ret_label_collision(new_name, other_names)
                    ):
                        new_name = f"{base}_alt{suffix}"
                        suffix += 1
                    cand.name = new_name
                    all_cand_names.add(new_name)
                    renamed = True
                taken_names.add(cand.name)

            if not renamed:
                break

        # Preserve raw jump address validity across function boundaries:
        # 1. If instructions in [1, global_start_addr) exist outside all detected
        #    function ranges, global jumps targeting them would lose their target.
        # 2. If global_statements contain raw jumps in UnstructuredNodes, function
        #    definitions before them shift global addresses.
        # 3. If a function after entry 1 contains raw jumps in UnstructuredNodes,
        #    preceding functions can shift its start address.
        covered_fn_addrs = {
            addr
            for fs, fe in fn_address_ranges
            for addr in range(fs, fe + 1)
        }
        has_preamble_gap = (
            main_entry_jump_addr == 0
            and global_start_addr > 1
            and any(a not in covered_fn_addrs for a in range(1, global_start_addr))
        )
        has_global_unstr_jumps = _has_unstructured_jumps(global_statements)
        has_shifted_fn_unstr_jumps = any(
            _has_unstructured_jumps(fn.body)
            and (fn.entry_address > 1 or len(recovered_functions) > 1)
            for fn in recovered_functions
        )
        if has_preamble_gap or has_global_unstr_jumps or has_shifted_fn_unstr_jumps:
            structurer = CFGStructurer(self.cfg)
            structured = structurer.structure(recover_expressions=True)
            return FunctionProgram(
                functions=[],
                global_statements=structured.body,
                is_fully_structured=structured.is_fully_structured,
                unstructured_reasons=structured.unstructured_reasons,
                instruction_by_address=self.instr_by_addr,
            )

        return FunctionProgram(
            functions=recovered_functions,
            global_statements=global_statements,
            is_fully_structured=is_fully_structured,
            unstructured_reasons=unstructured_reasons,
            instruction_by_address=self.instr_by_addr,
        )

    def _discover_function_candidates(
        self,
        preamble_jump_addr: int | None,
        global_start_addr: int,
    ) -> list[FunctionCandidate]:
        """Discover function candidates by matching call sites and return handshakes."""
        candidates: list[FunctionCandidate] = []
        discovered_entries: set[int] = set()

        # -------------------------------------------------------------------
        # Convention 1: Link Register Return (set @counter <ret_var>)
        # -------------------------------------------------------------------
        counter_returns: list[tuple[int, str]] = []  # (address, ret_var)
        for instr in self.instructions:
            if instr.opcode == "set" and len(instr.args) >= 2 and instr.args[0] == "@counter":
                ret_v = instr.args[1]
                if ret_v.isidentifier() and not ret_v.startswith("@"):
                    counter_returns.append((instr.address, ret_v))

        for ret_addr, ret_var in counter_returns:
            for instr in self.instructions:
                if (
                    instr.opcode == "set"
                    and len(instr.args) >= 2
                    and instr.args[0] == ret_var
                ):
                    set_ret_addr = instr.address
                    target_ret_site_str = instr.args[1]

                    try:
                        expected_ret_site = int(target_ret_site_str)
                    except ValueError:
                        continue

                    call_jump_instr: MlogInstruction | None = None
                    for offset in (1, 2, 3):
                        candidate_addr = set_ret_addr + offset
                        if candidate_addr in self.instr_by_addr:
                            ci = self.instr_by_addr[candidate_addr]
                            if (
                                ci.is_jump
                                and ci.jump_type is not None
                                and ci.jump_type.name == "UNCONDITIONAL"
                            ):
                                call_jump_instr = ci
                                break

                    if call_jump_instr is None:
                        continue

                    actual_ret_site = call_jump_instr.address + 1
                    if expected_ret_site != actual_ret_site:
                        continue

                    fn_entry = call_jump_instr.jump_target
                    if fn_entry is None:
                        continue

                    cand = next((c for c in candidates if c.entry_address == fn_entry), None)
                    if cand is None:
                        fn_name = self._derive_function_name(fn_entry, ret_var)
                        cand = FunctionCandidate(
                            name=fn_name,
                            entry_address=fn_entry,
                            end_address=ret_addr,
                            return_var=ret_var,
                            convention="counter",
                        )
                        candidates.append(cand)
                        discovered_entries.add(fn_entry)

                    if ret_addr not in cand.return_addresses:
                        cand.return_addresses.append(ret_addr)
                    cand.end_address = max(cand.end_address, ret_addr)

                    call_site = CallSiteInfo(
                        call_jump_address=call_jump_instr.address,
                        target_entry_address=fn_entry,
                        return_site_address=actual_ret_site,
                        return_var=ret_var,
                    )
                    cand.call_sites.append(call_site)

        # -------------------------------------------------------------------
        # Convention 2: Direct Return Jump
        # -------------------------------------------------------------------
        if preamble_jump_addr == 0 and global_start_addr > 1:
            for instr in self.instructions:
                if (
                    instr.address >= global_start_addr
                    and instr.is_jump
                    and instr.jump_type is not None
                    and instr.jump_type.name == "UNCONDITIONAL"
                    and instr.jump_target is not None
                    and 1 <= instr.jump_target < global_start_addr
                ):
                    call_addr = instr.address
                    fn_entry = instr.jump_target
                    ret_site = call_addr + 1

                    if fn_entry in discovered_entries:
                        continue

                    matching_ret_jump: int | None = None
                    for a in range(fn_entry, global_start_addr):
                        if a not in self.instr_by_addr:
                            break
                        callee_i = self.instr_by_addr[a]
                        if (
                            callee_i.is_jump
                            and callee_i.jump_type is not None
                            and callee_i.jump_type.name == "UNCONDITIONAL"
                            and callee_i.jump_target == ret_site
                        ):
                            matching_ret_jump = a
                            break

                    if matching_ret_jump is not None:
                        fn_name = f"func_{fn_entry}"
                        cand = FunctionCandidate(
                            name=fn_name,
                            entry_address=fn_entry,
                            end_address=matching_ret_jump,
                            return_addresses=[matching_ret_jump],
                            convention="direct",
                        )
                        cand.call_sites.append(
                            CallSiteInfo(
                                call_jump_address=call_addr,
                                target_entry_address=fn_entry,
                                return_site_address=ret_site,
                            )
                        )
                        candidates.append(cand)
                        discovered_entries.add(fn_entry)

        # Post-process candidates: expand end_address to include duplicate fallback returns
        for cand in candidates:
            while cand.end_address + 1 < self.n_instructions:
                next_i = self.instr_by_addr[cand.end_address + 1]
                if (
                    cand.return_var is not None
                    and next_i.opcode == "set"
                    and len(next_i.args) >= 2
                    and next_i.args[0] == "@counter"
                    and next_i.args[1] == cand.return_var
                ):
                    cand.end_address += 1
                else:
                    break

            cand.body_instructions = [
                self.instr_by_addr[a]
                for a in range(cand.entry_address, cand.end_address + 1)
                if a in self.instr_by_addr
            ]

        # Collect global variable reads (outside all function definitions)
        global_reads: set[str] = set()
        for addr, instr in self.instr_by_addr.items():
            if not any(cand.entry_address <= addr <= cand.end_address for cand in candidates):
                for rv in get_instruction_read_vars(instr, self.defined_variables):
                    if not is_special_register(rv) and not rv.startswith("__retval"):
                        global_reads.add(rv)

        self._global_reads = global_reads
        for cand in candidates:
            self._analyze_candidate_parameters_and_returns(cand, global_reads)

        candidates.sort(key=lambda c: c.entry_address)
        return candidates

    def _derive_function_name(self, entry_addr: int, ret_var: str) -> str:
        """Derive a friendly, deterministic function name from ret_var or address."""
        if ret_var.startswith("__ret_"):
            base = ret_var[6:]
            if base.isidentifier() and not is_python_keyword(base):
                return base
        return f"func_{entry_addr}"

    def _analyze_candidate_parameters_and_returns(
        self, cand: FunctionCandidate, global_reads: set[str]
    ):
        """Extract parameter names, argument values at call sites, and return values."""
        defined_in_fn: set[str] = set()
        used_before_def: list[str] = []

        for instr in cand.body_instructions:
            read_vars = get_instruction_read_vars(instr, self.defined_variables)
            for v in read_vars:
                if (
                    v not in defined_in_fn
                    and v not in used_before_def
                    and not is_special_register(v)
                    and v != cand.return_var
                ):
                    used_before_def.append(v)

            dest = get_instruction_dest_var(instr)
            if dest:
                defined_in_fn.add(dest)

        # Variables that are read in global code (or excluded to avoid callable
        # shadowing) are global variables, not local parameters.
        potential_params = [v for v in used_before_def if v not in global_reads]
        all_call_set_vars: set[str] = set()

        for cs in cand.call_sites:
            addr = cs.call_jump_address - 1
            param_addrs: list[int] = []
            arg_map: dict[str, str] = {}
            unabsorbed_writes: set[str] = set()
            unabsorbed_reads: set[str] = set()

            while addr >= 0 and addr >= cs.call_jump_address - 10:
                if addr not in self.instr_by_addr:
                    break
                instr = self.instr_by_addr[addr]
                if instr.is_jump or instr.opcode in ("end", "stop"):
                    break
                if instr.opcode == "set" and len(instr.args) >= 2:
                    dest = instr.args[0]
                    val = instr.args[1]
                    if dest == cand.return_var:
                        param_addrs.append(addr)
                    elif (
                        dest in potential_params
                        and dest not in arg_map
                        and dest not in unabsorbed_writes
                        and dest not in unabsorbed_reads
                        and val not in unabsorbed_writes
                    ):
                        param_addrs.append(addr)
                        arg_map[dest] = val
                        all_call_set_vars.add(dest)
                    else:
                        unabsorbed_writes.add(dest)
                        unabsorbed_reads.update(
                            get_instruction_read_vars(instr, self.defined_variables)
                        )
                else:
                    unabsorbed_writes.update(get_instruction_dest_vars(instr))
                    unabsorbed_reads.update(
                        get_instruction_read_vars(instr, self.defined_variables)
                    )
                addr -= 1

            cs.parameter_set_addresses = sorted(param_addrs)
            cs.arg_values = arg_map

            ret_site = cs.return_site_address
            if ret_site in self.instr_by_addr:
                ret_instr = self.instr_by_addr[ret_site]
                if ret_instr.opcode == "set" and len(ret_instr.args) >= 2:
                    src_v = ret_instr.args[1]
                    if src_v.startswith("__retval") or (cand.retval_var and src_v == cand.retval_var):
                        cs.target_var = ret_instr.args[0]
                        cs.retval_var = src_v
                        cand.retval_var = src_v

        cand.parameters = [v for v in potential_params if v in all_call_set_vars]

        orig_base = (
            cand.return_var[6:]
            if cand.return_var and cand.return_var.startswith("__ret_")
            else cand.name
        )
        for ret_addr in cand.return_addresses:
            prev_addr = ret_addr - 1
            if prev_addr in self.instr_by_addr:
                pi = self.instr_by_addr[prev_addr]
                dest = get_instruction_dest_var(pi)
                if dest and dest.startswith("__retval"):
                    if cand.retval_var is None or dest in (
                        f"__retval_{cand.name}",
                        f"__retval_{orig_base}",
                    ):
                        cand.retval_var = dest
                    cand.has_return_value = True

    @staticmethod
    def _fold_retval_returns(
        nodes: list[StructuredNode],
        retval_var: str | None,
    ) -> list[StructuredNode]:
        """Fold adjacent ``__retval_fn = expr; return`` into ``return expr`` safely."""
        for node in nodes:
            if isinstance(node, IfNode):
                node.then_body = FunctionAnalyzer._fold_retval_returns(node.then_body, retval_var)
                node.else_body = FunctionAnalyzer._fold_retval_returns(node.else_body, retval_var)
            elif isinstance(node, WhileNode):
                node.body = FunctionAnalyzer._fold_retval_returns(node.body, retval_var)

        if not retval_var:
            return nodes

        folded: list[StructuredNode] = []
        i = 0
        n = len(nodes)
        while i < n:
            curr = nodes[i]
            next_node = nodes[i + 1] if i + 1 < n else None
            if isinstance(next_node, ReturnNode) and next_node.value is None:
                ret_node = next_node
                if (
                    isinstance(curr, AssignNode)
                    and curr.target == retval_var
                    and isinstance(
                        curr.value,
                        (ConstantExpr, VariableExpr, UnaryExpr, BinaryExpr, CallExpr, IfExpExpr),
                    )
                ):
                    folded.append(
                        ReturnNode(
                            value=curr.value,
                            source_addresses=sorted(
                                set(curr.source_addresses) | set(ret_node.source_addresses)
                            ),
                        )
                    )
                    i += 2
                    continue
                if isinstance(curr, CallNode) and curr.target == retval_var:
                    folded.append(
                        ReturnNode(
                            value=CallExpr(func=curr.func_name, args=list(curr.args)),
                            source_addresses=sorted(
                                set(curr.source_addresses) | set(ret_node.source_addresses)
                            ),
                        )
                    )
                    i += 2
                    continue
            folded.append(curr)
            i += 1
        return folded

    def _reconstruct_function(self, cand: FunctionCandidate) -> tuple[FunctionDef, bool, list[str]]:
        """Structure a candidate's body instructions into a FunctionDef using CFGStructurer."""
        call_map: dict[int, tuple[FunctionCandidate, CallSiteInfo]] = {}
        absorbed_addresses: set[int] = set()

        for target_cand in getattr(self, "candidates", [cand]):
            for cs in target_cand.call_sites:
                if cand.entry_address <= cs.call_jump_address <= cand.end_address:
                    call_map[cs.call_jump_address] = (target_cand, cs)
                    absorbed_addresses.update(cs.parameter_set_addresses)
                    if cs.target_var is not None:
                        absorbed_addresses.add(cs.return_site_address)

        return_addresses: set[int] = set(cand.return_addresses)
        for addr in range(cand.entry_address, cand.end_address + 1):
            instr = self.instr_by_addr.get(addr)
            if (
                instr is not None
                and instr.opcode == "set"
                and len(instr.args) >= 2
                and instr.args[0] == "@counter"
            ):
                return_addresses.add(addr)

        fn_cfg = build_region_cfg(
            self.instructions,
            entry_address=cand.entry_address,
            stop_address=cand.end_address + 1,
            call_jump_addresses=call_map.keys(),
            terminal_addresses=return_addresses,
        )
        structurer = CFGStructurer(
            fn_cfg,
            entry_address=cand.entry_address,
            stop_address=cand.end_address + 1,
            call_map=call_map,
            absorbed_addresses=absorbed_addresses,
            return_addresses=return_addresses,
            retval_var=cand.retval_var,
            is_function_body=True,
        )
        structured = structurer.structure(recover_expressions=False)
        raw_nodes = structured.body

        if structured.is_fully_structured:
            pre_fold = DataflowTransformer().transform_scope(raw_nodes)
            intrinsic_calls = _collect_called_names_from_nodes(
                pre_fold, include_user_calls=False
            )
            all_calls = _collect_called_names_from_nodes(
                pre_fold, include_user_calls=True
            )
            optimized = self._fold_retval_returns(pre_fold, cand.retval_var)
        else:
            intrinsic_calls = _collect_called_names_from_nodes(
                raw_nodes, include_user_calls=False
            )
            all_calls = _collect_called_names_from_nodes(
                raw_nodes, include_user_calls=True
            )
            optimized = raw_nodes

        if hasattr(self, "_last_fn_intrinsic_calls"):
            self._last_fn_intrinsic_calls[cand.entry_address] = intrinsic_calls
        if hasattr(self, "_last_fn_all_calls"):
            self._last_fn_all_calls[cand.entry_address] = all_calls

        params: list[str | Parameter] = [Parameter(name=p) for p in cand.parameters]

        return (
            FunctionDef(
                name=cand.name,
                parameters=params,
                body=optimized,
                return_var=cand.return_var,
                retval_var=cand.retval_var,
                entry_address=cand.entry_address,
                source_addresses=list(range(cand.entry_address, cand.end_address + 1)),
            ),
            structured.is_fully_structured,
            structured.unstructured_reasons,
        )

    def _reconstruct_global_code(
        self,
        candidates: list[FunctionCandidate],
        preamble_jump_addr: int | None,
        global_start_addr: int,
        fn_ranges: list[tuple[int, int]],
    ) -> tuple[list[StructuredNode], bool, list[str]]:
        """Structure global instructions outside function bodies using CFGStructurer."""
        call_map: dict[int, tuple[FunctionCandidate, CallSiteInfo]] = {}
        absorbed_addresses: set[int] = set()

        def _in_fn(addr: int) -> bool:
            return any(f_start <= addr <= f_end for f_start, f_end in fn_ranges)

        for cand in candidates:
            for cs in cand.call_sites:
                if _in_fn(cs.call_jump_address):
                    continue
                call_map[cs.call_jump_address] = (cand, cs)
                absorbed_addresses.update(cs.parameter_set_addresses)
                if cs.target_var is not None:
                    absorbed_addresses.add(cs.return_site_address)

        struct_start = global_start_addr if (preamble_jump_addr is not None and preamble_jump_addr == 0) else 0

        global_cfg = build_region_cfg(
            self.instructions,
            entry_address=struct_start,
            stop_address=self.n_instructions,
            excluded_ranges=fn_ranges,
            call_jump_addresses=call_map.keys(),
        )
        structurer = CFGStructurer(
            global_cfg,
            entry_address=struct_start,
            stop_address=self.n_instructions,
            excluded_ranges=tuple(fn_ranges),
            call_map=call_map,
            absorbed_addresses=absorbed_addresses,
            is_function_body=False,
        )
        structured = structurer.structure(recover_expressions=False)
        raw_nodes = structured.body
        if structured.is_fully_structured:
            return (
                DataflowTransformer().transform_scope(raw_nodes),
                True,
                [],
            )
        return raw_nodes, False, structured.unstructured_reasons
