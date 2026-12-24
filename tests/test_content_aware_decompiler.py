"""Tests for optional content-aware decompiler support."""

import ast
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from mlog import compile_py, decompile, decompile_with_source_map
from mlog.decompiler.content_resolver import resolve_content_token_expr
from tests._mypy_helper import mypy_cmd


class TestContentAwareDecompiler(unittest.TestCase):
    """Verify optional content-aware decompilation, safety, roundtrips, and typing."""

    def test_all_supported_content_categories_and_paths(self) -> None:
        mlog_text = (
            "ubind @dagger\n"
            "sensor hp core1 @copper\n"
            "sensor liq tank1 @water\n"
            "sensor burn unit1 @status-burning\n"
            "setblock block @duo 10 20 @sharded 0\n"
            "ucontrol build 5 6 @conveyor 0 @silicon\n"
            "ulocate ore core true @copper ox oy found ob\n"
            "spawn @flare 1 2 90 @crux u 0\n"
            "status false @status-burning u 5\n"
            "weathersense raining @rain\n"
            "weatherset @rain 1\n"
            "fetch build b @sharded 0 @core-shard\n"
        )
        py_default = decompile(mlog_text)
        self.assertNotIn("content.", py_default)

        py_aware = decompile(mlog_text, content_aware=True)
        ast.parse(py_aware)
        self.assertIn("from mlog import", py_aware)
        self.assertIn("content", py_aware.splitlines()[0])
        self.assertIn("content.units.ground.dagger", py_aware)
        self.assertIn("content.items.copper", py_aware)
        self.assertIn("content.liquids.water", py_aware)
        self.assertIn("content.status_effects.burning", py_aware)
        self.assertIn("content.blocks.turret.duo", py_aware)
        self.assertIn("content.teams.sharded", py_aware)
        self.assertIn("content.blocks.distribution.conveyor", py_aware)
        self.assertIn("content.items.silicon", py_aware)
        self.assertIn("content.units.air.flare", py_aware)
        self.assertIn("content.teams.crux", py_aware)
        self.assertIn("content.weathers.rain", py_aware)
        self.assertIn("content.blocks.utility.core_shard" if "utility" in py_aware else "content.blocks.effect.core_shard", py_aware)

        # Recompiling content-aware Python must preserve exact mlog semantics
        recompiled = compile_py(py_aware).mlog
        self.assertEqual(recompiled.strip(), mlog_text.strip())

    def test_unknown_tokens_and_quoted_strings_are_preserved(self) -> None:
        mlog_text = (
            'sensor hp core1 @health\n'
            'sensor x @this @totalItems\n'
            'print "@copper"\n'
            'control config sorter1 "@copper" 0 0 0\n'
            'set y @unknown-mod-item\n'
        )
        py_aware = decompile(mlog_text, content_aware=True)
        ast.parse(py_aware)
        self.assertNotIn("content.", py_aware)
        self.assertNotIn("content", py_aware.splitlines()[0])
        self.assertIn('"@health"', py_aware)
        self.assertIn('"@this"', py_aware)
        self.assertIn('"@totalItems"', py_aware)
        self.assertIn('"@copper"', py_aware)
        self.assertIn('raw("@unknown-mod-item")', py_aware)
        self.assertEqual(compile_py(py_aware).mlog.strip(), mlog_text.strip())

    def test_mismatched_and_ambiguous_tokens_do_not_guess(self) -> None:
        # Mismatched category for ubind (@copper is an item, not a unit)
        mlog_mismatch = "ubind @copper\n"
        py_mismatch = decompile(mlog_mismatch, content_aware=True)
        self.assertNotIn("content.items.copper", py_mismatch)
        self.assertIn('"@copper"', py_mismatch)

        # Simulated ambiguous token (>1 ContentDef in index) returns None safely
        with patch(
            "mlog.decompiler.content_resolver._get_token_index",
            return_value={"@ambig": (object(), object())},
        ):
            self.assertIsNone(resolve_content_token_expr("@ambig"))

    def test_shadowed_content_variable_disables_content_import(self) -> None:
        mlog_text = (
            "set content 42\n"
            "sensor hp core1 @copper\n"
            "print content\n"
        )
        py_aware = decompile(mlog_text, content_aware=True)
        ast.parse(py_aware)
        self.assertNotIn("content.items.copper", py_aware)
        self.assertNotIn("from mlog import content", py_aware)
        self.assertEqual(compile_py(py_aware).mlog.strip(), mlog_text.strip())

    def test_source_map_and_debug_mode_compatibility(self) -> None:
        mlog_text = (
            "ubind @flare\n"
            "sensor c core1 @copper\n"
            "jump 4 lessThanEq c 100\n"
            "control config sorter1 @silicon 0 0 0\n"
            "end\n"
        )
        py_sm, sm = decompile_with_source_map(mlog_text, content_aware=True)
        py_dbg, sm_dbg = decompile(mlog_text, debug=True, return_source_map=True, content_aware=True)

        ast.parse(py_sm)
        ast.parse(py_dbg)
        self.assertIn("content.units.air.flare", py_sm)
        self.assertIn("content.items.copper", py_sm)
        self.assertIn("content.items.silicon", py_sm)
        self.assertGreater(len(sm.mappings), 0)
        self.assertGreater(len(sm_dbg.mappings), 0)
        self.assertIn("# mlog[0]", py_dbg)
        self.assertEqual(compile_py(py_sm).mlog.strip(), mlog_text.strip())

    def test_expression_and_fstring_content_aware_roundtrip(self) -> None:
        mlog_text = (
            "set target @copper\n"
            "sensor qty core1 @copper\n"
            "print \"Copper: \"\n"
            "print @copper\n"
            "print \"=\"\n"
            "print qty\n"
        )
        py_aware = decompile(mlog_text, content_aware=True)
        ast.parse(py_aware)
        self.assertIn("content.items.copper", py_aware)
        recompiled = compile_py(py_aware).mlog
        self.assertEqual(recompiled.strip(), mlog_text.strip())

    def test_mypy_and_pyright_content_aware_decompiler_api_and_output(self) -> None:
        repo_root = Path(__file__).resolve().parent.parent
        sample_mlog = "ubind @flare\nsensor c core1 @copper\ncontrol config sorter1 @silicon 0 0 0\n"
        decompiled_py = decompile(sample_mlog, content_aware=True)

        api_check = """
from mlog import decompile, decompile_with_source_map

py1: str = decompile("ubind @flare\\n", content_aware=True)
py2, sm2 = decompile("ubind @flare\\n", return_source_map=True, content_aware=True)
py3, sm3 = decompile_with_source_map("ubind @flare\\n", content_aware=True)
"""
        with tempfile.TemporaryDirectory() as tmpdir:
            api_file = Path(tmpdir) / "api_check.py"
            out_file = Path(tmpdir) / "decompiled_out.py"
            api_file.write_text(api_check, encoding="utf-8")
            out_file.write_text(decompiled_py, encoding="utf-8")

            for target in (api_file, out_file):
                mypy_res = subprocess.run(
                    [*mypy_cmd(sys.executable, "-m", "mypy"), "--follow-imports=silent", str(target)],
                    cwd=str(repo_root),
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertEqual(mypy_res.returncode, 0, mypy_res.stdout + mypy_res.stderr)

                pyright_bin = shutil.which("pyright")
                if pyright_bin:
                    pr_res = subprocess.run(
                        [pyright_bin, str(target)],
                        cwd=str(repo_root),
                        capture_output=True,
                        text=True,
                        check=False,
                    )
                    self.assertEqual(pr_res.returncode, 0, pr_res.stdout + pr_res.stderr)


if __name__ == "__main__":
    unittest.main()
