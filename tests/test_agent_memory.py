"""Structural checks for the shared agent memory, handoff, and workflow files."""

import json
import os
import re
import unittest
from pathlib import Path

from tools import autonomous_workflow

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

MEMORY_FILES = (
    "AGENTS.md",
    ".agents/memory/context.md",
    ".agents/memory/handoff.md",
    ".agents/memory/workflow_state.json",
    "docs/HANDOFF.md",
    "docs/adr/README.md",
    "docs/adr/0007-autonomous-engineering-workflow.md",
    "docs/agent-memory.md",
    "docs/autonomous-workflow.md",
)

HANDOFF_FIELDS = (
    "Updated",
    "Agent",
    "Status",
    "Goal",
    "Done",
    "Next",
    "Blocked",
    "Verification",
)


class TestAgentMemory(unittest.TestCase):
    """Keep the shared memory small, linked, consistent, and free of duplicate rules."""

    def read(self, relative_path: str) -> str:
        path = os.path.join(ROOT, relative_path)
        self.assertTrue(
            os.path.isfile(path),
            f"missing shared memory file: {relative_path}",
        )
        with open(path, encoding="utf-8") as handle:
            return handle.read()

    def test_shared_files_exist(self):
        for relative_path in MEMORY_FILES:
            with self.subTest(file=relative_path):
                self.read(relative_path)

    def test_agents_file_fits_antigravity_rule_limit(self):
        text = self.read("AGENTS.md")
        self.assertIn("## Memory protocol", text)
        self.assertIn("## Handoff format", text)
        self.assertLessEqual(
            len(text.encode("utf-8")),
            24000,
            "AGENTS.md exceeds Antigravity's 24,000-byte rule limit",
        )

    def test_handoff_has_required_fields(self):
        text = self.read(".agents/memory/handoff.md")
        for field in HANDOFF_FIELDS:
            with self.subTest(field=field):
                self.assertTrue(
                    f"**{field}**" in text or f"## {field}" in text,
                    f"handoff is missing required field: {field}",
                )
        self.assertRegex(
            text,
            r"\*\*Status\*\*: (in-progress|blocked|ready-for-review|done)",
        )

    def test_handoff_files_are_synchronized(self):
        mem_text = self.read(".agents/memory/handoff.md")
        doc_text = self.read("docs/HANDOFF.md")
        mem_date = autonomous_workflow.HANDOFF_DATE_RE.search(mem_text)
        doc_date = autonomous_workflow.HANDOFF_DATE_RE.search(doc_text)
        self.assertIsNotNone(mem_date)
        self.assertIsNotNone(doc_date)
        assert mem_date is not None and doc_date is not None
        self.assertEqual(mem_date.group(1), doc_date.group(1))

    def test_no_helium_subagent_directive_in_canonical_docs(self):
        for rel in autonomous_workflow.POLICY_SCAN_FILES:
            with self.subTest(file=rel):
                text = self.read(rel)
                hits = autonomous_workflow.find_forbidden_helium_subagent_directives(text)
                self.assertEqual(
                    hits,
                    [],
                    f"Forbidden Helium subagent directive detected in {rel}: {hits}",
                )

    def test_policy_scan_covers_strategy_and_adr007(self):
        self.assertIn("docs/DEVELOPMENT_STRATEGY.md", autonomous_workflow.POLICY_SCAN_FILES)
        self.assertIn(
            "docs/adr/0007-autonomous-engineering-workflow.md",
            autonomous_workflow.POLICY_SCAN_FILES,
        )

    def test_development_strategy_inventory_matches_workflow_state(self):
        """F-9: Master Workstream Inventory in DEVELOPMENT_STRATEGY.md matches state."""
        state = json.loads(self.read(".agents/memory/workflow_state.json"))
        strategy = self.read("docs/DEVELOPMENT_STRATEGY.md")
        start = strategy.index("### Master Workstream Inventory")
        end = strategy.index("\n---\n", start)
        table_block = strategy[start:end]

        for item in state["roadmap"]:
            ws_id = item["id"]
            status = item["status"]
            pattern = re.compile(rf"^\|\s*\*\*`{re.escape(ws_id)}`\*\*\s*\|.*$", re.MULTILINE)
            match = pattern.search(table_block)
            with self.subTest(workstream=ws_id, status=status):
                self.assertIsNotNone(match, f"Missing inventory row for {ws_id}")
                row = match.group(0)
                if status == "merged":
                    short_sha = item["merge_sha"][:7]
                    self.assertIn("Merged", row)
                    self.assertIn(short_sha, row)
                    if item.get("merged_pr") is not None:
                        self.assertIn(f"PR #{item['merged_pr']}", row)
                elif status == "deferred":
                    self.assertIn("Deferred", row)
                elif status == "planned":
                    self.assertIn("Planned", row)

    def test_workflow_state_json_valid_and_reconciled(self):
        raw = self.read(".agents/memory/workflow_state.json")
        state = json.loads(raw)
        self.assertEqual(autonomous_workflow.validate_workflow_state(state), [])
        audit = autonomous_workflow.audit_repository(Path(ROOT), check_git=False)
        self.assertTrue(audit.ok, f"Repository memory audit failed: {audit.errors}")

    def test_memory_links_resolve(self):
        text = self.read("AGENTS.md")
        pattern = r"`((?:\.agents/memory/|docs/adr/)[^`]+|SKILL\.md)`"
        for relative_path in re.findall(pattern, text):
            with self.subTest(link=relative_path):
                self.assertTrue(
                    os.path.exists(os.path.join(ROOT, relative_path)),
                    f"broken memory link: {relative_path}",
                )

    def test_adr_index_links_resolve(self):
        text = self.read("docs/adr/README.md")
        for relative_path in re.findall(r"\]\((?!https?://)([^)]+\.md)\)", text):
            with self.subTest(link=relative_path):
                self.assertTrue(
                    os.path.exists(os.path.join(ROOT, "docs", "adr", relative_path)),
                    f"broken ADR index link: {relative_path}",
                )

    def test_no_duplicate_rule_source(self):
        rules_dir = os.path.join(ROOT, ".agents", "rules")
        if os.path.isdir(rules_dir):
            entries = [
                name for name in os.listdir(rules_dir) if name.endswith(".md")
            ]
            self.assertEqual(
                entries,
                [],
                ".agents/rules/*.md would duplicate AGENTS.md; keep shared rules "
                "in AGENTS.md",
            )


if __name__ == "__main__":
    unittest.main()
