# Milestone AN — Implement Mindustry CI Option B

- **Date**: 2026-12-24
- **Repository**: `/data/data/com.termux/files/home/mlog-project/mlog-py` (`HEAD == origin/main == 139557110b96a002f765162768c19963ac8ad685`, tag `v0.10.0`)
- **Default Baseline (Unchanged)**: Mindustry `v160.7` (`17012d61d9e4c3cbd9820d87e81c24495486ac53`, `archash=7445105cd2`, `lz4-java:1.10.2`)
- **Experimental Target (Isolated)**: Mindustry `v160.9` (`160c049424cf6f5e78b7876b3be70c1ae336b544`, `archash=2f367c89060e89f743982012fba27c932736b050`, `lz4-java:1.12.0`)
- **ADR**: [`docs/adr/0006-mindustry-baseline-policy.md`](../../adr/0006-mindustry-baseline-policy.md)
- **Prior Report**: [`docs/MILESTONE_AM_BASELINE_POLICY.md`](MILESTONE_AM_BASELINE_POLICY.md) (`DISCOVERY FIX VERIFIED — CI POLICY PENDING`)
- **Final Verdict**: **`PARTIAL — REMOTE CI PENDING`**

---

## 1. Executive Summary

Milestone AN implements the approved **Option B** CI strategy from Milestone AM while keeping Mindustry `v160.7` as the default semantic baseline and preserving all existing Python matrix jobs and AK/AL/AM working tree changes.

- **Preserved**: All 6 existing pure-Python `--fast` matrix jobs (`3.9` on `ubuntu-22.04`; `3.10`–`3.14` on `ubuntu-latest`) in [`.github/workflows/ci.yml`](../../../.github/workflows/ci.yml) remain byte-for-byte intact.
- **Added (required baseline JVM coverage)**: One independent `jvm-v160-7` job in [`.github/workflows/ci.yml`](../../../.github/workflows/ci.yml) running Python `3.13`, Temurin JDK `21`, exact commit `17012d61d9e4c3cbd9820d87e81c24495486ac53`, and `python run_tests.py --jvm` with strict `Ran > 0` / `Skipped == 0` enforcement.
- **Added (experimental, non-blocking)**: Separate workflow [`.github/workflows/mindustry-v160-9.yml`](../../../.github/workflows/mindustry-v160-9.yml) pinned to `160c049424cf6f5e78b7876b3be70c1ae336b544` (`archash=2f367c89060e89f743982012fba27c932736b050`, `lz4-java:1.12.0`), triggered only on `workflow_dispatch` and weekly Monday `schedule` (`0 6 * * 1`), with `MLOG_MINDUSTRY_VERSION=v160.9` and an assertion that `mlog.content.MINDUSTRY_VERSION` remains `'v160.7'`.
- **Documented**: Created [`docs/adr/0006-mindustry-baseline-policy.md`](../../adr/0006-mindustry-baseline-policy.md) and indexed it in [`docs/adr/README.md`](../../adr/README.md).
- **Remote CI status**: **Pending.** Because Milestone AN forbids staging, committing, or pushing, the updated workflows have not yet executed on GitHub Actions. (The latest remote `ci.yml` run on unmodified `main` / `1395571` succeeded in `1m28s`.)

---

## 2. CI Job & Workflow Design

### A. `.github/workflows/ci.yml`

- **Triggers**: `push` (`main`), `pull_request` (`main`), `workflow_dispatch` (unchanged).
- **Permissions**: top-level `contents: read` (minimal, unchanged).
- **Job `test-matrix`** (unchanged, lines 14–99):
  - `3.9@ubuntu-22.04`, `3.10@ubuntu-latest`, `3.11@ubuntu-latest`, `3.12@ubuntu-latest`, `3.13@ubuntu-latest`, `3.14@ubuntu-latest`
  - `fail-fast: false`; `pip install -r requirements-dev.txt` → `python run_tests.py --fast` → wheel/sdist clean-install smoke test.
