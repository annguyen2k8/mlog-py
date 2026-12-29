# ADR-006: Mindustry Compatibility Baseline and CI Verification Policy

- **Status**: Accepted *(Amended 2026-12-29 — Promoted to Mindustry `v160.9`)*
- **Date**: 2026-12-24 *(Amended 2026-12-29)*
- **Active Baseline**: Mindustry `v160.9` (`160c049424cf6f5e78b7876b3be70c1ae336b544`)
- **Prior Baseline**: Mindustry `v160.7` (`17012d61d9e4c3cbd9820d87e81c24495486ac53`)
- **Related Milestones**: AK (`PARTIAL COMPATIBILITY`), AL (`VERIFIED WITH LIMITATIONS`), AM (`DISCOVERY FIX VERIFIED — CI POLICY PENDING`), AN (CI Option B implementation)

## Context

`mlog-py` targets Mindustry v8 vanilla mlog semantics, with `v160.7` established as the default baseline across compiler comments, content extraction (`MIND_VERSION = "v160.7"` in `mlog/extract_content.py` / `src/extract_content.py`, generating `MINDUSTRY_VERSION = 'v160.7'` in `mlog/content/data.py` / `src/content/data.py`), ADRs 0001–0005, and JVM regression tests.

Upstream released Mindustry `v160.8` (`19a0f40d44514f4802a8b79770456e7e32e34da0`) and `v160.9` (`160c049424cf6f5e78b7876b3be70c1ae336b544`). Milestones AK and AL audited and experimentally verified `v160.9`:

- **Zero diffs** in `LStatements.java`, `LExecutor.java`, `LAssembler.java`, `LogicIO.java`, `LAccess.java`, `LVar.java`, `GlobalVars.java`, `LogicIDs.java`, or `core/assets/logicids.dat` (`SHA-256 0176ec62384a3e8448e0857110343ecb27f8cc151c0629477311c95b52c2b22f`).
- All 9 Arc JARs under `v160.9`'s `archash=2f367c89060e89f743982012fba27c932736b050` have byte-identical SHA-1 hashes to `v160.7`'s `7445105cd2`; only `at.yawk.lz4:lz4-java` changed (`1.10.2` → `1.12.0`).
- All 727 JVM tests passed on both `v160.7` and isolated `v160.9`.
- Two upstream behavioral changes exist between `v160.7` and `v160.9`:
  1. **`UnitAssembler.@config` semantic change** (commit `6ffe17b96`, PR `#12869`): `UnitAssembler.UnitAssemblerBuild.senseObject(LAccess.config)` returns `null` on `v160.7`/`v160.8`, but returns the active target `UnitType` on `v160.9` (`vanquish`/`quell`/`tecta` at tier 0; `conquer`/`disrupt`/`collaris` at tier 1).
  2. **Binary `LogicBlock` link-name cap** (commit `56fa103d0`): `maxLinkNameLength = 64` enforces UTF-8 byte length `<= 64` inside compressed binary `LogicBlock.readCompressed` and `pointConfig` deserialization (silently dropping longer names while keeping valid links). Plain-text `LAssembler.read` accepts 65-character link identifiers on both versions.

Before Milestone AN, `.github/workflows/ci.yml` executed only the pure-Python `--fast` matrix (`3.9`–`3.14`), leaving real JVM verification dependent on local maintainer runs.

## Decision

1. **Keep Mindustry `v160.7` as the default compatibility baseline.**
   - Do not change `MIND_VERSION` / `MINDUSTRY_VERSION`, default test expectations, or `../Mindustry` without meeting the promotion criteria below and receiving explicit maintainer approval.
2. **Require automated `v160.7` JVM CI coverage (Option B).**
   - Preserve the existing 6-job pure-Python `--fast` matrix (`3.9` on `ubuntu-22.04`; `3.10`–`3.14` on `ubuntu-latest`) unchanged.
   - Add **one** independent `jvm-v160-7` job in `.github/workflows/ci.yml` using Python `3.13`, Temurin JDK `21`, exact commit `17012d61d9e4c3cbd9820d87e81c24495486ac53` (`archash=7445105cd2`, `lz4-java:1.10.2`), and `python run_tests.py --jvm`.
   - Enforce that the job runs `> 0` JVM tests with `0` skips and fails loudly on genuine regressions or discovery mismatches.
3. **Run Mindustry `v160.9` as a separate, experimental, non-blocking workflow.**
   - Maintain `.github/workflows/mindustry-v160-9.yml` pinned to `160c049424cf6f5e78b7876b3be70c1ae336b544` (`archash=2f367c89060e89f743982012fba27c932736b050`, `lz4-java:1.12.0`), running with `MLOG_MINDUSTRY_VERSION=v160.9` and asserting the repository constant `MINDUSTRY_VERSION` remains `'v160.7'`.
   - Trigger on `workflow_dispatch` and weekly `schedule` (`0 6 * * 1`, Monday 06:00 UTC) only — never on `push` or `pull_request` — so it never blocks merges or duplicates the Python matrix.
   - Do **not** set `continue-on-error: true` on the standalone workflow so genuine `v160.9` failures fail loudly in the workflow's own status with preserved logs and summaries rather than silently reporting green.
4. **Isolate runtime caches strictly per exact Mindustry revision.**
   - Use exact cache keys containing Mindustry commit SHA, `archash`, and `lz4-java` version, with **no `restore-keys`**, preventing cross-version mixing between `v160.7` and `v160.9`.
   - Use a two-tier cache: a lean `~24 MB` runtime cache (`core/build/classes/java/main` `20M` + `com.github.Anuken.Arc` `3.9M` + `at.yawk.lz4/lz4-java` `~1M`) used on every warm run, and a separate Gradle home cache (`~800 MB`) restored only on runtime cache misses.
