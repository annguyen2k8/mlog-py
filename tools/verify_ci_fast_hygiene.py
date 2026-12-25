#!/usr/bin/env python3
"""Strict verification gate for ``python run_tests.py --fast -v`` CI logs.

Parses verbose ``unittest`` output with an explicit state machine into
structured records and validates:
- Anchored, unique, and internally consistent summary counts (F-3).
- Consistency between parsed test records and reported summary counts.
- Legitimate test identifier prefixes (unprefixed or ``tests.`` only) and
  test method names with or without underscores (F-2, F-6).
- Individual passing verification of every expected ``TestMirrorParity`` test,
  rejecting missing, duplicated, skipped, failed, errored, malformed, or
  conflicting records (F-4).
- Case-insensitive skip detection across complete multiline records (F-1, F-8).
- Standalone Java/javac token matching without false positives such as
  ``javascript`` (F-5).
- Rejection of generic fixture-level skips (``setUpClass`` / ``setUpModule`` /
  ``tearDownClass`` / ``tearDownModule``) and skips from ``JVM_TEST_MODULES``
  even when skip reasons lack keywords (F-7).
"""

from __future__ import annotations

import collections
import dataclasses
import enum
import pathlib
import re
import sys
import unittest
from collections.abc import Iterable
from typing import Optional

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

ANSI_ESCAPE_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")

# Anchored summary / runner metadata patterns (ASCII digits only; NEW-5).
DISCOVERED_BANNER_RE = re.compile(
    r"^=== Running FAST TIER \(Pure Python: (\d+) tests\) ===$",
    re.ASCII,
)
SUMMARY_LINE_RE = re.compile(
    r"^Completed in (?P<elapsed>\d+(?:\.\d+)?)s"
    r" \| Ran: (?P<ran>\d+)"
    r" \| Passed: (?P<passed>\d+)"
    r" \| Skipped: (?P<skipped>\d+)"
    r" \| Failures: (?P<failures>\d+)"
    r" \| Errors: (?P<errors>\d+)$",
    re.ASCII,
)
UNITTEST_RAN_RE = re.compile(
    r"^Ran (?P<ran>\d+) tests? in \d+(?:\.\d+)?s$",
    re.ASCII,
)
UNITTEST_OK_RE = re.compile(r"^OK(?: \((?P<details>[^)]+)\))?$", re.ASCII)
UNITTEST_FAILED_RE = re.compile(r"^FAILED \((?P<details>[^)]+)\)$", re.ASCII)
ERROR_SECTION_SEP_RE = re.compile(r"^={70}$")
DASH_SEP_RE = re.compile(r"^-{70}$")
ERROR_HEADER_RE = re.compile(r"^(?:ERROR|FAIL|UNEXPECTED SUCCESS): .+$")

# Test and fixture header pattern.
# Handles:
#   test_foo (test_mod.TestCls.test_foo) ... ok
#   testnounderscore (tests.test_mod.TestCls.testnounderscore)
#   setUpClass (test_mod.TestCls) ... skipped 'reason'
#   setUpModule (test_mod) ... skipped 'reason'
#     test_foo (test_mod.TestCls.test_foo) (i=1) ... FAIL
#     test_foo (test_mod.TestCls.test_foo) [msg] (i=1) ... skipped 'reason'
FIXTURE_METHODS = frozenset(
    {"setUpClass", "tearDownClass", "setUpModule", "tearDownModule"}
)
HEADER_RE = re.compile(
    r"^(?P<indent>  )?"
    r"(?P<method>test\w*|setUpClass|tearDownClass|setUpModule|tearDownModule)"
    r" \((?P<qual>[^()]+)\)"
    r"(?: (?P<subtest>(?:\[.+?\](?: \(.+?\))?|\(.+?\))))?"
    r"(?:(?P<ellipsis> \.\.\.)(?: (?P<tail>.*))?)?$",
    re.ASCII,
)

# Case-insensitive skip token detector for dangling/unattributed skip lines.
ANY_SKIPPED_TOKEN_RE = re.compile(r"\.\.\.\s*skipped\b", re.IGNORECASE)

