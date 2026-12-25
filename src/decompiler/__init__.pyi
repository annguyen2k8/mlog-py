from typing import Literal, Union, overload

from .cfg import (
    BasicBlock as BasicBlock,
    CFGBuilder as CFGBuilder,
    CFGEdge as CFGEdge,
    ControlFlowGraph as ControlFlowGraph,
    EdgeType as EdgeType,
    build_cfg as build_cfg,
)
from .dataflow import (
    DataflowTransformer as DataflowTransformer,
    condition_to_expr as condition_to_expr,
    is_compiler_temporary as is_compiler_temporary,
    substitute_variable as substitute_variable,
)
from .dsl_symbols import (
    collect_used_dsl_symbols as collect_used_dsl_symbols,
    extract_dsl_symbols_from_ast as extract_dsl_symbols_from_ast,
    format_import_header as format_import_header,
    get_required_dsl_imports as get_required_dsl_imports,
)
from .errors import (
    CFGError as CFGError,
    DecompileError as DecompileError,
    MlogParseError as MlogParseError,
)
from .expression import (
    BinaryExpr as BinaryExpr,
    CallExpr as CallExpr,
    ConstantExpr as ConstantExpr,
    Expr as Expr,
    FormattedStringExpr as FormattedStringExpr,
    UnaryExpr as UnaryExpr,
    UnknownExpr as UnknownExpr,
    VariableExpr as VariableExpr,
    parse_operand_to_expr as parse_operand_to_expr,
)
from .function_analyzer import (
    CallSiteInfo as CallSiteInfo,
    FunctionAnalyzer as FunctionAnalyzer,
    FunctionCandidate as FunctionCandidate,
)
from .function_ir import (
    CallNode as CallNode,
    FunctionDef as FunctionDef,
    FunctionProgram as FunctionProgram,
    Parameter as Parameter,
    ReturnNode as ReturnNode,
    ReturnValue as ReturnValue,
)
from .instruction import (
    JumpType as JumpType,
    MlogInstruction as MlogInstruction,
)
from .parser import (
    MlogParser as MlogParser,
    parse_mlog as parse_mlog,
)
from .semantics import (
    ArgumentSemanticRole as ArgumentSemanticRole,
    collect_program_defined_variables as collect_program_defined_variables,
    format_semantic_argument as format_semantic_argument,
    get_argument_semantic_role as get_argument_semantic_role,
    get_instruction_dest_vars as get_instruction_dest_vars,
    get_instruction_read_vars as get_instruction_read_vars,
)
from .sourcemap import (
    MlogSourceLocation as MlogSourceLocation,
    SourceMap as SourceMap,
    SourceMapEmitter as SourceMapEmitter,
    SourceMapping as SourceMapping,
    format_mlog_address_comment as format_mlog_address_comment,
)
from .structured_ir import (
    AssignNode as AssignNode,
    BreakNode as BreakNode,
    ContinueNode as ContinueNode,
    ExprStmtNode as ExprStmtNode,
    IfNode as IfNode,
    InstructionNode as InstructionNode,
    PassNode as PassNode,
    StructuredNode as StructuredNode,
    StructuredProgram as StructuredProgram,
    UnstructuredNode as UnstructuredNode,
    WhileNode as WhileNode,
    condition_to_python as condition_to_python,
    instruction_to_python as instruction_to_python,
)
from .structurer import (
    CFGStructurer as CFGStructurer,
    LoopInfo as LoopInfo,
    decompile_to_structured as decompile_to_structured,
    recover_expressions as recover_expressions,
    structure_cfg as structure_cfg,
)

def decompile_program(mlog_text: str, filename: str = "<stdin>") -> FunctionProgram: ...

@overload
def decompile(
    mlog_text: str,
    filename: str = "<stdin>",
    *,
    debug: bool = False,
    return_source_map: Literal[False] = False,
    content_aware: bool = False,
) -> str: ...
@overload
def decompile(
    mlog_text: str,
    filename: str = "<stdin>",
    *,
    debug: bool = False,
    return_source_map: Literal[True],
    content_aware: bool = False,
) -> tuple[str, SourceMap]: ...
@overload
def decompile(
    mlog_text: str,
    filename: str = "<stdin>",
    *,
    debug: bool = False,
    return_source_map: bool = False,
    content_aware: bool = False,
) -> Union[str, tuple[str, SourceMap]]: ...

def decompile_with_source_map(
    mlog_text: str,
    filename: str = "<stdin>",
    *,
    debug: bool = False,
    content_aware: bool = False,
) -> tuple[str, SourceMap]: ...

# Mirrors mlog/decompiler/__init__.py phase/section export order.
__all__ = [  # noqa: RUF022
    "BasicBlock",
    "CFGBuilder",
    "CFGEdge",
    "CFGError",
    "ControlFlowGraph",
    "DecompileError",
    "EdgeType",
    "JumpType",
    "MlogInstruction",
    "MlogParseError",
    "MlogParser",
    "build_cfg",
    "parse_mlog",
    "BreakNode",
    "CFGStructurer",
    "ContinueNode",
    "IfNode",
    "InstructionNode",
    "LoopInfo",
    "PassNode",
    "StructuredNode",
    "StructuredProgram",
    "UnstructuredNode",
    "WhileNode",
    "condition_to_python",
    "decompile_to_structured",
    "instruction_to_python",
    "structure_cfg",
    "AssignNode",
    "BinaryExpr",
    "CallExpr",
    "ConstantExpr",
    "DataflowTransformer",
    "Expr",
    "ExprStmtNode",
    "FormattedStringExpr",
    "UnaryExpr",
    "UnknownExpr",
    "VariableExpr",
    "condition_to_expr",
    "decompile",
    "is_compiler_temporary",
    "parse_operand_to_expr",
    "recover_expressions",
    "substitute_variable",
    "CallNode",
    "CallSiteInfo",
    "FunctionAnalyzer",
    "FunctionCandidate",
    "FunctionDef",
    "FunctionProgram",
    "Parameter",
    "ReturnNode",
    "ReturnValue",
    "decompile_program",
    "MlogSourceLocation",
    "SourceMap",
    "SourceMapEmitter",
    "SourceMapping",
    "decompile_with_source_map",
    "format_mlog_address_comment",
    "ArgumentSemanticRole",
    "collect_program_defined_variables",
    "format_semantic_argument",
    "get_argument_semantic_role",
    "get_instruction_dest_vars",
    "get_instruction_read_vars",
    "collect_used_dsl_symbols",
    "extract_dsl_symbols_from_ast",
    "format_import_header",
    "get_required_dsl_imports",
]
