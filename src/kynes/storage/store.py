"""Storage layout, workflow discovery, content-addressed blobs, and state files."""

from __future__ import annotations

import json
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from kynes.constants import (
    ACTIVE_CONTEXT_FILE,
    AUDIT_FILE,
    BLOBS_DIR,
    CHECKPOINTS_DIR,
    CONFIG_FILE,
    CURRENT_FILE,
    DEFAULT_DOCS_DIR,
    HANDOFF_FILE,
    HIDDEN_DIR_NAME,
    HISTORY_FILE,
    INPUTS_DIR,
    OBJECTS_DIR,
    PIPELINE_FILE,
    WORK_STATE_FILE,
    WORKFLOWS_DIR,
)
from kynes.core.pipeline import parse_pipeline_yaml
from kynes.core.utils import rel_posix, safe_rel_path, sha256_bytes, sha256_file
from kynes.errors import NotInitializedError, ValidationError, WorkflowNotFoundError

INTERNAL_WORKFLOW_ENTRIES = frozenset(
    {
        PIPELINE_FILE,
        WORK_STATE_FILE,
        CONFIG_FILE,
        ACTIVE_CONTEXT_FILE,
        OBJECTS_DIR,
        HISTORY_FILE,
        AUDIT_FILE,
    }
)


@dataclass(frozen=True)
class KynesRoot:
    """Represents a discovered `.kynes/` repository root."""

    repo_root: Path

    @property
    # INFO: Return path to the hidden `.kynes/` directory.
    def kynes_dir(self) -> Path:
        return self.repo_root / HIDDEN_DIR_NAME

    @property
    # INFO: Return path to `.kynes/CURRENT`.
    def current_file(self) -> Path:
        return self.kynes_dir / CURRENT_FILE

    @property
    # INFO: Return path to `.kynes/workflows/`.
    def workflows_dir(self) -> Path:
        return self.kynes_dir / WORKFLOWS_DIR

    @classmethod
    # INFO: Discover nearest `.kynes/` directory walking upwards from start or cwd.
    def discover(cls, start: Path | None = None) -> KynesRoot:
        current = (start or Path.cwd()).resolve()
        for candidate in (current, *current.parents):
            if (candidate / HIDDEN_DIR_NAME).is_dir():
                return cls(repo_root=candidate)
        raise NotInitializedError(
            f"No {HIDDEN_DIR_NAME} workspace found from '{current}'. Run 'kynes init <workflow>'."
        )

    # INFO: Return path for a named workflow folder.
    def workflow_dir(self, name: str) -> Path:
        return self.workflows_dir / name

    # INFO: Read currently active workflow name from `.kynes/CURRENT`.
    def read_current(self) -> str:
        if not self.current_file.is_file():
            raise NotInitializedError("No active workflow selected. Run 'kynes init <workflow>' or 'kynes pipeline use <workflow>'.")
        name = self.current_file.read_text(encoding="utf-8").strip()
        if not name:
            raise NotInitializedError("Active workflow pointer is empty.")
        return name

    # INFO: Write active workflow name to `.kynes/CURRENT`.
    def write_current(self, name: str) -> None:
        self.kynes_dir.mkdir(parents=True, exist_ok=True)
        self.current_file.write_text(f"{name}\n", encoding="utf-8")

    # INFO: Return sorted list of workflow names that contain a valid pipeline.yml.
    def list_valid_workflows(self) -> list[str]:
        if not self.workflows_dir.is_dir():
            return []
        valid: list[str] = []
        for entry in sorted(self.workflows_dir.iterdir()):
            if not entry.is_dir():
                continue
            pipeline_path = entry / PIPELINE_FILE
            if not pipeline_path.is_file():
                continue
            try:
                parse_pipeline_yaml(pipeline_path.read_text(encoding="utf-8"))
                valid.append(entry.name)
            except Exception:
                continue
        return valid