- **Job `jvm-v160-7`** (independent — no `needs:`, runs in parallel with `test-matrix`, `timeout-minutes: 30`):
  - Pins `MINDUSTRY_TAG=v160.7`, `MINDUSTRY_SHA=17012d61d9e4c3cbd9820d87e81c24495486ac53`, `EXPECTED_ARCHASH=7445105cd2`, `EXPECTED_LZ4_VERSION=1.10.2`, `MLOG_MINDUSTRY_VERSION=v160.7`.
  - Shallow-clones Mindustry into `${{ runner.temp }}/mindustry-v160.7` (outside `$GITHUB_WORKSPACE`), verifies exact `HEAD == MINDUSTRY_SHA`, `archash=$EXPECTED_ARCHASH` in `gradle.properties`, `at.yawk.lz4:lz4-java:$EXPECTED_LZ4_VERSION` in `build.gradle`, and non-empty `core/assets/logicids.dat`.
  - Uses a **two-tier isolated cache** keyed strictly on exact SHA + `archash` + `lz4-java` version (no `restore-keys`):
    1. **Runtime cache** (`~24 MB`): `core/build/classes/java/main` (`20M`), `com.github.Anuken.Arc` (`3.9M`), `at.yawk.lz4/lz4-java` (`1.1M`). Restored on every run; verified via `check-runtime` (`Vars.class`, `arc-core/$EXPECTED_ARCHASH`, `lz4-java/$EXPECTED_LZ4_VERSION`).
    2. **Gradle build cache** (`cold-build only`, gated on `steps.check-runtime.outputs.ready != 'true'`): `${{ env.GRADLE_USER_HOME }}/caches` and `${{ env.GRADLE_USER_HOME }}/wrapper`. Skipped completely on warm runs.
  - Compiles `:core:compileJava --no-daemon` (with all 12 `--add-opens` flags from `gradle.properties` and `-Xms256m -Xmx4096m`) only when runtime artifacts are missing.
  - Runs `python tools/build_harness.py -o "$MINDUSTRY_HARNESS_BUILD" --test` and verifies `mlog.content.MINDUSTRY_VERSION == 'v160.7'` plus exact isolated discovery paths (using the Milestone AM cache-root `ARC_JARS_PATH` fix).
  - Runs `python run_tests.py --jvm` with `tee` logging, parses `Ran | Passed | Skipped | Failures | Errors`, and **fails loudly** if exit code `!= 0`, summary is unparseable, `Ran == 0`, `Skipped > 0`, or `Failures/Errors > 0`.
  - Writes `$GITHUB_STEP_SUMMARY` (`if: always()`) and uploads `jvm-v160-7.log` on failure (`retention-days: 7`).

### B. `.github/workflows/mindustry-v160-9.yml`

- **Triggers**: `workflow_dispatch` and weekly `schedule` (`cron: "0 6 * * 1"`, Monday 06:00 UTC) — **never** on `push` or `pull_request`.
- **Permissions**: top-level `contents: read` (minimal).
- **Concurrency**: `group: mindustry-v160-9-verify`, `cancel-in-progress: false`.
- **Job `jvm-v160-9`** (single Python `3.13`, Temurin JDK `21`, `timeout-minutes: 30`; **no** second Python matrix):
  - Pins `MINDUSTRY_TAG=v160.9`, `MINDUSTRY_SHA=160c049424cf6f5e78b7876b3be70c1ae336b544`, `EXPECTED_ARCHASH=2f367c89060e89f743982012fba27c932736b050`, `EXPECTED_LZ4_VERSION=1.12.0`, `MLOG_MINDUSTRY_VERSION=v160.9`.
  - Explicitly asserts `mlog.content.MINDUSTRY_VERSION == 'v160.7'` so the workflow proves repository baseline constants were not modified.
  - Uses isolated `${{ runner.temp }}/*-v160.9` directories and separate exact `mindustry-v160.9-*` cache keys (no `restore-keys`), plus asserts no `7445105cd2` JAR appears in `discover().arc_entries`.
  - Runs the full `python run_tests.py --jvm` suite with `Ran > 0` / `Skipped == 0` enforcement.
  - **Honest non-blocking design**: Does **not** set `continue-on-error: true`. Because the workflow is separate from `ci.yml` and not triggered on push/PR, it never blocks merges while genuine `v160.9` failures accurately turn the experimental workflow run red instead of silently passing.
  - Publishes `$GITHUB_STEP_SUMMARY` (`if: always()`, noting `UnitAssembler.@config` and out-of-scope binary `LogicBlock` delta) and uploads `jvm-v160-9.log` (`if: always()`, `retention-days: 14`).

