"""Pure-Python unit tests for M8: ``mlog.schematic`` (.msch & Base64 exporter/decoder and CLI)."""

from __future__ import annotations

import io
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

import mlog
from mlog.schematic import (
    MSCH_MAGIC,
    MSCH_VERSION,
    ProcessorLink,
    Schematic,
    SchematicBuilder,
    SchematicError,
    _footprint_for_anchor,
    build_processor_schematic,
    decode_processor_config,
    encode_processor_config,
    get_block_size,
    infer_linked_blocks,
)


class TestSchematicCodecAndLayout(unittest.TestCase):
    """Verify pure-Python .msch/Base64 codec, LogicBlock config, and non-overlapping layout."""

    def test_processor_config_round_trip(self) -> None:
        code = "set x 1\nprint x\nprintflush message1\n"
        links = (
            ProcessorLink(name="message1", rel_x=1, rel_y=0),
            ProcessorLink(name="cell1", rel_x=-2, rel_y=3),
        )
        blob = encode_processor_config(code, links)
        decoded = decode_processor_config(blob)
        self.assertEqual(decoded.code, code)
        self.assertEqual(decoded.links, links)

    def test_processor_config_rejects_overlong_link_name(self) -> None:
        with self.assertRaises(SchematicError):
            encode_processor_config(
                "end\n",
                (ProcessorLink(name="a" * 65, rel_x=1, rel_y=0),),
            )

    def test_infer_linked_blocks_ignores_assigned_vars_and_builtins(self) -> None:
        mlog_code = (
            "getlink dyn 0\n"
            "sensor hp dyn @health\n"
            "read val cell1 0\n"
            "write val bank1 1\n"
            "print val\n"
            "printflush message1\n"
            "draw clear 0 0 0 0 0 0\n"
            "drawflush display1\n"
            "control enabled switch1 1 0 0 0\n"
        )
        inferred = infer_linked_blocks(mlog_code)
        self.assertEqual(
            inferred,
            [
                ("cell1", "memory-cell"),
                ("bank1", "memory-bank"),
                ("message1", "message"),
                ("display1", "logic-display"),
                ("switch1", "switch"),
            ],
        )

        # Override display1 -> large-logic-display
        inferred_override = infer_linked_blocks(
            mlog_code, overrides={"display1": "large-logic-display"}
        )
        self.assertIn(("display1", "large-logic-display"), inferred_override)

    def test_multi_tile_layout_never_overlaps_and_round_trips(self) -> None:
        mlog_code = (
            "read a cell1 0\n"
            "write a bank1 0\n"
            "drawflush display1\n"
            "printflush message1\n"
            "control enabled switch1 1 0 0 0\n"
            "control shoot duo1 0 0 0 0\n"
        )
        for proc in ("micro", "logic", "hyper", "world"):
            with self.subTest(processor=proc):
                schem = build_processor_schematic(
                    mlog_code,
                    processor=proc,
                    name=f"test-{proc}",
                    description="Auto layout test",
                    labels=("logic", "v160.9"),
                )
                # Verify zero cell overlaps across every multi-tile block footprint
                occupied: set[tuple[int, int]] = set()
                for tile in schem.tiles:
                    size = get_block_size(tile.block)
                    for cell in _footprint_for_anchor(tile.x, tile.y, size):
                        self.assertGreaterEqual(cell[0], 0)
                        self.assertGreaterEqual(cell[1], 0)
                        self.assertLess(cell[0], schem.width)
                        self.assertLess(cell[1], schem.height)
                        self.assertNotIn(
                            cell, occupied, f"Overlap at {cell} for {tile.block}"
                        )
                        occupied.add(cell)

                raw = schem.to_msch()
                self.assertEqual(raw[:4], MSCH_MAGIC)
                self.assertEqual(raw[4], MSCH_VERSION)

                parsed = Schematic.from_msch(raw)
                self.assertEqual(parsed.width, schem.width)
                self.assertEqual(parsed.height, schem.height)
                self.assertEqual(parsed.name, f"test-{proc}")
                self.assertEqual(parsed.description, "Auto layout test")
                self.assertEqual(parsed.labels, ("logic", "v160.9"))
                self.assertEqual(len(parsed.tiles), len(schem.tiles))

                # Base64 round-trip
                b64 = schem.to_base64()
                parsed_b64 = Schematic.from_base64(b64)
                self.assertEqual(parsed_b64.tiles, parsed.tiles)

                procs = parsed_b64.processor_configs()
                self.assertEqual(len(procs), 1)
                proc_tile, proc_cfg = procs[0]
                self.assertEqual(proc_cfg.code, mlog_code)
                self.assertEqual(len(proc_cfg.links), 6)

                # Every relative link lands on an actual placed tile anchor
                tiles_by_anchor = {(t.x, t.y): t for t in parsed_b64.tiles}
                for link in proc_cfg.links:
                    target_coord = (proc_tile.x + link.rel_x, proc_tile.y + link.rel_y)
                    self.assertIn(target_coord, tiles_by_anchor)

    def test_composable_builder_multi_processor_shared_bank(self) -> None:
        builder = SchematicBuilder(name="dual-proc", labels=("ipc",))
        bank = builder.add_block("memory-bank", x=0, y=0)
        builder.add_processor(
            "write 42 bank1 0\n",
            processor="micro",
            links=[("bank1", bank)],
            auto_infer_links=False,
        )
        builder.add_processor(
            "read x bank1 0\nprint x\nprintflush message1\n",
            processor="logic",
            links=[("bank1", bank)],
            auto_infer_links=True,
        )
        schem = builder.build()
        procs = schem.processor_configs()
        self.assertEqual(len(procs), 2)
        bank_tiles = [t for t in schem.tiles if t.block == "memory-bank"]
        self.assertEqual(len(bank_tiles), 1)
        bt = bank_tiles[0]
        for pt, pcfg in procs:
            bank_links = [lnk for lnk in pcfg.links if lnk.name == "bank1"]
            self.assertEqual(len(bank_links), 1)
            self.assertEqual(
                (pt.x + bank_links[0].rel_x, pt.y + bank_links[0].rel_y),
                (bt.x, bt.y),
            )

    def test_invalid_schematic_inputs_raise_schematic_error(self) -> None:
        with self.assertRaises(SchematicError):
            Schematic.from_msch(b"nope")
        with self.assertRaises(SchematicError):
            Schematic.from_base64("!!!not-base64!!!")
        with self.assertRaises(SchematicError):
            SchematicBuilder().build()


