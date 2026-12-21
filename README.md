# `kynes`™ — Deterministic AIDLC Ledger, Gatekeeper & Context CLI

`kynes` keeps AI-assisted software development **structured, deterministic, and token-efficient** without getting in the developer's way:

- **One `.kynes/` folder per repo (gitignored):** Isolates multiple workflows cleanly under `.kynes/workflows/<workflow>/`.
- **2-Phase Default (`plan` → `build`):** Starts minimal; expand anytime via `pipeline.yml`.
- **Zero Git-Ceremony Overhead:** No manual `add`, `commit`, or `push`. Every phase/step entry and exit auto-snapshots your deliverables and working memory.
- **Deterministic Entry & Exit Gates:** Verifies prerequisite files in `inputs/` on entry and runs validation scripts on exit.
- **Human-in-the-Loop Phase Guard:** `phase approve` requires interactive `[y/N]` terminal confirmation—AI agents calling `--json` cannot self-approve.
- **Token-Scoped Context:** `kynes next --json` serves *only* the active phase/step instructions, step `agents`/`skills` paths, required files, sealed `handoff.json`, and working memory.

---

## Quick Start

```bash
kynes init auth-feature       # Start a new workflow (default: plan -> build)
kynes status                  # Check current phase, step, and missing prerequisites
kynes next                    # See what to do next (use --json for AI agents)
kynes step exit design        # Complete the active step (runs exit gate + auto-checkpoint)
kynes phase approve           # Verify phase exit gate, confirm [y/N], advance to 'build'
```

See [SETUP.md](SETUP.md) for installation and setup instructions.

---

## Command Reference: Which Command Does What?

### Core Workflow & Inspection Commands
| Command | What Task It Does |
|---|---|
| `kynes init <workflow>` | Creates a new isolated workflow in `.kynes/workflows/<workflow>/` with `pipeline.yml` (`plan` → `build`), `agents/`, `skills/`, and `inputs/` (use `--docs-dir <path>` to place deliverables/inputs elsewhere). |
| `kynes status` | Shows overall progress across all phases, plus step-level status, missing prerequisites, and pending gate checks for the active phase. |
| `kynes next` | Tells you the next action or blocker. With `--json`, gives AI agents only the current phase/step context and memory. |
| `kynes diff` | Shows file and working-memory changes in the active phase since the last checkpoint. |
| `kynes diff --pipeline` | Shows changes made to `pipeline.yml` (phases, steps, instructions, or gates). |
| `kynes history [<id>]` | Shows auto-checkpoints and gate-script verdicts **newest first** with a `git`-style pager (supports `-n`, `--offset`, `--all`). |
| `kynes audit` | Lists past `kynes` CLI commands **newest first** with a `git`-style pager (supports `-n`, `--offset`, `--all`). |
| `kynes rollback <id>` | Safely rewinds deliverables, state, and working memory back to checkpoint `<id>` (never overwrites your `pipeline.yml`). |

---

### Phase Commands (`kynes phase ...`)
| Command | What Task It Does |
|---|---|
| `kynes phase list` | Lists all phases in `pipeline.yml` with their completion status and `stale` indicator. |
| `kynes phase inspect [<name>]` | Shows details, deliverables, gate status, and `handoff.json` info for a phase. |
| `kynes phase approve` | Runs the current phase's exit gate, asks **`[y/N]`** in terminal, seals `handoff.json`, and advances to the next phase. |
| `kynes phase switch <name>` | Jumps back to an earlier (or already-started) phase to revise it; downstream phases are marked `stale`. |

---

### Step Commands (`kynes step ...`)
| Command | What Task It Does |
|---|---|
| `kynes step list` | Lists all steps in the active (or specified) phase and their current statuses. |
| `kynes step inspect <id>` | Shows step details, `agents`, `skills`, `required_files`, `scripts`, and review notes. |
| `kynes step enter <id>` | Explicitly enters a step (runs `entry_gate` + `scripts`). *Optional*—`step exit` auto-runs entry if skipped. |
| `kynes step exit <id>` | Completes a step (runs `exit_gate` + `scripts` and saves an auto-checkpoint). |
| `kynes step skip <id>` | Marks an optional step as skipped. |
| `kynes step note <id> -m "..."` | Attaches a review note or instruction to a step (visible in `step inspect` and `next --json`). |

---

### Pipeline Commands (`kynes pipeline ...`)
| Command | What Task It Does |
|---|---|
| `kynes pipeline list` | Lists all valid workflows inside `.kynes/workflows/` (ignores folders without a valid `pipeline.yml`). |
| `kynes pipeline use <workflow>` | Validates and switches `.kynes/CURRENT` to another workflow (great for resuming copied workflows). |
| `kynes pipeline validate` | Validates `pipeline.yml` schema types, paths, and unknown-key warnings with actionable suggestions. |
| `kynes pipeline apply` | Validates and applies edits made to `pipeline.yml` using `--strategy reset\|revert\|overlap\|refresh` (defaults to `revert` interactively). |

---

## AI Agent Usage (`--json` & Exit Codes)

Pass `--json` to any command for structured machine-readable output:

```bash
kynes next --json
```

| Exit Code | Meaning |
|---|---|
| `0` | Success (`{"ok": true, ...}`) |
| `1` | Validation, schema, or script failure |
| `2` | `GATE_BLOCKED` — missing prerequisite, failed gate, or `[y/N]` human confirmation required |
| `3` | `PIPELINE_CHANGED` — `pipeline.yml` was modified on disk; run `kynes pipeline apply` |
| `4` | `NOT_FOUND` / `ALREADY_EXISTS` — uninitialized `.kynes/`, unknown workflow, or invalid ID |

---

## License, Trademarks & Governance
- [LICENSE](LICENSE) — MIT License (`Copyright (c) 2026 Maitrey Bhute`)
- [TRADEMARK.md](TRADEMARK.md) — Brand & fork naming rules for `kynes`
- [SECURITY.md](SECURITY.md) — Vulnerability reporting policy
- [CONTRIBUTING.md](CONTRIBUTING.md) — Architecture, DCO 1.1 sign-off, and test instructions