# Prohibited Mindustry/JVM skip keywords:
# - mindustry, jvm, logicids match as case-insensitive substrings (covers CamelCase
#   class names like TestJvmRunner / TestMindustryLeak and filenames like logicids.dat).
# - java / javac / jdk / openjdk / jre require non-letter boundaries so standalone
#   "java", "javac", "java21", "javac21", "test_java_runtime", "java-21", "jdk",
#   "openjdk", and "jre" match while "javascript", "JavaScript", "pyjavascript",
#   and "Javanese" do not (F-5, NEW-6).
PROHIBITED_SKIP_KEYWORD_RE = re.compile(
    r"mindustry|jvm|logicids|(?<![A-Za-z])(?:javac?|jdk|openjdk|jre)(?![A-Za-z])",
    re.IGNORECASE,
)


class HygieneVerificationError(ValueError):
    """Raised when a ``--fast`` CI log violates any hygiene or parity contract."""


class _ParserState(enum.Enum):
    IDLE = "idle"
    AWAITING_DOCSTRING_AND_OUTCOME = "awaiting_docstring_and_outcome"
    AWAITING_STANDALONE_OUTCOME = "awaiting_standalone_outcome"


@dataclasses.dataclass(frozen=True)
class ParsedQualifier:
    """Validated ``unittest`` qualifier broken into canonical components."""

    prefix: str  # "" or "tests."
    module: str
    class_name: Optional[str]
    method_suffix: Optional[str]


@dataclasses.dataclass(frozen=True)
class TestRecord:
    """Structured representation of a single ``unittest -v`` test or fixture record."""

    kind: str  # "test", "subtest", "fixture"
    method: str
    qualifier: str
    subtest_info: Optional[str]
    description_lines: tuple[str, ...]
    outcome: str  # ok, skipped, fail, error, expected_failure, unexpected_success, subtest_parent, incomplete
    reason: Optional[str]
    raw_lines: tuple[str, ...]
    line_no: int

    @property
    def searchable_text(self) -> str:
        """Full multiline text for keyword inspection (all raw lines + reason; NEW-1)."""
        parts = list(self.raw_lines)
        if self.reason is not None and not any(self.reason in ln for ln in parts):
            parts.append(self.reason)
        return "\n".join(parts)


@dataclasses.dataclass(frozen=True)
class SummaryRecord:
    """Parsed ``run_tests.py`` summary line."""

    elapsed: str
    ran: int
    passed: int
    skipped: int
    failures: int
    errors: int
    line_no: int


@dataclasses.dataclass(frozen=True)
class ParsedFastLog:
    """Complete structured parse of a ``run_tests.py --fast -v`` log."""

    records: tuple[TestRecord, ...]
    summaries: tuple[SummaryRecord, ...]
    discovered_counts: tuple[int, ...]
    unittest_ran_counts: tuple[int, ...]
    unittest_ok_details: tuple[Optional[str], ...]
    unittest_failed_details: tuple[str, ...]
    error_section_headers: tuple[str, ...]
    unmatched_skip_lines: tuple[tuple[int, str], ...]
    records_after_summary: tuple[TestRecord, ...]


@dataclasses.dataclass(frozen=True)
class VerificationResult:
    """Summary of a passing ``--fast`` CI hygiene verification."""

    ran: int
    passed: int
    skipped: int
    parity_passed: int
    parity_expected: int

    def format_message(self) -> str:
        return (
            f"Verified --fast hygiene: {self.passed}/{self.ran} passed "
            f"({self.parity_passed}/{self.parity_expected} mirror parity), "
            f"{self.skipped} non-Mindustry skipped."
        )


def _parse_outcome(text: str) -> Optional[tuple[str, Optional[str]]]:
    """Parse a ``unittest`` outcome token.

    ``ok`` requires exact lowercase matching; non-passing outcomes (including
    ``skipped``) are matched case-insensitively (F-8).
    """
    if text == "ok":
        return ("ok", None)
    lower = text.lower()
    if lower == "fail":
        return ("fail", None)
    if lower == "error":
        return ("error", None)
    if lower == "expected failure":
        return ("expected_failure", None)
    if lower == "unexpected success":
        return ("unexpected_success", None)
    if lower == "skipped":
        return ("skipped", "")
    if lower.startswith("skipped") and len(text) > 7 and text[7].isspace():
        return ("skipped", text[7:].strip())
    return None


