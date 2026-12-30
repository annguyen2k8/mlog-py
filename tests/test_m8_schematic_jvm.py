"""Real Mindustry v160.9 JVM round-trip tests for M8: ``Schematics.read()`` verification."""

from __future__ import annotations

import unittest

from mlog import compile_py
from mlog.mindustry_validator import (
    inspect_schematic_with_mindustry,
    is_mindustry_available,
)
from mlog.schematic import SchematicBuilder, build_processor_schematic


@unittest.skipUnless(is_mindustry_available(), "Mindustry JVM harness unavailable")
class TestM8SchematicJvmRoundTrip(unittest.TestCase):
    """Verify generated .msch binaries & Base64 strings against real Mindustry Schematics.read()."""

    def test_single_processor_types_and_links_round_trip_in_mindustry(self) -> None:
        py_src = (
            "from mlog import BlockArray, draw, drawflush, print, printflush\n"
            "mem = BlockArray('cell1', 4)\n"
            "mem[0] = 42\n"
            "draw.clear(0, 0, 0)\n"
            "drawflush('display1')\n"
            "print('ok')\n"
            "printflush('message1')\n"
        )
        compiled_mlog = compile_py(py_src).mlog

        for proc_kind, expected_block in (
            ("micro", "micro-processor"),
            ("logic", "logic-processor"),
            ("hyper", "hyper-processor"),
            ("world", "world-processor"),
        ):
            with self.subTest(processor=proc_kind):
                schem = build_processor_schematic(
                    compiled_mlog,
                    processor=proc_kind,
                    name=f"JVM-{proc_kind}",
                    description="Verified in Mindustry v160.9",
                    labels=("mlog-py", proc_kind),
                )
                info = inspect_schematic_with_mindustry(schem.to_msch())
                self.assertTrue(info["ok"], f"Mindustry Schematics.read failed: {info}")
                self.assertEqual(info["width"], schem.width)
                self.assertEqual(info["height"], schem.height)
                self.assertEqual(info["tile_count"], len(schem.tiles))
                self.assertEqual(info["tags"].get("name"), f"JVM-{proc_kind}")
                self.assertEqual(
                    info["tags"].get("description"), "Verified in Mindustry v160.9"
                )

                tile_blocks = {t["block"] for t in info["tiles"]}
                self.assertEqual(
                    tile_blocks,
                    {expected_block, "memory-cell", "logic-display", "message"},
                )

                self.assertEqual(len(info["processors"]), 1)
                proc_info = next(iter(info["processors"].values()))
                self.assertEqual(proc_info["code"], compiled_mlog)

                links_by_name = {lnk["name"]: lnk for lnk in proc_info["links"]}
                self.assertEqual(
                    set(links_by_name.keys()), {"cell1", "display1", "message1"}
                )
                self.assertEqual(links_by_name["cell1"]["target_block"], "memory-cell")
                self.assertTrue(links_by_name["cell1"]["valid"])
                self.assertEqual(
                    links_by_name["display1"]["target_block"], "logic-display"
                )
                self.assertTrue(links_by_name["display1"]["valid"])
                self.assertEqual(links_by_name["message1"]["target_block"], "message")
                self.assertTrue(links_by_name["message1"]["valid"])

    def test_base64_large_display_and_bank_override_in_mindustry(self) -> None:
        mlog_code = (
            "write 100 bank1 0\n"
            "draw color 255 0 0 255 0 0\n"
            "drawflush display1\n"
            "control enabled switch1 1 0 0 0\n"
        )
        schem = build_processor_schematic(
            mlog_code,
            processor="hyper",
            name="LargeDisplayTest",
            link_block_overrides={"display1": "large-logic-display"},
        )
        info = inspect_schematic_with_mindustry(schem.to_base64())
        self.assertTrue(info["ok"], f"Schematics.readBase64 failed: {info}")
        proc_info = next(iter(info["processors"].values()))
        self.assertEqual(proc_info["code"], mlog_code)
        links_by_name = {lnk["name"]: lnk for lnk in proc_info["links"]}
        self.assertEqual(links_by_name["bank1"]["target_block"], "memory-bank")
        self.assertTrue(links_by_name["bank1"]["valid"])
        self.assertEqual(
            links_by_name["display1"]["target_block"], "large-logic-display"
        )
        self.assertTrue(links_by_name["display1"]["valid"])
        self.assertEqual(links_by_name["switch1"]["target_block"], "switch")
        self.assertTrue(links_by_name["switch1"]["valid"])

    def test_multi_processor_shared_bank_schematic_in_mindustry(self) -> None:
        builder = SchematicBuilder(name="SharedBankIPC", labels=("ipc",))
        shared_bank = builder.add_block("memory-bank", x=0, y=0)
        code_a = "write 777 bank1 0\n"
        code_b = "read v bank1 0\nprint v\nprintflush message1\n"
        builder.add_processor(
            code_a,
            processor="micro",
            links=[("bank1", shared_bank)],
            auto_infer_links=False,
        )
        builder.add_processor(
            code_b,
            processor="logic",
            links=[("bank1", shared_bank)],
            auto_infer_links=True,
        )
        schem = builder.build()

        info = inspect_schematic_with_mindustry(schem.to_msch())
        self.assertTrue(info["ok"], f"Multi-processor schematic failed: {info}")
        self.assertEqual(len(info["processors"]), 2)
        codes_found = {p["code"] for p in info["processors"].values()}
        self.assertEqual(codes_found, {code_a, code_b})
        for proc_info in info["processors"].values():
            for lnk in proc_info["links"]:
                self.assertTrue(
                    lnk["valid"],
                    f"Link {lnk} was not valid after Mindustry Schematics.place()",
                )


if __name__ == "__main__":
    unittest.main()
