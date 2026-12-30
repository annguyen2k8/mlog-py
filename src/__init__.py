"""Backward-compatibility shim package.

Deprecated: Import directly from `mlog` package instead of `src`.
All attributes and submodules are forwarded to `mlog`.
"""

import importlib
import sys

import mlog

# Re-export submodules
_SUBMODULES = (
    "_compiler_arrays",
    "_compiler_constfold",
    "_compiler_intrinsics",
    "_compiler_namespaces",
    "_content_dataflow_expr",
    "_content_dataflow_interproc",
    "_content_dataflow_lattice",
    "_content_dataflow_mlog",
    "_content_dataflow_project",
    "_content_dataflow_walker",
    "allocator",
    "arrays",
    "beta",
    "checker",
    "clipboard",
    "comments",
    "compiler",
    "constants",
    "content",
    "content_analyzer",
    "content_cache",
    "content_dataflow",
    "content_explain",
    "content_validator",
    "decompiler",
    "emitter",
    "errors",
    "extract_content",
    "extract_registry",
    "ir",
    "metadata",
    "mindustry_discovery",
    "mindustry_validator",
    "mlog_registry",
    "mlog_registry_data",
    "optimizer",
    "parser",
    "runner",
    "schematic",
    "validator",
)

for _mod in _SUBMODULES:
    try:
        _loaded = importlib.import_module(f"mlog.{_mod}")
        sys.modules[f"src.{_mod}"] = _loaded
        globals()[_mod] = _loaded
    except ImportError:
        pass

# Also forward all decompiler submodules so exception classes and types match identity
_DECOMP_SUBMODULES = (
    "_structurer_analysis",
    "_structurer_regions",
    "cfg",
    "content_resolver",
    "dataflow",
    "dsl_symbols",
    "errors",
    "expression",
    "function_analyzer",
    "function_ir",
    "instruction",
    "naming",
    "parser",
    "semantics",
    "sourcemap",
    "structured_ir",
    "structurer",
)

for _sub in _DECOMP_SUBMODULES:
    try:
        _loaded = importlib.import_module(f"mlog.decompiler.{_sub}")
        sys.modules[f"src.decompiler.{_sub}"] = _loaded
    except ImportError:
        pass

sys.modules["src.mlog"] = mlog

__version__ = mlog.__version__

