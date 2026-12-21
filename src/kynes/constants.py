"""Single-place configuration constants for the kynes CLI."""

from __future__ import annotations

CLI_NAME = "kynes"
APP_VERSION = "1.0.1"

HIDDEN_DIR_NAME = f".{CLI_NAME}"
CURRENT_FILE = "CURRENT"
WORKFLOWS_DIR = "workflows"
PIPELINE_FILE = "pipeline.yml"
INPUTS_DIR = "inputs"
AGENTS_DIR = "agents"
SKILLS_DIR = "skills"
ACTIVE_CONTEXT_FILE = "active-context.yaml"
WORK_STATE_FILE = "WORK_STATE.yaml"
HANDOFF_FILE = "handoff.json"
OBJECTS_DIR = "objects"
BLOBS_DIR = "blobs"
CHECKPOINTS_DIR = "checkpoints"
HISTORY_FILE = "history.jsonl"
AUDIT_FILE = "audit.jsonl"

DEFAULT_DOCS_DIR = "."
MAX_SCRIPT_ERROR_LINES = 30

IGNORED_DIRS = frozenset(
    {
        ".git",
        HIDDEN_DIR_NAME,
        "__pycache__",
        ".venv",
        "venv",
        "node_modules",
        ".pytest_cache",
        ".ruff_cache",
        ".mypy_cache",
    }
)