class WorkflowStore:
    """Manages storage files inside `.kynes/workflows/<workflow>/`."""

    # INFO: Bind a WorkflowStore to a repository root and workflow name.
    def __init__(self, kynes_root: KynesRoot, name: str) -> None:
        self.kynes_root = kynes_root
        self.repo_root = kynes_root.repo_root
        self.name = name
        self.wf_dir = kynes_root.workflow_dir(name)

    @property
    # INFO: Return path to workflow's `pipeline.yml`.
    def pipeline_file(self) -> Path:
        return self.wf_dir / PIPELINE_FILE

    @property
    # INFO: Return path to workflow's `WORK_STATE.yaml`.
    def work_state_file(self) -> Path:
        return self.wf_dir / WORK_STATE_FILE

    @property
    # INFO: Return path to workflow's `config.yaml`.
    def config_file(self) -> Path:
        return self.wf_dir / CONFIG_FILE

    @property
    # INFO: Return path to workflow's `active-context.yaml`.
    def active_context_file(self) -> Path:
        return self.wf_dir / ACTIVE_CONTEXT_FILE

    @property
    # INFO: Return path to content-addressed blob directory.
    def blobs_dir(self) -> Path:
        return self.wf_dir / OBJECTS_DIR / BLOBS_DIR

    @property
    # INFO: Return path to immutable checkpoint JSON directory.
    def checkpoints_dir(self) -> Path:
        return self.wf_dir / OBJECTS_DIR / CHECKPOINTS_DIR

    @property
    # INFO: Return path to `history.jsonl`.
    def history_file(self) -> Path:
        return self.wf_dir / HISTORY_FILE

    @property
    # INFO: Return path to `audit.jsonl`.
    def audit_file(self) -> Path:
        return self.wf_dir / AUDIT_FILE

    # INFO: Validate that this workflow directory contains valid pipeline.yml and state.
    def ensure_valid(self) -> None:
        if not self.wf_dir.is_dir():
            raise WorkflowNotFoundError(f"Workflow '{self.name}' does not exist.")
        if not self.pipeline_file.is_file():
            raise ValidationError(f"Workflow '{self.name}' is missing '{PIPELINE_FILE}'.")
        parse_pipeline_yaml(self.pipeline_file.read_text(encoding="utf-8"))
        if not self.work_state_file.is_file():
            raise ValidationError(f"Workflow '{self.name}' is missing '{WORK_STATE_FILE}'.")

    # INFO: Resolve absolute path where workflow inputs and phase deliverables live.
    def docs_root(self, docs_dir: str = DEFAULT_DOCS_DIR) -> Path:
        clean = safe_rel_path(docs_dir)
        if clean == ".":
            return self.wf_dir
        return self.repo_root / clean

    # INFO: Return human-readable relative prefix for docs_root messages.
    def docs_display_prefix(self, docs_dir: str = DEFAULT_DOCS_DIR) -> str:
        clean = safe_rel_path(docs_dir)
        if clean == ".":
            return f"{HIDDEN_DIR_NAME}/{WORKFLOWS_DIR}/{self.name}/"
        return f"{clean}/"

    # INFO: Load `config.yaml` dictionary with defaults applied.
    def load_config(self) -> dict[str, Any]:
        if not self.config_file.is_file():
            return {"docs_dir": DEFAULT_DOCS_DIR}
        data = yaml.safe_load(self.config_file.read_text(encoding="utf-8")) or {}
        if "docs_dir" not in data:
            data["docs_dir"] = DEFAULT_DOCS_DIR
        return data

    # INFO: Persist `config.yaml` dictionary cleanly.
    def save_config(self, config: dict[str, Any]) -> None:
        self.wf_dir.mkdir(parents=True, exist_ok=True)
        self.config_file.write_text(
            yaml.safe_dump(config, sort_keys=False, allow_unicode=True),
            encoding="utf-8",
        )

    # INFO: Load `WORK_STATE.yaml` dictionary.
    def load_work_state(self) -> dict[str, Any]:
        return yaml.safe_load(self.work_state_file.read_text(encoding="utf-8")) or {}

    # INFO: Persist `WORK_STATE.yaml` dictionary.
    def save_work_state(self, state: dict[str, Any]) -> None:
        self.wf_dir.mkdir(parents=True, exist_ok=True)
        self.work_state_file.write_text(
            yaml.safe_dump(state, sort_keys=False, allow_unicode=True),
            encoding="utf-8",
        )

    # INFO: Load portable `active-context.yaml` working memory.
    def load_active_context(self) -> dict[str, Any]:
        if not self.active_context_file.is_file():
            return {"phase": "", "step": "", "decisions": [], "open_questions": [], "notes": []}
        return yaml.safe_load(self.active_context_file.read_text(encoding="utf-8")) or {}

    # INFO: Persist portable `active-context.yaml` working memory.
    def save_active_context(self, ctx: dict[str, Any]) -> None:
        self.wf_dir.mkdir(parents=True, exist_ok=True)
        self.active_context_file.write_text(
            yaml.safe_dump(ctx, sort_keys=False, allow_unicode=True),
            encoding="utf-8",
        )

    # INFO: Write bytes into content-addressed blob storage and return SHA-256 digest.
    def write_blob(self, data: bytes) -> str:
        digest = sha256_bytes(data)
        self.blobs_dir.mkdir(parents=True, exist_ok=True)
        blob_path = self.blobs_dir / digest
        if not blob_path.exists():
            blob_path.write_bytes(data)
        return digest

    # INFO: Read raw bytes for a content-addressed blob SHA-256 digest.
    def read_blob(self, digest: str) -> bytes:
        blob_path = self.blobs_dir / digest
        if not blob_path.is_file():
            raise WorkflowNotFoundError(f"Blob '{digest}' not found in object store.")
        return blob_path.read_bytes()

    # INFO: Collect all deliverable and input file hashes relative to docs_root.
    def collect_working_files(self, docs_dir: str) -> dict[str, str]:
        root = self.docs_root(docs_dir)
        files: dict[str, str] = {}
        if not root.is_dir():
            return files
        is_wf_root = root.resolve() == self.wf_dir.resolve()
        for path in sorted(root.rglob("*")):
            if not path.is_file():
                continue
            rel = rel_posix(path, root)
            top = rel.split("/", 1)[0]
            if is_wf_root and top in INTERNAL_WORKFLOW_ENTRIES:
                continue
            if top == HIDDEN_DIR_NAME:
                continue
            files[rel] = sha256_file(path)
        return files

    # INFO: Snapshot current working files into blob store and return {rel_path: sha256}.
    def snapshot_working_files(self, docs_dir: str) -> dict[str, str]:
        root = self.docs_root(docs_dir)
        recorded: dict[str, str] = {}
        for rel in sorted(self.collect_working_files(docs_dir)):
            recorded[rel] = self.write_blob((root / rel).read_bytes())
        return recorded

    # INFO: Restore working files from a snapshot map without touching pipeline.yml.
    def restore_working_files(self, docs_dir: str, target_files: dict[str, str]) -> None:
        root = self.docs_root(docs_dir)
        root.mkdir(parents=True, exist_ok=True)
        current = self.collect_working_files(docs_dir)
        for stale_rel in current:
            if stale_rel not in target_files:
                candidate = root / stale_rel
                if candidate.is_file():
                    candidate.unlink()
        for rel, blob_id in target_files.items():
            dest = root / safe_rel_path(rel)
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(self.read_blob(blob_id))
        (root / INPUTS_DIR).mkdir(parents=True, exist_ok=True)

    # INFO: Write an immutable checkpoint object and append summary to history.jsonl.
    def write_checkpoint(self, checkpoint: dict[str, Any]) -> None:
        self.checkpoints_dir.mkdir(parents=True, exist_ok=True)
        cp_path = self.checkpoints_dir / f"{checkpoint['id']}.json"
        cp_path.write_text(json.dumps(checkpoint, indent=2, ensure_ascii=False), encoding="utf-8")
        entry = {
            "id": checkpoint["id"],
            "parent_id": checkpoint.get("parent_id"),
            "timestamp": checkpoint["timestamp"],
            "event": checkpoint["event"],
            "phase": checkpoint["phase"],
            "step": checkpoint.get("step"),
            "message": checkpoint["message"],
            "pipeline_hash": checkpoint["pipeline_hash"],
            "gate_verdicts": checkpoint.get("gate_verdicts", []),
        }
        with self.history_file.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry, ensure_ascii=False) + "\n")

    # INFO: Read ordered history entries (oldest first) from history.jsonl.
    def read_history(self) -> list[dict[str, Any]]:
        if not self.history_file.is_file():
            return []
        entries: list[dict[str, Any]] = []
        for line in self.history_file.read_text(encoding="utf-8").splitlines():
            if line.strip():
                entries.append(json.loads(line))
        return entries

    # INFO: Load a full checkpoint object by exact ID or unique prefix.
    def read_checkpoint(self, checkpoint_id: str) -> dict[str, Any]:
        if not self.checkpoints_dir.is_dir():
            raise WorkflowNotFoundError(f"Checkpoint '{checkpoint_id}' not found.")
        exact = self.checkpoints_dir / f"{checkpoint_id}.json"
        if exact.is_file():
            return json.loads(exact.read_text(encoding="utf-8"))
        matches = sorted(self.checkpoints_dir.glob(f"{checkpoint_id}*.json"))
        if len(matches) == 1:
            return json.loads(matches[0].read_text(encoding="utf-8"))
        if len(matches) > 1:
            raise ValidationError(f"Ambiguous checkpoint prefix '{checkpoint_id}'.")
        raise WorkflowNotFoundError(f"Checkpoint '{checkpoint_id}' not found.")

    # INFO: Append a raw CLI command entry to audit.jsonl.
    def append_audit(self, record: dict[str, Any]) -> None:
        self.wf_dir.mkdir(parents=True, exist_ok=True)
        with self.audit_file.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")

    # INFO: Read raw CLI command records from audit.jsonl.
    def read_audit(self, limit: int = 50) -> list[dict[str, Any]]:
        if not self.audit_file.is_file():
            return []
        rows = [
            json.loads(line)
            for line in self.audit_file.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        return rows[-limit:] if limit > 0 else rows

    # INFO: Write deterministic handoff.json inside the sealed phase directory.
    def write_handoff(self, docs_dir: str, phase_id: str, payload: dict[str, Any]) -> Path:
        phase_dir = self.docs_root(docs_dir) / phase_id
        phase_dir.mkdir(parents=True, exist_ok=True)
        dest = phase_dir / HANDOFF_FILE
        dest.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
        return dest

    # INFO: Migrate deliverables and inputs from old docs_dir to new docs_dir safely.
    def migrate_docs_dir(self, old_docs_dir: str, new_docs_dir: str) -> list[str]:
        old_root = self.docs_root(old_docs_dir)
        new_root = self.docs_root(new_docs_dir)
        if old_root.resolve() == new_root.resolve():
            return []
        new_root.mkdir(parents=True, exist_ok=True)
        moved: list[str] = []
        for rel in sorted(self.collect_working_files(old_docs_dir)):
            src = old_root / rel
            dst = new_root / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(src), str(dst))
            moved.append(rel)
        (new_root / INPUTS_DIR).mkdir(parents=True, exist_ok=True)
        return moved


# INFO: Ensure `.kynes/` is listed in `.gitignore` when inside a Git repository.
def ensure_gitignore_entry(repo_root: Path) -> None:
    if not (repo_root / ".git").exists():
        return
    gitignore = repo_root / ".gitignore"
    marker = f"{HIDDEN_DIR_NAME}/"
    existing = gitignore.read_text(encoding="utf-8") if gitignore.is_file() else ""
    lines = {line.strip() for line in existing.splitlines()}
    if marker in lines or HIDDEN_DIR_NAME in lines:
        return
    prefix = "" if not existing or existing.endswith("\n") else "\n"
    addition = f"{prefix}# Local {HIDDEN_DIR_NAME} AIDLC workflow state\n{marker}\n"
    gitignore.write_text(existing + addition, encoding="utf-8")