5. **Document version-specific and out-of-scope semantics explicitly.**
   - `UnitAssembler.@config` divergence is tested explicitly via `tests/test_milestone_al_jvm.py` gated on `MLOG_MINDUSTRY_VERSION` (default `"v160.7"`). `mlog-py` does not constant-fold `sensor(..., @config)`, so compiler/optimizer code remains version-neutral.
   - Binary compressed `LogicBlock` schematic/clipboard serialization (`maxLinkNameLength = 64` UTF-8 bytes) remains **outside** `mlog-py`'s vanilla plain-text mlog compatibility scope.

## Promotion Criteria for a Future Default Baseline Change (`v160.7` → `v160.9` or newer)

A future baseline promotion requires **all** of the following:

1. Explicit maintainer approval.
2. At least one green remote run of the experimental target workflow (all JVM tests passing, `0` skips).
3. Updated differential tests for every documented runtime semantic change (e.g., flipping `tests/test_milestone_al_jvm.py` default only together with baseline promotion).
4. Re-extraction via `python -m mlog.extract_content` (never hand-editing `data.py`), updating `MIND_VERSION` in both `mlog/extract_content.py` and `src/extract_content.py`, syncing mirrors, and updating docstrings/README/ADR references.
5. Consideration of downstream callers keying on `mlog.content.MINDUSTRY_VERSION` (content caches in `content_cache.py` automatically invalidate on version change).

## CI Cost and Maintenance Trade-Offs

- **Single-Python JVM job vs cross-matrix**: Running JVM tests on one Python version (`3.13`) avoids multiplying identical Java bytecode runs by 6x while `test-matrix` continues verifying Python `3.9`–`3.14` compatibility.
- **Two-tier caching**: Warm pushes restore `~24 MB` instead of `~800 MB` and skip `:core:compileJava` completely. `jvm-v160-7` runs in parallel with the `~1m28s` Python matrix, keeping wall-clock CI latency minimal while cold builds occur only when the pinned Mindustry revision or cache changes.
- **Weekly/manual `v160.9` workflow**: Zero CI cost on routine PRs/pushes while retaining reproducible drift detection and actionable log artifacts (`retention-days: 14`).
- **Expected trade-off**: Cold `:core:compileJava` runs on GitHub `ubuntu-latest` x64 have not yet been timed remotely (local Termux ARM64 cold build was `11m 35s`); `timeout-minutes: 30` guards against stalled downloads.

## Consequences

- Regressions against the default `v160.7` Mindustry engine are caught automatically in CI on every push/PR to `main`, with silent JVM skipping prohibited.
- `v160.9` verification remains reproducible, isolated, non-blocking, and honest about failures.
- Future Mindustry upgrades follow an explicit, auditable promotion checklist instead of silent version drift.
- Known pure-Python `--fast` skips outside `JVM_TEST_MODULES` (9 Mindustry-dependent tests + 1 optional `pyright` test) remain tracked separately for a future skip-hygiene change.

## Verification Evidence

Historical milestone reports (`MILESTONE_AK`–`MILESTONE_AN`) were removed from the active `docs/` tree after `v0.11.0` and remain preserved in Git history at tag `v0.11.0` (`e65aac6`):

- Milestone AK audit: `docs/MILESTONE_AK_MINDUSTRY_160_9_COMPATIBILITY.md` (at tag `v0.11.0`)
- Milestone AL JVM verification: `docs/MILESTONE_AL_MINDUSTRY_160_9_VERIFICATION.md` (at tag `v0.11.0`)
- Milestone AM discovery fix & policy: `docs/MILESTONE_AM_BASELINE_POLICY.md` (at tag `v0.11.0`)
- Milestone AN CI implementation: `docs/MILESTONE_AN_CI_IMPLEMENTATION.md` (at tag `v0.11.0`)

## Addendum — Promotion to Mindustry `v160.9` (2026-12-29)

All 5 promotion criteria above were satisfied and approved by the maintainer ("always keep support updated for the latest Mindustry version"):

1. **Maintainer approval**: Explicit instruction on 2026-12-29 to keep `mlog-py` updated to the latest stable Mindustry release (`v160.9`, `160c049424cf6f5e78b7876b3be70c1ae336b544`).
2. **Remote `v160.9` verification**: Green remote run of `mindustry-v160-9.yml` (`51799144754`, 0 skips, 100% pass).
3. **Differential test update**: `tests/test_milestone_al_jvm.py` defaults to `v160.9` and auto-detects the discovered Mindustry checkout git tag when `MLOG_MINDUSTRY_VERSION` is unset (preserving clean local execution against `v160.7` checkouts).
4. **Official content re-extraction**: Ran `python3 -m mlog.extract_content` directly against an isolated clone of `Anuken/Mindustry@v160.9` (`160c049424cf6f5e78b7876b3be70c1ae336b544`), confirming zero content/logic-ID drift (`MINDUSTRY_VERSION = 'v160.9'`).
5. **CI & drift monitoring**: Promoted `.github/workflows/ci.yml` to `jvm-v160-9` (`archash=2f367c89060e89f743982012fba27c932736b050`, `lz4-java:1.12.0`), added non-fatal 64-byte UTF-8 LogicBlock link-name warnings in `mlog/validator.py`, and replaced `mindustry-v160-9.yml` with `.github/workflows/mindustry-upstream-latest.yml` to automatically detect future upstream releases.