### Action Versions Matched to Repository Conventions

- Existing repo: `actions/checkout@v7`, `actions/setup-python@v7`, `actions/upload-artifact@v7`, `actions/download-artifact@v8`.
- Added (verified via `git ls-remote --tags` against GitHub): `actions/setup-java@v6`, `actions/cache@v6`.

---

## 3. Caching Behavior & Estimated CI Cost

### Measured Local Artifact Sizes

| Artifact | Measured Size | Cached In |
| --- | ---: | --- |
| `core/build/classes/java/main` (`v160.7` / `v160.9`) | `20M` each | Runtime cache (every run) |
| `com.github.Anuken.Arc` (`7445105cd2` / `2f367c89060e89f743982012fba27c932736b050`) | `3.9M` each | Runtime cache (every run) |
| `at.yawk.lz4/lz4-java` (`1.10.2` / `1.12.0`) | `1.1M` / `958K` | Runtime cache (every run) |
| Isolated `gradle-home-v160.9/caches` (`:core:compileJava`) | `527M` | Gradle home cache (cold build only) |
| `~/.gradle/wrapper` | `267M` | Gradle home cache (cold build only) |

*(Note: `~/.gradle/caches` on the local dev machine is `2.2G` because it contains unrelated projects/tasks; an isolated `:core:compileJava` cache is `527M`.)*

### Estimated GitHub Actions Runner Cost

- **Existing `test-matrix` (6 jobs)**: measured remotely in run `5156800...` (`1395571`, `main`): **`1m28s`** wall-clock (~4–6 billable minutes across 6 parallel jobs).
- **`jvm-v160-7` (warm runtime cache)**: `~24 MB` restore + harness build + `python run_tests.py --jvm` (`43.44s` locally on Termux; est. ~1–2 min total on `ubuntu-latest` x64). Runs in parallel with `test-matrix` (~0s added wall-clock latency; +1–2 billable minutes/push).
- **`jvm-v160-7` (cold build on cache miss)**: downloads/compiles Mindustry `:core:compileJava` once per pinned SHA (`timeout-minutes: 30`; local Termux ARM64 cold build was `11m 35s`, expected faster on GitHub x64 but unmeasured remotely).
- **`jvm-v160-9` (`mindustry-v160-9.yml`)**: **0 minutes on PRs/pushes**; runs only on manual dispatch or once per week (Monday 06:00 UTC).

---

## 4. Local Validation Results

| Check | Result | Details |
| --- | --- | --- |
| YAML parse (`ruby -ryaml`) on both workflows | **PASS** | Valid YAML; exact triggers, `permissions: contents: read`, concurrency, and job keys verified |
| `bash -n` on every `run:` step in both workflows | **PASS** | Zero shell syntax errors |
| Embedded Python `ci.yml` / `mindustry-v160-9.yml` discovery checks | **PASS** | `MINDUSTRY_VERSION == 'v160.7'`; `v160.7`: 9 Arc JARs (`7445105cd2`); `v160.9`: 9 Arc JARs (`2f367c89060e89f743982012fba27c932736b050`, no `7445105cd2`) |
| `grep` assertions on real `../Mindustry` & `<scratch>/mindustry-v160.9` | **PASS** | Exact `archash`, `lz4-java`, `logicids.dat`, `Vars.class`, Arc & lz4 cache dirs confirmed |
| Summary parser positive/negative check | **PASS** | Matches `Completed in ... \| Ran: ... \| Skipped: ...` and detects non-zero skips |
| `python -m unittest tests/test_harness_classpath.py` | **PASS** | **26/26** passed (`0` skip/fail/err) |
| `git diff --check` | **PASS** | No whitespace errors |
| Python matrix preservation check | **PASS** | Diff on `.github/workflows/ci.yml` is strictly additive (`+177/-0` lines); all 6 Python jobs untouched |

### Remote CI Status

- **New AN workflow changes**: **PENDING** (not committed or pushed per Milestone AN strict boundaries).
- **Latest existing remote `ci.yml` run on `origin/main` (`1395571`, pre-AN)**: `success` in `1m28s` (observed read-only via `gh run list`).

---

## 5. Exact Changed Files

