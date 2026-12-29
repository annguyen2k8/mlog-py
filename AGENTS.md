# mlog-py agent instructions

Shared entry point for AI agents working in this repository. Both Antigravity
(`agy`) and OpenCode V2 load this file automatically. Keep it short; details
belong in the linked memory files.

## Read before working

1. `.agents/memory/context.md` - stable project context and invariants.
2. `.agents/memory/handoff.md` - current task state and next actions.
3. `docs/adr/README.md` - durable technical decisions. Read any ADR that
   touches the area you will change.
4. `docs/ROADMAP.md` - planned milestones and non-goals from `v0.13.0` to `v1.0.0`.
5. `SKILL.md` - deep compiler/decompiler manual. Read the relevant section
   before changing compiler or decompiler behavior.

Do not rely on a previous agent's chat history. If the handoff is stale or
contradicts the code, verify against the code and update the handoff.

## Working rules

- Inspect the existing implementation, tests, and docs before changing
  behavior.
- Treat `src/metadata.py` and `src/mlog_registry.py` as the single source of
  truth for opcode, property, and signature metadata. Do not hardcode token
  maps.
- Preserve the zero-guessing decompiler contract. If semantic equivalence
  cannot be proven, fall back to `UnstructuredNode` with preserved raw
  instructions.
- Add a focused regression test for every bug fix.
- Run `python run_tests.py --fast` while iterating. Before finishing, run
  `python run_tests.py --all` (or record why the JVM tier was unavailable).
- Work directly via verified milestones and commits on `main`; do not open
  GitHub Pull Requests unless explicitly requested. Committing and pushing to
  `origin/main` is permitted after all required checks (`ruff`, `isort`,
  `--fast`, `--jvm`, or applicable doc checks) pass cleanly.
- Keep `README.md` concise and beginner-friendly; do not clutter it with
  internal roadmap or planning links.
- Do not hand-edit generated files. Regenerate `mlog.pyi` and `src/mlog.pyi`
  with `python -m mlog.metadata` when metadata changes.
- Preserve user work and existing configuration. Do not delete unfamiliar
  files without investigating them first.
- Never store secrets, tokens, credentials, or personal data in memory files.

## Subagent delegation

Break large milestones (bulk typing cleanups, module splits, test suites,
multi-area audits) into small, well-scoped subagent tasks when work divides
cleanly:

- **Match task to subagent model**:
  - Use **`Gemini Helium (Medium)`** for fast, bounded, mechanical, or
    read-only work (targeted codebase exploration, file-level PEP 604
    rewrites, doc/link checks, straightforward regression-test drafting).
  - Use **`Gemini Helium (High)`** for heavier scoped subagent work
    (multi-file module splits, tricky typing/mypy fixes, complex unit or
    round-trip test suites, deep read-only audits).
  - Keep architecture design, ADRs, compiler/decompiler/optimizer semantics,
    final integration, and release steps on the primary orchestrator.
- **Prevent write collisions**: Parallelize read-only subagents freely, but
  never run two write-capable subagents in the same working tree. For
  parallel edits, assign strictly disjoint files or isolated workspaces
  (`branch`/`share` or dedicated Git worktrees) and integrate sequentially.
- **Keep generated and mirrored files centralized**: Subagents should edit
  canonical `mlog/` sources (and tests) only; regenerate `.pyi` stubs
  (`python -m mlog.metadata`) and sync `src/` mirrors centrally on the
  primary agent after integration.
- **Give concrete briefs**: Every subagent prompt must specify exact target
  files, invariants to preserve (`optimize=False`, zero-guessing decompiler,
  SSOT metadata), out-of-scope files, and the required verification command.
- **Verify centrally before committing**: Always inspect subagent diffs on
  the primary agent and run the full required verification suite (`ruff`,
  `isort`, `mypy` when gated, `python run_tests.py --fast` and `--jvm`)
  before committing or pushing.

## Memory protocol

The shared memory is plain Markdown on the filesystem. Both agents read and
write the same files; there is no MCP server and no database.

- Read `.agents/memory/context.md` and `.agents/memory/handoff.md` before
  planning.
- Update `.agents/memory/handoff.md` at meaningful checkpoints: after
  investigation, before handing work to another agent, and before ending a
  session. Replace stale status instead of appending an endless log.
- Record durable architecture, semantics, or workflow choices as a new ADR in
  `docs/adr/` and add it to `docs/adr/README.md`. Keep long rationale out of
  the handoff.
- Keep `.agents/memory/context.md` stable. Update it only when project-wide
  facts, commands, or invariants change.
- Do not run two agents in the same working tree at the same time. There is no
  file locking; the last writer wins.
- A handoff must be self-contained: goal, status, changed files, tests,
  blockers, and exact next actions. Never write "see previous chat".

## Handoff format

Use the structure in `.agents/memory/handoff.md`. Required fields:

- `Updated`: date in `YYYY-MM-DD` form.
- `Agent`: tool and model, for example `OpenCode / model-id`.
- `Status`: `in-progress`, `blocked`, `ready-for-review`, or `done`.
- `Goal`: one or two sentences describing the task.
- `Done`: completed work and changed files.
- `Next`: ordered, concrete actions for the next agent.
- `Blocked`: blockers, or `none`.
- `Verification`: commands run and their results.

## Commands

```bash
python run_tests.py --fast   # pure-Python tiers
python run_tests.py --jvm    # real Mindustry v160.9 engine
python run_tests.py --all    # full suite
python -m mlog.metadata      # regenerate mlog.pyi and src/mlog.pyi
```