def parse_test_qualifier(
    method: str, qualifier: str, *, is_fixture: bool = False
) -> Optional[ParsedQualifier]:
    """Validate and split a ``unittest`` qualifier.

    Only unprefixed discovery output (``mod.Cls[.method]``) and ``tests.``-prefixed
    output (``tests.mod.Cls[.method]``) are accepted. Arbitrary package prefixes
    (e.g. ``evil.fake.test_mirror_parity...``) are rejected (F-2).
    """
    parts = qualifier.split(".")
    if not parts or not all(part.isidentifier() for part in parts):
        return None

    prefix = ""
    rest = parts
    if parts[0] == "tests":
        prefix = "tests."
        rest = parts[1:]

    if is_fixture:
        if method in {"setUpModule", "tearDownModule"}:
            if len(rest) == 1:
                return ParsedQualifier(prefix, rest[0], None, None)
            return None
        if len(rest) == 2:
            return ParsedQualifier(prefix, rest[0], rest[1], None)
        return None

    if len(rest) == 2:
        return ParsedQualifier(prefix, rest[0], rest[1], None)
    if len(rest) == 3 and rest[2] == method:
        return ParsedQualifier(prefix, rest[0], rest[1], rest[2])
    return None


@dataclasses.dataclass
class _PendingRecord:
    kind: str
    method: str
    qualifier: str
    subtest_info: Optional[str]
    line_no: int
    description_lines: list[str]
    raw_lines: list[str]

    def finalize(self, outcome: str, reason: Optional[str] = None) -> TestRecord:
        return TestRecord(
            kind=self.kind,
            method=self.method,
            qualifier=self.qualifier,
            subtest_info=self.subtest_info,
            description_lines=tuple(self.description_lines),
            outcome=outcome,
            reason=reason,
            raw_lines=tuple(self.raw_lines),
            line_no=self.line_no,
        )


def _classify_kind(method: str, indent: Optional[str], subtest: Optional[str]) -> str:
    if method in FIXTURE_METHODS:
        return "fixture"
    if indent is not None or subtest is not None:
        return "subtest"
    return "test"