- **Modified in AN**:
  - [`.github/workflows/ci.yml`](../../../.github/workflows/ci.yml) (`+177/-0`: appended independent `jvm-v160-7` job; 6-job `test-matrix` untouched)
  - [`docs/adr/README.md`](../../adr/README.md) (added ADR-006 row)
  - [`docs/HANDOFF.md`](../../HANDOFF.md), [`.agents/memory/handoff.md`](../../../.agents/memory/handoff.md)
- **Created in AN**:
  - [`.github/workflows/mindustry-v160-9.yml`](../../../.github/workflows/mindustry-v160-9.yml)
  - [`docs/adr/0006-mindustry-baseline-policy.md`](../../adr/0006-mindustry-baseline-policy.md)
  - [`docs/MILESTONE_AN_CI_IMPLEMENTATION.md`](MILESTONE_AN_CI_IMPLEMENTATION.md)
- **Preserved pre-existing AK/AL/AM changes**:
  - Modified: `mlog/mindustry_discovery.py`, `src/mindustry_discovery.py`, `tests/test_harness_classpath.py`, `tools/harness/MindustryHarness.java`, `run_tests.py`
  - Untracked: `docs/MILESTONE_AK_MINDUSTRY_160_9_COMPATIBILITY.md`, `docs/MILESTONE_AL_MINDUSTRY_160_9_VERIFICATION.md`, `docs/MILESTONE_AM_BASELINE_POLICY.md`, `tests/test_milestone_al_jvm.py`
- **Unmodified**: `AGENTS.md`, `../Mindustry`, `MINDUSTRY_VERSION` constants (`mlog/extract_content.py`, `mlog/content/data.py`, `src/` mirrors), compiler/parser/emitter/optimizer/validator/decompiler/metadata/stubs.

---

## 6. Remaining Limitations

1. **Remote execution pending**: Neither `jvm-v160-7` nor `mindustry-v160-9.yml` has executed on GitHub Actions yet; cold-build duration on `ubuntu-latest` x64 and cache save/restore behavior remain unverified remotely.
2. **Action tag behavior unexercised remotely**: `actions/setup-java@v6` and `actions/cache@v6` were confirmed as published tags via `git ls-remote`, not yet executed in a live GitHub Actions run.
3. **Pure-Python `--fast` skips unchanged**: The 9 Mindustry-dependent tests outside `JVM_TEST_MODULES` (plus 1 optional `pyright` test) still skip inside `test-matrix`; moving them to `JVM_TEST_MODULES` is deferred to keep AN focused.
4. **Pre-existing timing-sensitive test**: `test_linear_scaling_and_memory` remains single-sample (`3.5x` bound retained per AM).
5. **Working tree remains uncommitted/unpushed** per strict boundaries.

---

## 7. Next Milestone Recommendation

**Milestone AO — Commit AK–AN & Verify Remote Option B CI** (only upon explicit approval):

1. Stage and commit AK/AL/AM/AN in clean scoped commits (discovery fix + tests, harness + `test_milestone_al_jvm`, CI Option B workflows, ADR-006 + milestone docs).
2. Push to `origin/main` and verify:
   - All 6 `test-matrix` jobs pass.
   - `jvm-v160-7` cold build succeeds, caches populate cleanly, and all `727/727` JVM tests pass with `0` skips.
   - Dispatch `mindustry-v160-9.yml` manually (`gh workflow run mindustry-v160-9.yml`) and verify all `727/727` JVM tests pass with `0` skips and `MINDUSTRY_VERSION == 'v160.7'`.
3. Trigger one warm re-run to confirm `runtime-cache` hit skips both Gradle cache restore and `:core:compileJava`.
4. Optionally follow up with `--fast` skip hygiene (moving the 9 Mindustry-dependent tests into `JVM_TEST_MODULES`).

---

## 8. Final Verdict

### Verdict: **`PARTIAL — REMOTE CI PENDING`**

All Option B workflows, caching isolation, ADR-006, and documentation are implemented and locally validated (YAML syntax, `bash -n`, real `v160.7`/`v160.9` discovery and dependency assertions, summary parser checks, `26/26` discovery unit tests, `git diff --check`). Remote GitHub Actions execution remains pending because committing and pushing were explicitly disallowed in Milestone AN.
