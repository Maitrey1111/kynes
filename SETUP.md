# Setting Up `kynes`

A quick, step-by-step guide to installing and using **`kynes`** in any project.

---

## 1. Prerequisites
- **Python 3.10 or newer** (`python --version`)
- **Terminal access** (PowerShell, Bash, Zsh, etc.)

---

## 2. Install

From the repository root:

```bash
pip install -e .
```

Verify installation:

```bash
kynes --version
```

*(Or run directly without global install: `python -m kynes --help`.)*

---

## 3. Your First Workflow (60-Second Quick Start)

### Step 1 — Initialize a workflow in your project
```bash
kynes init my-feature
```
This creates a single gitignored `.kynes/` folder containing `.kynes/workflows/my-feature/` with:
- `pipeline.yml` — the default 2-phase pipeline (`plan` → `build`)
- `agents/` and `skills/` — folders for optional step-level agent and skill files
- `inputs/` — folder for prerequisite documents (e.g., Business Domain Doc, PRD)
- Automatic ledger & working memory tracking

*(Pass `--docs-dir <path>` to `kynes init` if you want deliverables and `inputs/` stored in a different directory.)*

### Step 2 — Add any prerequisite files
If your `pipeline.yml` requires a business doc or spec before starting, place it in:
```text
.kynes/workflows/my-feature/inputs/
```
If something is missing, `kynes` will remind you of the exact file path needed.

### Step 3 — Check status & next step
```bash
kynes status
kynes next
```
*(AI coding agents run `kynes next --json` to get only the active phase/step instructions, `agents`/`skills` files, and required files.)*

### Step 4 — Complete a step
```bash
kynes step exit design
```
`kynes` checks your exit criteria, runs any validation scripts, and auto-saves a checkpoint.

### Step 5 — Approve & move to the next phase
```bash
kynes phase approve
```
- Runs all phase exit scripts.
- Prompts **`[y/N]`** in your terminal (AI agents cannot bypass this).
- Seals `handoff.json` and advances to `build`.

---

## 4. Customizing Your Pipeline (`pipeline.yml`)

1. Open `.kynes/workflows/<workflow>/pipeline.yml`.
2. Add or edit phases, steps, AI instructions, step-level `agents`/`skills`, `required_files` (in `entry_gate` or `exit_gate`), or `scripts` (runnable shell commands, or `scan` in `entry_gate`).
3. Validate your changes (reports all issues with YAML fix suggestions and unknown-key warnings):
   ```bash
   kynes pipeline validate
   ```
4. Apply your changes with a strategy (`reset`, `revert`, `overlap`, or `refresh`). If `pipeline.yml` is invalid, `kynes` blocks `apply` and keeps using the previous valid pipeline until you fix it:
   ```bash
   kynes pipeline apply --strategy overlap
   ```

---

## 5. Switching Workflows or Moving to Another PC

- **List available workflows:** `kynes pipeline list`
- **Switch active workflow:** `kynes pipeline use <workflow>`
- **Resume on another PC:** Copy `.kynes/workflows/<workflow>/` into the new machine's `.kynes/workflows/` folder and run `kynes pipeline use <workflow>`. `kynes` picks up right where you left off.

---

## 6. Running Tests (For Contributors)

```bash
python -m unittest discover -s tests -t . -v
```