def parse_fast_log(log_text: str) -> ParsedFastLog:
    """Parse ``run_tests.py --fast -v`` output using an explicit state machine."""
    state = _ParserState.IDLE
    pending: Optional[_PendingRecord] = None
    in_error_section = False
    awaiting_unittest_status = False
    seen_summary = False

    records: list[TestRecord] = []
    records_after_summary: list[TestRecord] = []
    summaries: list[SummaryRecord] = []
    discovered_counts: list[int] = []
    unittest_ran_counts: list[int] = []
    unittest_ok_details: list[Optional[str]] = []
    unittest_failed_details: list[str] = []
    error_section_headers: list[str] = []
    unmatched_skip_lines: list[tuple[int, str]] = []

    def emit(record: TestRecord) -> None:
        records.append(record)
        if seen_summary:
            records_after_summary.append(record)

    def flush_incomplete() -> None:
        nonlocal state, pending
        if pending is not None:
            emit(pending.finalize("incomplete"))
            pending = None
        state = _ParserState.IDLE

    for line_no, raw_line in enumerate(log_text.splitlines(), start=1):
        line = ANSI_ESCAPE_RE.sub("", raw_line)

        # Check structural markers that always terminate a pending record.
        summary_match = SUMMARY_LINE_RE.match(line)
        if summary_match is not None:
            flush_incomplete()
            summaries.append(
                SummaryRecord(
                    elapsed=summary_match.group("elapsed"),
                    ran=int(summary_match.group("ran")),
                    passed=int(summary_match.group("passed")),
                    skipped=int(summary_match.group("skipped")),
                    failures=int(summary_match.group("failures")),
                    errors=int(summary_match.group("errors")),
                    line_no=line_no,
                )
            )
            seen_summary = True
            awaiting_unittest_status = False
            continue

        banner_match = DISCOVERED_BANNER_RE.match(line)
        if banner_match is not None:
            flush_incomplete()
            discovered_counts.append(int(banner_match.group(1)))
            continue

        ran_match = UNITTEST_RAN_RE.match(line)
        if ran_match is not None:
            flush_incomplete()
            unittest_ran_counts.append(int(ran_match.group("ran")))
            in_error_section = False
            awaiting_unittest_status = True
            continue

        if ERROR_SECTION_SEP_RE.match(line) and state is not _ParserState.AWAITING_STANDALONE_OUTCOME:
            flush_incomplete()
            error_section_headers.append(f"L{line_no}: unexpected unittest error separator")
            in_error_section = True
            awaiting_unittest_status = False
            continue

        if ERROR_HEADER_RE.match(line):
            flush_incomplete()
            error_section_headers.append(f"L{line_no}: {line}")
            in_error_section = True
            continue

        if awaiting_unittest_status:
            if not line.strip():
                continue
            ok_match = UNITTEST_OK_RE.match(line)
            if ok_match is not None:
                unittest_ok_details.append(ok_match.group("details"))
                awaiting_unittest_status = False
                continue
            failed_match = UNITTEST_FAILED_RE.match(line)
            if failed_match is not None:
                unittest_failed_details.append(failed_match.group("details"))
                awaiting_unittest_status = False
                continue
            # Unexpected non-empty line after "Ran N tests": leave status wait
            # and still inspect the line normally so nothing can hide behind it.
            awaiting_unittest_status = False

        if in_error_section:
            if ANY_SKIPPED_TOKEN_RE.search(line):
                unmatched_skip_lines.append((line_no, line))
            continue

        if state is _ParserState.AWAITING_DOCSTRING_AND_OUTCOME:
            assert pending is not None
            if DASH_SEP_RE.match(line):
                flush_incomplete()
                continue
            header_check = HEADER_RE.match(line)
            if header_check is not None:
                # A new header arrived before the previous record got an outcome.
                flush_incomplete()
                # Fall through to IDLE processing for the current line.
            else:
                pending.raw_lines.append(line)
                # Try right-most " ... <outcome>" first so docstrings containing
                # "..." still parse cleanly.
                if " ... " in line:
                    left, right = line.rsplit(" ... ", 1)
                    parsed_out = _parse_outcome(right)
                    if parsed_out is not None:
                        if left:
                            pending.description_lines.append(left)
                        emit(pending.finalize(parsed_out[0], parsed_out[1]))
                        pending = None
                        state = _ParserState.IDLE
                        continue
                    # Ellipsis followed by interleaved test stdout/stderr noise.
                    # Use rsplit so docstrings containing " ... " retain all text
                    # before the unittest separator (NEW-1).
                    doc_part, _noise = line.rsplit(" ... ", 1)
                    if doc_part:
                        pending.description_lines.append(doc_part)
                    state = _ParserState.AWAITING_STANDALONE_OUTCOME
                    continue
                if line.startswith("... "):
                    parsed_out = _parse_outcome(line[4:])
                    if parsed_out is not None:
                        emit(pending.finalize(parsed_out[0], parsed_out[1]))
                        pending = None
                        state = _ParserState.IDLE
                        continue
                    state = _ParserState.AWAITING_STANDALONE_OUTCOME
                    continue
                if line.endswith(" ...") or line == "...":
                    doc_part = line[:-4] if line.endswith(" ...") else ""
                    if doc_part:
                        pending.description_lines.append(doc_part)
                    state = _ParserState.AWAITING_STANDALONE_OUTCOME
                    continue
                # Additional docstring line.
                pending.description_lines.append(line)
                continue

        if state is _ParserState.AWAITING_STANDALONE_OUTCOME:
            assert pending is not None
            if DASH_SEP_RE.match(line):
                flush_incomplete()
                continue
            parsed_out = _parse_outcome(line)
            if parsed_out is not None:
                pending.raw_lines.append(line)
                emit(pending.finalize(parsed_out[0], parsed_out[1]))
                pending = None
                state = _ParserState.IDLE
                continue
            header_check = HEADER_RE.match(line)
            if header_check is not None:
                next_kind = _classify_kind(
                    header_check.group("method"),
                    header_check.group("indent"),
                    header_check.group("subtest"),
                )
                if next_kind == "subtest" and pending.kind == "test":
                    # Parent test emitted " ... \n" before a failing/errored subtest.
                    emit(pending.finalize("subtest_parent"))
                    pending = None
                    state = _ParserState.IDLE
                else:
                    flush_incomplete()
                # Fall through to IDLE processing for the current header line.
            else:
                # Interleaved stdout/stderr printed while the test ran.
                if ANY_SKIPPED_TOKEN_RE.search(line):
                    unmatched_skip_lines.append((line_no, line))
                pending.raw_lines.append(line)
                continue

        # State is IDLE here.
        if DASH_SEP_RE.match(line):
            continue

        header_match = HEADER_RE.match(line)
        if header_match is not None:
            method = header_match.group("method")
            qual = header_match.group("qual")
            indent = header_match.group("indent")
            subtest = header_match.group("subtest")
            has_ellipsis = header_match.group("ellipsis") is not None
            tail = header_match.group("tail")
            kind = _classify_kind(method, indent, subtest)

            record_builder = _PendingRecord(
                kind=kind,
                method=method,
                qualifier=qual,
                subtest_info=subtest,
                line_no=line_no,
                description_lines=[],
                raw_lines=[line],
            )
            if has_ellipsis:
                if tail is not None:
                    parsed_out = _parse_outcome(tail)
                    if parsed_out is not None:
                        emit(record_builder.finalize(parsed_out[0], parsed_out[1]))
                        continue
                    if ANY_SKIPPED_TOKEN_RE.search(tail):
                        unmatched_skip_lines.append((line_no, line))
                pending = record_builder
                state = _ParserState.AWAITING_STANDALONE_OUTCOME
            else:
                pending = record_builder
                state = _ParserState.AWAITING_DOCSTRING_AND_OUTCOME
            continue

        if ANY_SKIPPED_TOKEN_RE.search(line):
            unmatched_skip_lines.append((line_no, line))

    flush_incomplete()

    return ParsedFastLog(
        records=tuple(records),
        summaries=tuple(summaries),
        discovered_counts=tuple(discovered_counts),
        unittest_ran_counts=tuple(unittest_ran_counts),
        unittest_ok_details=tuple(unittest_ok_details),
        unittest_failed_details=tuple(unittest_failed_details),
        error_section_headers=tuple(error_section_headers),
        unmatched_skip_lines=tuple(unmatched_skip_lines),
        records_after_summary=tuple(records_after_summary),
    )