class TestSchematicCli(unittest.TestCase):
    """Verify ``mlog schematic`` and ``mlog compile --msch`` CLI workflows."""

    def _run_cli(self, argv: list[str]) -> tuple[int, str, str]:
        out_buf = io.StringIO()
        err_buf = io.StringIO()
        with redirect_stdout(out_buf), redirect_stderr(err_buf):
            rc = mlog.main(argv)
        return rc, out_buf.getvalue(), err_buf.getvalue()

    def test_schematic_cli_base64_and_binary_file(self) -> None:
        with tempfile.TemporaryDirectory(prefix="mlog_m8_cli_") as tmp:
            root = Path(tmp)
            py_file = root / "blink.py"
            py_file.write_text(
                "from mlog import print, printflush\nprint('hi')\nprintflush('message1')\n",
                encoding="utf-8",
            )
            out_msch = root / "blink.msch"

            # Binary .msch export
            rc1, _, err1 = self._run_cli(
                [
                    "schematic",
                    str(py_file),
                    "--processor",
                    "micro",
                    "--name",
                    "BlinkDemo",
                    "-o",
                    str(out_msch),
                ]
            )
            self.assertEqual(rc1, 0, err1)
            loaded = Schematic.load(out_msch)
            self.assertEqual(loaded.name, "BlinkDemo")
            self.assertEqual({t.block for t in loaded.tiles}, {"micro-processor", "message"})

            # Base64 stdout export
            rc2, out2, err2 = self._run_cli(
                ["schematic", str(py_file), "--base64", "--no-links", "--no-clipboard"]
            )
            self.assertEqual(rc2, 0, err2)
            loaded2 = Schematic.from_base64(out2.strip())
            self.assertEqual(len(loaded2.tiles), 1)
            self.assertEqual(loaded2.tiles[0].block, "logic-processor")

            # Raw .mlog input with --link-block override
            mlog_file = root / "raw.mlog"
            mlog_file.write_text("drawflush display1\n", encoding="utf-8")
            rc3, out3, err3 = self._run_cli(
                [
                    "schematic",
                    str(mlog_file),
                    "--link-block",
                    "display1=large-logic-display",
                    "--no-clipboard",
                ]
            )
            self.assertEqual(rc3, 0, err3)
            loaded3 = Schematic.from_base64(out3.strip())
            self.assertIn("large-logic-display", {t.block for t in loaded3.tiles})

    def test_compile_cli_with_msch_flag(self) -> None:
        with tempfile.TemporaryDirectory(prefix="mlog_m8_compile_") as tmp:
            root = Path(tmp)
            py_file = root / "calc.py"
            py_file.write_text(
                "from mlog import BlockArray\na = BlockArray('cell1', 4)\na[0] = 7\n",
                encoding="utf-8",
            )
            out_mlog = root / "calc.mlog"
            out_msch = root / "calc.msch"

            rc, _, err = self._run_cli(
                [
                    "compile",
                    str(py_file),
                    "-o",
                    str(out_mlog),
                    "--msch",
                    str(out_msch),
                    "--processor",
                    "hyper",
                    "--schematic-name",
                    "CalcHyper",
                    "--no-clipboard",
                ]
            )
            self.assertEqual(rc, 0, err)
            self.assertTrue(out_mlog.is_file())
            self.assertTrue(out_msch.is_file())

            schem = Schematic.load(out_msch)
            self.assertEqual(schem.name, "CalcHyper")
            procs = schem.processor_configs()
            self.assertEqual(len(procs), 1)
            self.assertEqual(procs[0][0].block, "hyper-processor")
            self.assertEqual(procs[0][1].code, out_mlog.read_text(encoding="utf-8"))
            self.assertEqual([lnk.name for lnk in procs[0][1].links], ["cell1"])

            # --msch - prints Base64 to stdout
            rc_b64, out_b64, err_b64 = self._run_cli(
                ["compile", str(py_file), "--msch", "-", "--no-clipboard"]
            )
            self.assertEqual(rc_b64, 0, err_b64)
            schem_b64 = Schematic.from_base64(out_b64.strip())
            self.assertEqual(len(schem_b64.processor_configs()), 1)


if __name__ == "__main__":
    unittest.main()