def _load_default_expected_parity() -> set[str]:
    from tests.test_mirror_parity import TestMirrorParity

    return set(unittest.defaultTestLoader.getTestCaseNames(TestMirrorParity))


def _load_default_jvm_modules() -> set[str]:
    from run_tests import JVM_TEST_MODULES

    return set(JVM_TEST_MODULES)


def _parse_ok_count(details: Optional[str], label: str) -> int:
    if not details:
        return 0
    m = re.search(rf"\b{re.escape(label)}=(\d+)\b", details, re.ASCII)
    return int(m.group(1)) if m else 0


def verify_fast_suite_log(
    log_text: str,
    *,
    expected_parity: Optional[Iterable[str]] = None,
    jvm_test_modules: Optional[Iterable[str]] = None,
    require_unittest_footer: bool = False,
) -> VerificationResult:
    """Validate parsed ``--fast -v`` log text against all CI hygiene invariants."""
    expected_set = (
        _load_default_expected_parity()
        if expected_parity is None
        else set(expected_parity)
    )
    if not expected_set:
        raise HygieneVerificationError("No mirror parity tests defined!")

    jvm_modules = (
        _load_default_jvm_modules()
        if jvm_test_modules is None
        else set(jvm_test_modules)
    )

    parsed = parse_fast_log(log_text)

    # 1. Summary presence, uniqueness, and arithmetic consistency (F-3).
    if len(parsed.summaries) == 0:
        raise HygieneVerificationError(
            "Could not parse anchored run_tests.py --fast summary line"
        )
    if len(parsed.summaries) > 1:
        lines = [s.line_no for s in parsed.summaries]
        raise HygieneVerificationError(
            f"Expected exactly 1 summary line, found {len(parsed.summaries)} "
            f"(lines {lines})"
        )
    summary = parsed.summaries[0]

    if parsed.records_after_summary:
        bad = [f"L{r.line_no}: {r.method} ({r.qualifier})" for r in parsed.records_after_summary]
        raise HygieneVerificationError(
            f"Test record(s) appeared after summary line L{summary.line_no}: {bad}"
        )

    if summary.ran <= 0:
        raise HygieneVerificationError(f"Summary reported zero tests ran: {summary}")
    if summary.ran < len(expected_set):
        raise HygieneVerificationError(
            f"Summary Ran count ({summary.ran}) is fewer than expected mirror parity "
            f"tests ({len(expected_set)})"
        )
    if summary.failures != 0 or summary.errors != 0:
        raise HygieneVerificationError(
            f"Summary reported non-zero failures/errors: "
            f"failures={summary.failures}, errors={summary.errors}"
        )
    if summary.passed + summary.skipped + summary.failures + summary.errors != summary.ran:
        raise HygieneVerificationError(
            "Inconsistent summary counts: "
            f"passed({summary.passed}) + skipped({summary.skipped}) + "
            f"failures({summary.failures}) + errors({summary.errors}) != ran({summary.ran})"
        )

    # Cross-check optional run_tests.py banner & unittest footer counts (F-3).
    if len(parsed.discovered_counts) > 1:
        raise HygieneVerificationError(
            f"Multiple FAST TIER discovery banners found: {parsed.discovered_counts}"
        )
    if len(parsed.discovered_counts) == 1 and parsed.discovered_counts[0] != summary.ran:
        raise HygieneVerificationError(
            f"Discovered test count ({parsed.discovered_counts[0]}) does not match "
            f"summary Ran count ({summary.ran})"
        )

    if len(parsed.unittest_ran_counts) > 1:
        raise HygieneVerificationError(
            f"Multiple unittest 'Ran ... tests' lines found: {parsed.unittest_ran_counts}"
        )
    if require_unittest_footer and len(parsed.unittest_ran_counts) != 1:
        raise HygieneVerificationError(
            "Missing required unittest 'Ran N tests in ...' footer"
        )
    if len(parsed.unittest_ran_counts) == 1 and parsed.unittest_ran_counts[0] != summary.ran:
        raise HygieneVerificationError(
            f"unittest 'Ran {parsed.unittest_ran_counts[0]} tests' does not match "
            f"summary Ran count ({summary.ran})"
        )

    if parsed.unittest_failed_details:
        raise HygieneVerificationError(
            f"unittest reported FAILED footer: {parsed.unittest_failed_details}"
        )
    if len(parsed.unittest_ok_details) > 1:
        raise HygieneVerificationError(
            f"Multiple unittest OK status lines found: {parsed.unittest_ok_details}"
        )
    if require_unittest_footer and len(parsed.unittest_ok_details) != 1:
        raise HygieneVerificationError(
            "Missing required unittest 'OK' status footer"
        )
    if len(parsed.unittest_ok_details) == 1:
        ok_skipped = _parse_ok_count(parsed.unittest_ok_details[0], "skipped")
        if ok_skipped != summary.skipped:
            raise HygieneVerificationError(
                f"unittest OK footer skipped count ({ok_skipped}) does not match "
                f"summary Skipped count ({summary.skipped})"
            )
        ok_xfail = _parse_ok_count(parsed.unittest_ok_details[0], "expected failures")
        parsed_xfail = sum(1 for r in parsed.records if r.outcome == "expected_failure")
        if ok_xfail != parsed_xfail:
            raise HygieneVerificationError(
                f"unittest OK footer expected failures ({ok_xfail}) does not match "
                f"parsed expected_failure records ({parsed_xfail})"
            )
        ok_unexp = _parse_ok_count(parsed.unittest_ok_details[0], "unexpected successes")
        if ok_unexp != 0:
            raise HygieneVerificationError(
                f"unittest OK footer reported unexpected successes ({ok_unexp})"
            )

    if parsed.error_section_headers:
        raise HygieneVerificationError(
            f"Error/failure section header(s) present in log: "
            f"{list(parsed.error_section_headers)}"
        )

    if parsed.unmatched_skip_lines:
        formatted = [f"L{ln}: {txt}" for ln, txt in parsed.unmatched_skip_lines]
        raise HygieneVerificationError(
            f"Malformed or unattributed skip line(s) detected: {formatted}"
        )

    # 2. Validate every parsed record (malformed, failing, errored, invalid prefix).
    incomplete_records = [r for r in parsed.records if r.outcome == "incomplete"]
    if incomplete_records:
        bad = [f"L{r.line_no}: {r.method} ({r.qualifier})" for r in incomplete_records]
        raise HygieneVerificationError(
            f"Malformed or unterminated test record(s): {bad}"
        )

    failing_records = [
        r
        for r in parsed.records
        if r.outcome in {"fail", "error", "unexpected_success"}
    ]
    if failing_records:
        bad = [
            f"L{r.line_no}: {r.method} ({r.qualifier}) [{r.outcome}]"
            for r in failing_records
        ]
        raise HygieneVerificationError(
            f"Failing, errored, or subtest-failed record(s) detected: {bad}"
        )

    # 3. Validate qualifiers (F-2), duplicates, parity records (F-4), and skips (F-1, F-5, F-7, F-8).
    invalid_qualifiers: list[str] = []
    seen_test_keys: dict[tuple[str, str, str], list[TestRecord]] = collections.defaultdict(list)
    parity_records: dict[str, list[TestRecord]] = collections.defaultdict(list)
    fixture_records: list[str] = []
    leaked_jvm_modules: list[str] = []
    leaked_skips: list[str] = []
    ok_test_count = 0
    xfail_test_count = 0
    skipped_record_count = 0
    subtest_parent_count = 0
    subtest_skipped_count = 0

    for idx, record in enumerate(parsed.records):
        is_fixture = record.kind == "fixture"
        pq = parse_test_qualifier(record.method, record.qualifier, is_fixture=is_fixture)
        if pq is None:
            invalid_qualifiers.append(
                f"L{record.line_no}: {record.method} ({record.qualifier})"
            )
            continue

        if is_fixture:
            fixture_records.append(
                f"L{record.line_no}: {record.method} ({record.qualifier}) "
                f"[outcome={record.outcome}, reason={record.reason!r}]"
            )
            continue

        if pq.module in jvm_modules:
            leaked_jvm_modules.append(
                f"L{record.line_no}: {record.method} ({record.qualifier}) [{record.outcome}]"
            )

        if pq.module == "test_mirror_parity" and pq.class_name == "TestMirrorParity":
            parity_records[record.method].append(record)

        if record.kind == "subtest":
            if record.outcome == "skipped":
                skipped_record_count += 1
                subtest_skipped_count += 1
                if PROHIBITED_SKIP_KEYWORD_RE.search(record.searchable_text):
                    leaked_skips.append(
                        f"L{record.line_no}: {record.searchable_text!r}"
                    )
            else:
                raise HygieneVerificationError(
                    f"Unexpected non-skipped subtest record at L{record.line_no}: "
                    f"{record.method} ({record.qualifier}) [{record.outcome}]"
                )
            continue

        canonical_key = (pq.module, pq.class_name or "", record.method)
        seen_test_keys[canonical_key].append(record)

        if record.outcome == "ok":
            ok_test_count += 1
        elif record.outcome == "expected_failure":
            xfail_test_count += 1
        elif record.outcome == "skipped":
            skipped_record_count += 1
            if PROHIBITED_SKIP_KEYWORD_RE.search(record.searchable_text):
                leaked_skips.append(
                    f"L{record.line_no}: {record.searchable_text!r}"
                )
        elif record.outcome == "subtest_parent":
            # A subtest parent is only valid if followed immediately by at least one
            # skipped subtest record (failing/errored subtests were already rejected).
            next_rec = parsed.records[idx + 1] if idx + 1 < len(parsed.records) else None
            if next_rec is None or next_rec.kind != "subtest":
                raise HygieneVerificationError(
                    f"Malformed subtest parent without child subtest record at "
                    f"L{record.line_no}: {record.method} ({record.qualifier})"
                )
            subtest_parent_count += 1

    if invalid_qualifiers:
        raise HygieneVerificationError(
            "Disallowed or malformed test identifier(s) (only unprefixed or "
            f"'tests.' prefix allowed): {invalid_qualifiers}"
        )

    # Reject fixture-level records (setUpClass / setUpModule / tearDown*) (F-7, NEW-7).
    if fixture_records:
        raise HygieneVerificationError(
            f"Prohibited fixture-level skip/record(s) detected in --fast: {fixture_records}"
        )

    # Reject any record belonging to JVM_TEST_MODULES regardless of outcome (F-7, NEW-7).
    if leaked_jvm_modules:
        raise HygieneVerificationError(
            f"Mindustry-dependent test(s) leaked into --fast (JVM_TEST_MODULES): {leaked_jvm_modules}"
        )

    # Reject Mindustry/JVM/java/javac/jdk/openjdk/jre/logicids skips (F-1, F-5, F-8, NEW-1, NEW-6).
    if leaked_skips:
        raise HygieneVerificationError(
            f"Mindustry-dependent test(s) leaked into --fast: {leaked_skips}"
        )

    # 4. Verify all expected mirror parity tests individually passed with no conflicts/duplicates (F-4).
    conflicting_parity: list[str] = []
    duplicate_parity: list[str] = []
    parity_passed: set[str] = set()

    for method in sorted(expected_set):
        recs = parity_records.get(method, [])
        non_ok = [r for r in recs if r.outcome != "ok" or r.kind != "test"]
        if non_ok:
            conflicting_parity.extend(
                f"L{r.line_no}: {r.method} ({r.qualifier}) [{r.outcome}]"
                for r in non_ok
            )
            continue
        if len(recs) > 1:
            duplicate_parity.append(
                f"{method} (seen {len(recs)} times at lines {[r.line_no for r in recs]})"
            )
            continue
        if len(recs) == 1:
            parity_passed.add(method)

    # Also catch unexpected non-ok records on TestMirrorParity methods outside expected_set.
    for method, recs in sorted(parity_records.items()):
        if method not in expected_set:
            non_ok = [r for r in recs if r.outcome != "ok"]
            if non_ok:
                conflicting_parity.extend(
                    f"L{r.line_no}: {r.method} ({r.qualifier}) [{r.outcome}]"
                    for r in non_ok
                )

    if conflicting_parity:
        raise HygieneVerificationError(
            f"Conflicting non-passing mirror parity record(s): {conflicting_parity}"
        )
    if duplicate_parity:
        raise HygieneVerificationError(
            f"Duplicate mirror parity test record(s): {duplicate_parity}"
        )
    missing_parity = sorted(expected_set - parity_passed)
    if missing_parity:
        raise HygieneVerificationError(
            f"Mirror parity test(s) did not pass: {missing_parity}"
        )

    # Reject duplicate records for any test across the entire suite.
    duplicate_tests = [
        f"{mod}.{cls}.{meth} (lines {[r.line_no for r in recs]})"
        for (mod, cls, meth), recs in sorted(seen_test_keys.items())
        if len(recs) > 1
    ]
    if duplicate_tests:
        raise HygieneVerificationError(
            f"Duplicate test record(s) detected: {duplicate_tests}"
        )

    # 5. Reconcile parsed record counts against summary counts (prevents fabricated summaries).
    # Note: a test whose subTest calls skipTest() increments testsRun once (subtest_parent)
    # and result.skipped once per skipped subtest; run_tests.py computes
    # passed = testsRun - failures - errors - skipped.
    total_ran_records = (
        ok_test_count
        + xfail_test_count
        + (skipped_record_count - subtest_skipped_count)
        + subtest_parent_count
    )
    if skipped_record_count != summary.skipped:
        raise HygieneVerificationError(
            f"Parsed skipped test records ({skipped_record_count}) do not match "
            f"summary Skipped count ({summary.skipped})"
        )
    if total_ran_records != summary.ran:
        raise HygieneVerificationError(
            f"Parsed test records ({total_ran_records}) do not match summary "
            f"Ran count ({summary.ran})"
        )
    expected_passed = total_ran_records - skipped_record_count
    if expected_passed != summary.passed:
        raise HygieneVerificationError(
            f"Parsed passing test records ({expected_passed}) do not match summary "
            f"Passed count ({summary.passed})"
        )

    return VerificationResult(
        ran=summary.ran,
        passed=summary.passed,
        skipped=summary.skipped,
        parity_passed=len(parity_passed),
        parity_expected=len(expected_set),
    )


def main(argv: Optional[list[str]] = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 1:
        print(
            "Usage: python tools/verify_ci_fast_hygiene.py <fast-suite-log-path>",
            file=sys.stderr,
        )
        return 2

    log_path = pathlib.Path(args[0])
    try:
        log_text = log_path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        print(f"CI --fast hygiene verification failed: could not read {log_path}: {exc}", file=sys.stderr)
        return 1

    try:
        result = verify_fast_suite_log(log_text, require_unittest_footer=True)
    except HygieneVerificationError as exc:
        print(f"CI --fast hygiene verification failed: {exc}", file=sys.stderr)
        return 1

    print(result.format_message())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
