"""Core orchestration engine for kynes AIDLC workflows, gates, ledger, and context."""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any, Callable

from kynes.constants import AGENTS_DIR, DEFAULT_DOCS_DIR, HANDOFF_FILE, INPUTS_DIR, PIPELINE_FILE, SKILLS_DIR
from kynes.core.gatekeeper import GateVerdict, evaluate_entry_gate, evaluate_exit_gate
from kynes.core.pipeline import (
    PhaseSpec,
    PipelineSpec,
    StepSpec,
    default_pipeline_yaml,
    diff_pipelines,
    parse_pipeline_yaml,
    parse_pipeline_yaml_with_warnings,
)
from kynes.core.utils import (
    canonical_json_bytes,
    safe_rel_path,
    sha256_bytes,
    sha256_file,
    short_hash,
    utc_now_iso,
    validate_slug,
)
from kynes.engine.hooks import run_pre_hooks
from kynes.errors import (
    GateBlockedError,
    PipelineChangedError,
    ValidationError,
    WorkflowExistsError,
    WorkflowNotFoundError,
)
from kynes.storage.store import KynesRoot, WorkflowStore, ensure_gitignore_entry


class KynesEngine:
    """Service layer managing one active kynes workflow inside `.kynes/`."""

    # INFO: Initialize engine bound to a WorkflowStore.
    def __init__(self, store: WorkflowStore) -> None:
        self.store = store

    @classmethod
    # INFO: Open the active workflow from start directory or cwd.
    def open_active(cls, start: Path | None = None) -> KynesEngine:
        root = KynesRoot.discover(start)
        workflow = root.read_current()
        store = WorkflowStore(root, workflow)
        store.ensure_valid()
        return cls(store)

    @classmethod
    # INFO: Initialize a new isolated workflow inside `.kynes/workflows/<workflow>/`.
    def init(
        cls,
        repo_root: Path,
        workflow: str,
        *,
        pipeline_path: Path | None = None,
        docs_dir: str = DEFAULT_DOCS_DIR,
    ) -> tuple[KynesEngine, dict[str, Any]]:
        wf_name = validate_slug(workflow, label="workflow")
        resolved_root = repo_root.resolve()
        resolved_root.mkdir(parents=True, exist_ok=True)
        kroot = KynesRoot(resolved_root)
        store = WorkflowStore(kroot, wf_name)

        if store.wf_dir.exists():
            raise WorkflowExistsError(f"Workflow '{wf_name}' already exists at '{store.wf_dir}'.")

        raw_pipeline = (
            pipeline_path.read_text(encoding="utf-8")
            if pipeline_path is not None
            else default_pipeline_yaml()
        )
        spec = parse_pipeline_yaml(raw_pipeline)
        clean_docs = safe_rel_path(docs_dir)

        store.wf_dir.mkdir(parents=True, exist_ok=True)
        (store.wf_dir / AGENTS_DIR).mkdir(parents=True, exist_ok=True)
        (store.wf_dir / SKILLS_DIR).mkdir(parents=True, exist_ok=True)
        store.pipeline_file.write_bytes(raw_pipeline.replace("\r\n", "\n").encode("utf-8"))
        docs_path = store.docs_root(clean_docs)
        docs_path.mkdir(parents=True, exist_ok=True)
        (docs_path / INPUTS_DIR).mkdir(parents=True, exist_ok=True)

        ensure_gitignore_entry(resolved_root)
        kroot.write_current(wf_name)

        p_hash = cls._hash_pipeline_text(raw_pipeline)
        first_phase = spec.phases[0]
        (docs_path / first_phase.id).mkdir(parents=True, exist_ok=True)
        state = cls._build_initial_state(
            wf_name, spec, p_hash, raw_pipeline.replace("\r\n", "\n"), docs_dir=clean_docs
        )
        state["phases"][first_phase.id]["status"] = "in_progress"
        state["phases"][first_phase.id]["entered_at"] = utc_now_iso()
        store.save_work_state(state)

        active_ctx = {
            "decisions": [],
            "open_questions": [],
            "notes": [],
        }
        store.save_active_context(active_ctx)

        engine = cls(store)
        entry_ok, entry_verdicts = evaluate_entry_gate(
            target=first_phase.id,
            gate=first_phase.entry_gate,
            docs_root=docs_path,
            docs_display_prefix=store.docs_display_prefix(clean_docs),
        )
        hook_ok, hook_verdicts = run_pre_hooks(
            hooks=first_phase.entry_gate.scripts,
            target=first_phase.id,
            phase_id=first_phase.id,
            workflow_name=wf_name,
            repo_root=resolved_root,
            docs_root=docs_path,
        )
        if not hook_ok:
            raise GateBlockedError(
                f"Initialization pre-hook failed for phase '{first_phase.id}'.",
                details={"verdicts": [v.to_dict() for v in hook_verdicts]},
            )

        verdicts = entry_verdicts + hook_verdicts
        cp = engine._record_checkpoint(
            event="init",
            phase_id=first_phase.id,
            step_id=None,
            message=f"Initialized workflow '{wf_name}'",
            state=state,
            verdicts=verdicts,
        )
        return engine, {
            "workflow": wf_name,
            "repo_root": str(resolved_root),
            "workflow_dir": str(store.wf_dir),
            "pipeline_file": f".kynes/workflows/{wf_name}/{PIPELINE_FILE}",
            "inputs_dir": f"{store.docs_display_prefix(clean_docs)}{INPUTS_DIR}",
            "active_phase": first_phase.id,
            "checkpoint_id": cp["id"],
            "entry_warnings": [] if entry_ok else entry_verdicts[0].missing_items,
        }

    @staticmethod
    # INFO: Build fresh WORK_STATE dictionary from a parsed PipelineSpec.
    def _build_initial_state(
        workflow: str,
        spec: PipelineSpec,
        pipeline_hash: str,
        pipeline_yaml: str,
        *,
        docs_dir: str = DEFAULT_DOCS_DIR,
    ) -> dict[str, Any]:
        phases_state: dict[str, Any] = {}
        for phase in spec.phases:
            phases_state[phase.id] = {
                "status": "not_started",
                "stale": False,
                "entered_at": None,
                "completed_at": None,
                "handoff_file": None,
                "artifact_hashes": {},
                "steps": {
                    step.id: {"status": "pending", "notes": []}
                    for step in phase.steps
                },
            }
        return {
            "workflow": workflow,
            "docs_dir": docs_dir,
            "active_phase": spec.phases[0].id,
            "pipeline_complete": False,
            "head_checkpoint": None,
            "checkpoint_seq": 0,
            "last_applied_pipeline_hash": pipeline_hash,
            "applied_pipeline_yaml": pipeline_yaml,
            "phases": phases_state,
        }

    @staticmethod
    # INFO: Compute normalized SHA-256 digest of pipeline.yml text across OS line endings.
    def _hash_pipeline_text(raw_text: str) -> str:
        return sha256_bytes(raw_text.replace("\r\n", "\n").encode("utf-8"))

    # INFO: Load active config, state, and parsed PipelineSpec, falling back to last valid pipeline if live edit is invalid.
    def _load_checked(self) -> tuple[dict[str, Any], dict[str, Any], PipelineSpec]:
        state = self.store.load_work_state()
        config = {"docs_dir": state.get("docs_dir", DEFAULT_DOCS_DIR)}
        live_raw = self.store.pipeline_file.read_text(encoding="utf-8")
        live_hash = self._hash_pipeline_text(live_raw)
        applied_hash = state.get("last_applied_pipeline_hash", "")
        if live_hash != applied_hash:
            old_spec = parse_pipeline_yaml(state["applied_pipeline_yaml"])
            try:
                new_spec = parse_pipeline_yaml(live_raw)
            except ValidationError:
                # Keep using the previous valid applied pipeline until the user fixes pipeline.yml.
                self._refresh_staleness(config, state, old_spec)
                return config, state, old_spec
            diff_info = diff_pipelines(old_spec, new_spec)
            raise PipelineChangedError(
                "pipeline.yml was modified outside kynes. Run 'kynes pipeline apply' to resolve.",
                details={"workflow": self.store.name, "pipeline_diff": diff_info},
            )
        spec = parse_pipeline_yaml(live_raw)
        self._refresh_staleness(config, state, spec)
        return config, state, spec

    # INFO: Mark downstream phases stale if sealed upstream deliverables changed on disk.
    def _refresh_staleness(
        self,
        config: dict[str, Any],
        state: dict[str, Any],
        spec: PipelineSpec,
    ) -> None:
        docs_root = self.store.docs_root(config["docs_dir"])
        upstream_drifted = False
        changed = False
        for phase in spec.phases:
            p_state = state["phases"][phase.id]
            if upstream_drifted and p_state["status"] != "not_started" and not p_state["stale"]:
                p_state["stale"] = True
                changed = True
            if p_state["status"] == "completed" and p_state.get("artifact_hashes"):
                for rel, expected_hash in p_state["artifact_hashes"].items():
                    candidate = docs_root / rel
                    if not candidate.is_file() or sha256_file(candidate) != expected_hash:
                        upstream_drifted = True
                        break
        if changed:
            self.store.save_work_state(state)

    # INFO: Persist an immutable auto-checkpoint and append evidence to history.jsonl.
    def _record_checkpoint(
        self,
        *,
        event: str,
        phase_id: str,
        step_id: str | None,
        message: str,
        state: dict[str, Any],
        verdicts: list[GateVerdict],
    ) -> dict[str, Any]:
        docs_dir = state.get("docs_dir", DEFAULT_DOCS_DIR)
        files = self.store.snapshot_working_files(docs_dir)
        active_ctx = self.store.load_active_context()

        seq = int(state.get("checkpoint_seq", 0)) + 1
        state["checkpoint_seq"] = seq
        parent_id = state.get("head_checkpoint")
        ts = utc_now_iso()

        body = {
            "seq": seq,
            "parent_id": parent_id,
            "timestamp": ts,
            "event": event,
            "phase": phase_id,
            "step": step_id,
            "message": message,
            "pipeline_hash": state["last_applied_pipeline_hash"],
            "work_state": state,
            "active_context": active_ctx,
            "files": files,
            "gate_verdicts": [v.to_dict() for v in verdicts],
        }
        cp_id = short_hash(sha256_bytes(canonical_json_bytes(body)))
        checkpoint = {"id": cp_id, **body}
        state["head_checkpoint"] = cp_id
        self.store.save_work_state(state)
        self.store.write_checkpoint(checkpoint)
        return checkpoint

    # INFO: Record a failed gate run into history.jsonl as debugging evidence without advancing.
    def _record_gate_failure(
        self,
        *,
        event: str,
        phase_id: str,
        step_id: str | None,
        message: str,
        state: dict[str, Any],
        verdicts: list[GateVerdict],
    ) -> None:
        self._record_checkpoint(
            event=event,
            phase_id=phase_id,
            step_id=step_id,
            message=message,
            state=state,
            verdicts=verdicts,
        )

    @staticmethod
    # INFO: Resolve a step ID ('design' or 'plan/design') within the active or named phase.
    def _resolve_step(
        spec: PipelineSpec,
        active_phase_id: str,
        step_ref: str,
    ) -> tuple[PhaseSpec, StepSpec]:
        if "/" in step_ref:
            pid, sid = step_ref.split("/", 1)
        else:
            pid, sid = active_phase_id, step_ref
        phase = spec.get_phase(pid)
        if phase is None:
            raise ValidationError(f"Unknown phase '{pid}'.")
        step = phase.get_step(sid)
        if step is None:
            raise ValidationError(f"Unknown step '{sid}' in phase '{pid}'.")
        return phase, step

    # INFO: Compute current working files diff against the latest checkpoint.
    def _working_diff(self, docs_dir: str, state: dict[str, Any]) -> dict[str, Any]:
        head_id = state.get("head_checkpoint")
        base_files: dict[str, str] = {}
        base_ctx: dict[str, Any] = {}
        if head_id:
            cp = self.store.read_checkpoint(head_id)
            base_files = cp.get("files", {})
            base_ctx = cp.get("active_context", {})

        live_files = self.store.collect_working_files(docs_dir)
        live_ctx = self.store.load_active_context()
        added = sorted(p for p in live_files if p not in base_files)
        deleted = sorted(p for p in base_files if p not in live_files)
        modified = sorted(
            p for p in live_files if p in base_files and live_files[p] != base_files[p]
        )
        return {
            "added": added,
            "modified": modified,
            "deleted": deleted,
            "active_context_changed": live_ctx != base_ctx,
            "is_clean": not (added or modified or deleted or live_ctx != base_ctx),
        }

    @classmethod
    # INFO: List all valid workflows under `.kynes/workflows/` and highlight the active one.
    def pipeline_list(cls, start: Path | None = None) -> dict[str, Any]:
        kroot = KynesRoot.discover(start)
        current = kroot.current_file.read_text(encoding="utf-8").strip() if kroot.current_file.is_file() else None
        workflows = []
        for name in kroot.list_valid_workflows():
            st = WorkflowStore(kroot, name)
            try:
                ws = st.load_work_state()
                phase = ws.get("active_phase", "-")
                done = bool(ws.get("pipeline_complete", False))
            except Exception:
                phase = "invalid-state"
                done = False
            workflows.append(
                {
                    "workflow": name,
                    "active": name == current,
                    "active_phase": phase,
                    "pipeline_complete": done,
                }
            )
        return {"current": current, "workflows": workflows}

    @classmethod
    # INFO: Validate a workflow folder and switch `.kynes/CURRENT` to it.
    def pipeline_use(cls, workflow: str, start: Path | None = None) -> dict[str, Any]:
        wf_name = validate_slug(workflow, label="workflow")
        kroot = KynesRoot.discover(start)
        store = WorkflowStore(kroot, wf_name)
        store.ensure_valid()
        kroot.write_current(wf_name)
        ws = store.load_work_state()
        return {
            "workflow": wf_name,
            "active_phase": ws.get("active_phase"),
            "pipeline_complete": bool(ws.get("pipeline_complete", False)),
        }

    # INFO: Validate live pipeline.yml strictly and return any non-blocking warnings.
    def pipeline_validate(self) -> dict[str, Any]:
        live_raw = self.store.pipeline_file.read_text(encoding="utf-8")
        spec, warnings = parse_pipeline_yaml_with_warnings(live_raw)
        return {
            "workflow": self.store.name,
            "pipeline_file": f".kynes/workflows/{self.store.name}/{PIPELINE_FILE}",
            "valid": True,
            "phases": spec.phase_ids(),
            "warnings": warnings,
        }

    # INFO: Compare live pipeline.yml against the last applied pipeline snapshot.
    def pipeline_diff(self) -> dict[str, Any]:
        state = self.store.load_work_state()
        old_spec = parse_pipeline_yaml(state["applied_pipeline_yaml"])
        live_raw = self.store.pipeline_file.read_text(encoding="utf-8")
        new_spec = parse_pipeline_yaml(live_raw)
        diff = diff_pipelines(old_spec, new_spec)
        diff["workflow"] = self.store.name
        diff["pipeline_file"] = f".kynes/workflows/{self.store.name}/{PIPELINE_FILE}"
        return diff

    # INFO: Resolve and apply an edited pipeline.yml using reset, revert, overlap, or refresh strategy.
    def pipeline_apply(
        self,
        *,
        strategy: str | None = None,
        choose_fn: Callable[[dict[str, Any]], str] | None = None,
    ) -> dict[str, Any]:
        state = self.store.load_work_state()
        live_raw = self.store.pipeline_file.read_text(encoding="utf-8")
        live_hash = self._hash_pipeline_text(live_raw)
        if live_hash == state.get("last_applied_pipeline_hash"):
            _, warnings = parse_pipeline_yaml_with_warnings(live_raw)
            return {
                "workflow": self.store.name,
                "changed": False,
                "strategy": "none",
                "removed_phase_folders": [],
                "warnings": warnings,
            }

        # Always validate live pipeline.yml strictly before applying (including 'revert').
        old_spec = parse_pipeline_yaml(state["applied_pipeline_yaml"])
        new_spec, warnings = parse_pipeline_yaml_with_warnings(live_raw)
        diff_info = diff_pipelines(old_spec, new_spec)

        valid_strategies = ("reset", "revert", "overlap", "refresh")
        chosen = strategy
        if chosen is None:
            if choose_fn is None:
                raise PipelineChangedError(
                    "Choose a strategy with --strategy reset|revert|overlap|refresh in non-interactive mode.",
                    details={"workflow": self.store.name, "pipeline_diff": diff_info},
                )
            chosen = choose_fn(diff_info)
        chosen = chosen.strip().lower()
        if chosen not in valid_strategies:
            raise ValidationError(
                f"Invalid strategy '{chosen}'. Use reset, revert, overlap, or refresh."
            )

        # Validate strategy compatibility with actual phase diff.
        if chosen == "refresh" and (diff_info["added_phases"] or diff_info["removed_phases"]):
            alt = "overlap" if diff_info["overlapping_phases"] else "reset"
            raise ValidationError(
                f"Strategy 'refresh' requires the same phase IDs, but phases were added/removed "
                f"(+{diff_info['added_phases']} -{diff_info['removed_phases']}). Use '{alt}' instead."
            )
        if chosen == "overlap" and not diff_info["overlapping_phases"]:
            raise ValidationError(
                "Strategy 'overlap' requires at least one common phase ID between the old and new pipeline. "
                "Use 'reset' instead."
            )

        if chosen == "revert":
            self.store.pipeline_file.write_bytes(state["applied_pipeline_yaml"].encode("utf-8"))
            return {
                "workflow": self.store.name,
                "changed": True,
                "strategy": "revert",
                "removed_phase_folders": [],
                "warnings": warnings,
            }

        old_phases = state["phases"]
        docs_dir = state.get("docs_dir", DEFAULT_DOCS_DIR)
        docs_root = self.store.docs_root(docs_dir)

        # Determine which folders will be removed so we can snapshot uncheckpointed edits first.
        new_ids = set(new_spec.phase_ids())
        if chosen == "reset":
            folders_to_remove = [pid for pid in old_spec.phase_ids() if (docs_root / pid).is_dir()]
        elif chosen == "overlap":
            folders_to_remove = [
                pid for pid in old_spec.phase_ids() if pid not in new_ids and (docs_root / pid).is_dir()
            ]
        else:
            folders_to_remove = []

        if folders_to_remove:
            self._record_checkpoint(
                event="pipeline_apply_snapshot",
                phase_id=state["active_phase"],
                step_id=None,
                message=f"Pre-apply snapshot before pipeline apply (strategy={chosen})",
                state=state,
                verdicts=[],
            )

        new_state = self._build_initial_state(
            self.store.name,
            new_spec,
            live_hash,
            live_raw,
            docs_dir=docs_dir,
        )
        new_state["checkpoint_seq"] = state.get("checkpoint_seq", 0)
        new_state["head_checkpoint"] = state.get("head_checkpoint")

        active_phase = state["active_phase"]
        notice = ""
        if chosen == "overlap":
            for phase in new_spec.phases:
                if phase.id in old_phases:
                    old_p = old_phases[phase.id]
                    new_state["phases"][phase.id]["status"] = old_p["status"]
                    new_state["phases"][phase.id]["stale"] = bool(old_p.get("stale", False))
                    new_state["phases"][phase.id]["entered_at"] = old_p.get("entered_at")
                    new_state["phases"][phase.id]["completed_at"] = old_p.get("completed_at")
                    new_state["phases"][phase.id]["handoff_file"] = old_p.get("handoff_file")
                    new_state["phases"][phase.id]["artifact_hashes"] = old_p.get("artifact_hashes", {})
                    for step in phase.steps:
                        if step.id in old_p.get("steps", {}):
                            new_state["phases"][phase.id]["steps"][step.id] = old_p["steps"][step.id]
            target_phase = active_phase if new_spec.get_phase(active_phase) else new_spec.phases[0].id
        elif chosen == "refresh":
            for phase in new_spec.phases:
                old_p = old_phases[phase.id]
                new_state["phases"][phase.id]["status"] = old_p["status"]
                new_state["phases"][phase.id]["stale"] = old_p["status"] != "not_started"
                new_state["phases"][phase.id]["entered_at"] = old_p.get("entered_at")
                new_state["phases"][phase.id]["completed_at"] = old_p.get("completed_at")
                new_state["phases"][phase.id]["handoff_file"] = old_p.get("handoff_file")
                new_state["phases"][phase.id]["artifact_hashes"] = old_p.get("artifact_hashes", {})
                for step in phase.steps:
                    if step.id in old_p.get("steps", {}):
                        new_state["phases"][phase.id]["steps"][step.id] = old_p["steps"][step.id]
            target_phase = active_phase
            notice = (
                "Pipeline refreshed. Existing started/completed phases are marked STALE — "
                "please re-approve all phases again."
            )
        else:
            # 'reset': reset to an init-like state for the new pipeline.
            target_phase = new_spec.phases[0].id
            (docs_root / target_phase).mkdir(parents=True, exist_ok=True)
            self.store.save_active_context(
                {"decisions": [], "open_questions": [], "notes": []}
            )

        new_state["active_phase"] = target_phase
        if new_state["phases"][target_phase]["status"] == "not_started":
            new_state["phases"][target_phase]["status"] = "in_progress"
            new_state["phases"][target_phase]["entered_at"] = utc_now_iso()

        removed_folders: list[str] = []
        for pid in folders_to_remove:
            candidate = docs_root / pid
            if candidate.is_dir():
                shutil.rmtree(candidate)
                removed_folders.append(pid)

        self.store.save_work_state(new_state)
        cp = self._record_checkpoint(
            event="pipeline_apply",
            phase_id=target_phase,
            step_id=None,
            message=f"Applied pipeline.yml update (strategy={chosen})",
            state=new_state,
            verdicts=[],
        )
        result: dict[str, Any] = {
            "workflow": self.store.name,
            "changed": True,
            "strategy": chosen,
            "active_phase": target_phase,
            "checkpoint_id": cp["id"],
            "removed_phase_folders": removed_folders,
            "warnings": warnings,
        }
        if notice:
            result["notice"] = notice
        return result

    # INFO: Return rich status summary for active workflow, phase, steps, inputs, and gates.
    def status(self) -> dict[str, Any]:
        config, state, spec = self._load_checked()
        docs_dir = config["docs_dir"]
        docs_root = self.store.docs_root(docs_dir)
        prefix = self.store.docs_display_prefix(docs_dir)
        phase = spec.get_phase(state["active_phase"]) or spec.phases[0]
        p_state = state["phases"][phase.id]

        entry_ok, entry_verdicts = evaluate_entry_gate(
            target=phase.id,
            gate=phase.entry_gate,
            docs_root=docs_root,
            docs_display_prefix=prefix,
        )
        exit_ok, exit_verdicts = evaluate_exit_gate(
            target=phase.id,
            gate=phase.exit_gate,
            docs_root=docs_root,
            repo_root=self.store.repo_root,
            docs_display_prefix=prefix,
            run_scripts=False,
        )
        steps_out = []
        for step in phase.steps:
            st = p_state["steps"][step.id]
            steps_out.append(
                {
                    "id": step.id,
                    "title": step.title,
                    "status": st["status"],
                    "required": step.required,
                    "notes": st.get("notes", []),
                }
            )
        phases_out = []
        phases_completed = 0
        for p in spec.phases:
            ps = state["phases"][p.id]
            if ps["status"] == "completed":
                phases_completed += 1
            done = sum(1 for s in ps["steps"].values() if s["status"] in ("completed", "skipped"))
            phases_out.append(
                {
                    "id": p.id,
                    "title": p.title,
                    "active": p.id == phase.id,
                    "status": ps["status"],
                    "stale": bool(ps.get("stale", False)),
                    "steps_done": done,
                    "steps_total": len(p.steps),
                }
            )
        return {
            "workflow": self.store.name,
            "pipeline_file": f".kynes/workflows/{self.store.name}/{PIPELINE_FILE}",
            "docs_dir": docs_dir,
            "active_phase": phase.id,
            "phase_status": p_state["status"],
            "stale": bool(p_state.get("stale", False)),
            "pipeline_complete": bool(state.get("pipeline_complete", False)),
            "phases_completed": phases_completed,
            "phases_total": len(spec.phases),
            "phases": phases_out,
            "head_checkpoint": state.get("head_checkpoint"),
            "missing_inputs": [] if entry_ok else entry_verdicts[0].missing_items,
            "entry_gate": [v.to_dict() for v in entry_verdicts],
            "exit_gate": [v.to_dict() for v in exit_verdicts],
            "exit_ready": exit_ok,
            "steps": steps_out,
            "working_diff": self._working_diff(docs_dir, state),
        }

    # INFO: Return token-bounded active phase/step context, allowed inputs, handoffs, and next actions.
    def next(self) -> dict[str, Any]:
        config, state, spec = self._load_checked()
        docs_dir = config["docs_dir"]
        docs_root = self.store.docs_root(docs_dir)
        prefix = self.store.docs_display_prefix(docs_dir)

        if state.get("pipeline_complete"):
            return {
                "workflow": self.store.name,
                "pipeline_file": f".kynes/workflows/{self.store.name}/{PIPELINE_FILE}",
                "active_phase": state["active_phase"],
                "pipeline_complete": True,
                "current_step": None,
                "allowed_inputs": [],
                "sealed_handoffs": self._sealed_handoffs(state, spec),
                "active_context": self.store.load_active_context(),
                "recommended_actions": [],
                "message": "Pipeline complete — no further steps.",
            }

        phase = spec.get_phase(state["active_phase"]) or spec.phases[0]
        p_state = state["phases"][phase.id]

        current_step: StepSpec | None = None
        for step in phase.steps:
            st = p_state["steps"][step.id]["status"]
            if st == "in_progress":
                current_step = step
                break
        if current_step is None:
            for step in phase.steps:
                if p_state["steps"][step.id]["status"] == "pending" and step.required:
                    current_step = step
                    break

        entry_gate = current_step.entry_gate if current_step else phase.entry_gate
        exit_gate = current_step.exit_gate if current_step else phase.exit_gate
        target_name = f"{phase.id}/{current_step.id}" if current_step else phase.id

        entry_ok, entry_verdicts = evaluate_entry_gate(
            target=target_name,
            gate=entry_gate,
            docs_root=docs_root,
            docs_display_prefix=prefix,
        )
        exit_ok, exit_verdicts = evaluate_exit_gate(
            target=target_name,
            gate=exit_gate,
            docs_root=docs_root,
            repo_root=self.store.repo_root,
            docs_display_prefix=prefix,
            run_scripts=False,
        )

        allowed_inputs: list[dict[str, Any]] = []
        seen_paths: set[str] = set()
        for inp in (*phase.entry_gate.required_files, *entry_gate.required_files):
            if inp.path in seen_paths:
                continue
            seen_paths.add(inp.path)
            fpath = docs_root / inp.path
            allowed_inputs.append(
                {
                    "path": f"{prefix}{inp.path}",
                    "exists": fpath.is_file() and fpath.stat().st_size > 0,
                    "description": inp.description,
                }
            )

        recs: list[str] = []
        if not entry_ok:
            recs.extend(entry_verdicts[0].missing_items)
        elif current_step is not None:
            st_status = p_state["steps"][current_step.id]["status"]
            if st_status == "pending":
                recs.append(f"Work on '{current_step.id}' then run 'kynes step exit {current_step.id}' (or 'kynes step enter {current_step.id}' first)")
            else:
                recs.append(f"Finish deliverables and run 'kynes step exit {current_step.id}'")
        else:
            recs.append("Run 'kynes phase approve' in an interactive terminal to seal and advance.")

        step_payload = None
        if current_step is not None:
            st_state = p_state["steps"][current_step.id]
            wf_prefix = f".kynes/workflows/{self.store.name}/"
            step_payload = {
                "id": current_step.id,
                "title": current_step.title,
                "status": st_state["status"],
                "instructions": current_step.instructions or phase.instructions,
                "agents": [
                    {
                        "path": f"{wf_prefix}{p}",
                        "exists": (self.store.wf_dir / p).is_file(),
                    }
                    for p in current_step.agents
                ],
                "skills": [
                    {
                        "path": f"{wf_prefix}{p}",
                        "exists": (self.store.wf_dir / p).is_file(),
                    }
                    for p in current_step.skills
                ],
                "required_files": [f"{prefix}{f.path}" for f in current_step.exit_gate.required_files],
                "notes": st_state.get("notes", []),
            }

        return {
            "workflow": self.store.name,
            "pipeline_file": f".kynes/workflows/{self.store.name}/{PIPELINE_FILE}",
            "active_phase": phase.id,
            "phase_instructions": phase.instructions,
            "phase_status": p_state["status"],
            "stale": bool(p_state.get("stale", False)),
            "pipeline_complete": False,
            "current_step": step_payload,
            "allowed_inputs": allowed_inputs,
            "sealed_handoffs": self._sealed_handoffs(state, spec),
            "active_context": self.store.load_active_context(),
            "gate_status": {
                "entry_passed": entry_ok,
                "entry_verdicts": [v.to_dict() for v in entry_verdicts],
                "exit_ready": exit_ok,
                "exit_verdicts": [v.to_dict() for v in exit_verdicts],
            },
            "recommended_actions": recs,
        }

    # INFO: Collect compact handoff metadata for completed upstream phases.
    def _sealed_handoffs(self, state: dict[str, Any], spec: PipelineSpec) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        for phase in spec.phases:
            ps = state["phases"][phase.id]
            if ps["status"] == "completed" and ps.get("handoff_file"):
                items.append(
                    {
                        "phase": phase.id,
                        "handoff_file": ps["handoff_file"],
                        "artifact_hashes": ps.get("artifact_hashes", {}),
                    }
                )
        return items

    # INFO: Compare live phase deliverables/memory or pipeline.yml changes.
    def diff(self, *, pipeline_only: bool = False) -> dict[str, Any]:
        if pipeline_only:
            return {"mode": "pipeline", **self.pipeline_diff()}
        config, state, _ = self._load_checked()
        return {
            "mode": "phase",
            "workflow": self.store.name,
            "active_phase": state["active_phase"],
            **self._working_diff(config["docs_dir"], state),
        }

    # INFO: Return checkpoint timeline (newest first, paged) or inspect a single checkpoint.
    def history(
        self,
        checkpoint_id: str | None = None,
        *,
        limit: int = 20,
        offset: int = 0,
    ) -> dict[str, Any]:
        if checkpoint_id is None:
            entries = list(reversed(self.store.read_history()))
            total = len(entries)
            start = max(0, offset)
            if limit <= 0:
                page = entries[start:]
            else:
                page = entries[start : start + limit]
            return {
                "workflow": self.store.name,
                "entries": page,
                "total": total,
                "offset": start,
                "limit": limit,
                "has_more": start + len(page) < total,
            }

        cp = self.store.read_checkpoint(checkpoint_id)
        parent_files: dict[str, str] = {}
        if cp.get("parent_id"):
            parent_files = self.store.read_checkpoint(cp["parent_id"]).get("files", {})
        cur_files = cp.get("files", {})
        return {
            "workflow": self.store.name,
            "checkpoint": {
                "id": cp["id"],
                "parent_id": cp.get("parent_id"),
                "timestamp": cp["timestamp"],
                "event": cp["event"],
                "phase": cp["phase"],
                "step": cp.get("step"),
                "message": cp["message"],
                "pipeline_hash": cp["pipeline_hash"],
                "gate_verdicts": cp.get("gate_verdicts", []),
            },
            "file_changes": {
                "added": sorted(p for p in cur_files if p not in parent_files),
                "modified": sorted(p for p in cur_files if p in parent_files and cur_files[p] != parent_files[p]),
                "deleted": sorted(p for p in parent_files if p not in cur_files),
            },
        }

    # INFO: Return raw CLI command audit entries (newest first, paged) for the active workflow.
    def audit(self, *, limit: int = 50, offset: int = 0) -> dict[str, Any]:
        start = max(0, offset)
        events, total = self.store.read_audit(limit=limit, offset=start)
        return {
            "workflow": self.store.name,
            "events": events,
            "total": total,
            "offset": start,
            "limit": limit,
            "has_more": start + len(events) < total,
        }

    # INFO: Append one raw CLI invocation record to audit.jsonl.
    def record_audit(self, command: str, ok: bool, summary: str = "") -> None:
        self.store.append_audit(
            {"timestamp": utc_now_iso(), "command": command, "ok": ok, "summary": summary}
        )

    # INFO: Non-destructively rewind deliverables, state, and working memory without overwriting pipeline.yml.
    def rollback(self, checkpoint_id: str) -> dict[str, Any]:
        state = self.store.load_work_state()
        head_id = state.get("head_checkpoint")
        if head_id:
            head_cp = self.store.read_checkpoint(head_id)
            if head_cp.get("parent_id") is None:
                raise ValidationError("Already at the initial baseline checkpoint; nothing earlier to roll back to.")
        target_cp = self.store.read_checkpoint(checkpoint_id)
        if head_id == target_cp["id"]:
            raise ValidationError(f"Already at checkpoint '{target_cp['id']}'.")

        restored_state = dict(target_cp["work_state"])
        docs_dir = restored_state.get("docs_dir", state.get("docs_dir", DEFAULT_DOCS_DIR))
        restored_state["docs_dir"] = docs_dir
        restored_state["checkpoint_seq"] = state.get("checkpoint_seq", 0)
        restored_state["head_checkpoint"] = head_id
        # Keep target pipeline_hash as applied hash so if live pipeline.yml differs, user is notified on next run.
        restored_state["last_applied_pipeline_hash"] = target_cp["pipeline_hash"]

        self.store.restore_working_files(docs_dir, target_cp.get("files", {}))
        raw_ctx = target_cp.get("active_context", {})
        self.store.save_active_context(
            {
                "decisions": raw_ctx.get("decisions", []),
                "open_questions": raw_ctx.get("open_questions", []),
                "notes": raw_ctx.get("notes", []),
            }
        )
        self.store.save_work_state(restored_state)

        cp = self._record_checkpoint(
            event="rollback",
            phase_id=restored_state["active_phase"],
            step_id=None,
            message=f"Rolled back to checkpoint {target_cp['id']}",
            state=restored_state,
            verdicts=[],
        )
        live_hash = self._hash_pipeline_text(self.store.pipeline_file.read_text(encoding="utf-8"))
        return {
            "workflow": self.store.name,
            "rolled_back_to": target_cp["id"],
            "new_checkpoint_id": cp["id"],
            "active_phase": restored_state["active_phase"],
            "pipeline_differs_from_checkpoint": live_hash != target_cp["pipeline_hash"],
        }

    # INFO: List all phases in pipeline order with status and stale indicator.
    def phase_list(self) -> dict[str, Any]:
        _, state, spec = self._load_checked()
        phases = []
        for phase in spec.phases:
            ps = state["phases"][phase.id]
            done = sum(1 for s in ps["steps"].values() if s["status"] in ("completed", "skipped"))
            phases.append(
                {
                    "id": phase.id,
                    "title": phase.title,
                    "active": phase.id == state["active_phase"],
                    "status": ps["status"],
                    "stale": bool(ps.get("stale", False)),
                    "steps_done": done,
                    "steps_total": len(phase.steps),
                }
            )
        return {"workflow": self.store.name, "phases": phases}

    # INFO: Inspect one phase's deliverables, gate status, and sealed handoff metadata.
    def phase_inspect(self, phase_id: str | None = None) -> dict[str, Any]:
        config, state, spec = self._load_checked()
        target_id = phase_id or state["active_phase"]
        phase = spec.get_phase(target_id)
        if phase is None:
            raise ValidationError(f"Unknown phase '{target_id}'.")
        ps = state["phases"][phase.id]
        docs_root = self.store.docs_root(config["docs_dir"])
        prefix = self.store.docs_display_prefix(config["docs_dir"])
        _, entry_verdicts = evaluate_entry_gate(
            target=phase.id, gate=phase.entry_gate, docs_root=docs_root, docs_display_prefix=prefix
        )
        _, exit_verdicts = evaluate_exit_gate(
            target=phase.id,
            gate=phase.exit_gate,
            docs_root=docs_root,
            repo_root=self.store.repo_root,
            docs_display_prefix=prefix,
            run_scripts=False,
        )
        return {
            "workflow": self.store.name,
            "id": phase.id,
            "title": phase.title,
            "active": phase.id == state["active_phase"],
            "status": ps["status"],
            "stale": bool(ps.get("stale", False)),
            "instructions": phase.instructions,
            "handoff_file": ps.get("handoff_file"),
            "steps": [{"id": s.id, "status": ps["steps"][s.id]["status"]} for s in phase.steps],
            "entry_gate": [v.to_dict() for v in entry_verdicts],
            "exit_gate": [v.to_dict() for v in exit_verdicts],
        }

    # INFO: Switch active cursor to an earlier or already-started phase (never skipping ahead).
    def phase_switch(self, phase_id: str) -> dict[str, Any]:
        _, state, spec = self._load_checked()
        target = spec.get_phase(phase_id)
        if target is None:
            raise ValidationError(f"Unknown phase '{phase_id}'.")
        target_state = state["phases"][target.id]
        if target_state["status"] == "not_started":
            raise GateBlockedError(
                f"Cannot switch forward into unstarted phase '{target.id}'. Finish earlier phases with 'kynes phase approve'."
            )
        prev_phase = state["active_phase"]
        state["active_phase"] = target.id
        state["pipeline_complete"] = False
        self.store.save_work_state(state)
        cp = self._record_checkpoint(
            event="phase_switch",
            phase_id=target.id,
            step_id=None,
            message=f"Switched active phase {prev_phase} -> {target.id}",
            state=state,
            verdicts=[],
        )
        return {"workflow": self.store.name, "previous_phase": prev_phase, "active_phase": target.id, "checkpoint_id": cp["id"]}

    # INFO: Run exit gate, enforce interactive [y/N] TTY confirmation, seal handoff.json, and advance.
    def phase_approve(
        self,
        *,
        is_tty: bool,
        json_mode: bool,
        confirm_fn: Callable[[str], bool] | None = None,
    ) -> dict[str, Any]:
        config, state, spec = self._load_checked()
        if state.get("pipeline_complete"):
            raise ValidationError("Pipeline is already complete; no phase left to approve.")

        docs_dir = config["docs_dir"]
        docs_root = self.store.docs_root(docs_dir)
        prefix = self.store.docs_display_prefix(docs_dir)
        phase = spec.get_phase(state["active_phase"]) or spec.phases[0]
        p_state = state["phases"][phase.id]

        incomplete = [
            s.id
            for s in phase.steps
            if s.required and p_state["steps"][s.id]["status"] not in ("completed", "skipped")
        ]
        if incomplete:
            raise GateBlockedError(
                f"Required step(s) in '{phase.id}' are not completed: {', '.join(incomplete)}",
                details={"incomplete_steps": incomplete},
            )

        exit_ok, exit_verdicts = evaluate_exit_gate(
            target=phase.id,
            gate=phase.exit_gate,
            docs_root=docs_root,
            repo_root=self.store.repo_root,
            docs_display_prefix=prefix,
            run_scripts=True,
        )
        if not exit_ok:
            self._record_gate_failure(
                event="phase_exit_failed",
                phase_id=phase.id,
                step_id=None,
                message=f"Exit gate failed for phase '{phase.id}'",
                state=state,
                verdicts=exit_verdicts,
            )
            raise GateBlockedError(
                f"Exit gate failed for phase '{phase.id}'.",
                details={"verdicts": [v.to_dict() for v in exit_verdicts]},
            )

        if json_mode or not is_tty:
            raise GateBlockedError(
                f"Human confirmation [y/N] in an interactive terminal is required to approve phase '{phase.id}'.",
                details={"requires_human_confirmation": True, "phase": phase.id},
            )
        if confirm_fn is None or not confirm_fn(f"Approve phase '{phase.id}' and advance?"):
            raise GateBlockedError(f"Phase approval for '{phase.id}' was declined.")

        # Seal phase and step deliverables deterministically into kynes-written handoff.json.
        sealed_rels = [f.path for f in phase.exit_gate.required_files]
        for step in phase.steps:
            sealed_rels.extend(f.path for f in step.exit_gate.required_files)
        artifact_hashes = {
            rel: sha256_file(docs_root / rel)
            for rel in dict.fromkeys(sealed_rels)
            if (docs_root / rel).is_file()
        }
        step_notes = {
            s.id: p_state["steps"][s.id].get("notes", [])
            for s in phase.steps
            if p_state["steps"][s.id].get("notes")
        }
        handoff_payload = {
            "phase": phase.id,
            "sealed_at": utc_now_iso(),
            "pipeline_hash": state["last_applied_pipeline_hash"],
            "artifacts": [{"path": f"{prefix}{p}", "sha256": h} for p, h in artifact_hashes.items()],
            "gate_verdicts": [v.to_dict() for v in exit_verdicts],
            "step_notes": step_notes,
        }
        self.store.write_handoff(docs_dir, phase.id, handoff_payload)
        handoff_rel = f"{prefix}{phase.id}/{HANDOFF_FILE}"

        p_state["status"] = "completed"
        p_state["stale"] = False
        p_state["completed_at"] = utc_now_iso()
        p_state["handoff_file"] = handoff_rel
        p_state["artifact_hashes"] = artifact_hashes

        next_ph = spec.next_phase(phase.id)
        all_verdicts = list(exit_verdicts)
        entry_warnings: list[str] = []
        if next_ph is not None:
            (docs_root / next_ph.id).mkdir(parents=True, exist_ok=True)
            state["active_phase"] = next_ph.id
            state["phases"][next_ph.id]["status"] = "in_progress"
            state["phases"][next_ph.id]["stale"] = False
            state["phases"][next_ph.id]["entered_at"] = state["phases"][next_ph.id]["entered_at"] or utc_now_iso()

            entry_ok, entry_verdicts = evaluate_entry_gate(
                target=next_ph.id, gate=next_ph.entry_gate, docs_root=docs_root, docs_display_prefix=prefix
            )
            hook_ok, hook_verdicts = run_pre_hooks(
                hooks=next_ph.entry_gate.scripts,
                target=next_ph.id,
                phase_id=next_ph.id,
                workflow_name=self.store.name,
                repo_root=self.store.repo_root,
                docs_root=docs_root,
            )
            all_verdicts.extend(entry_verdicts + hook_verdicts)
            if not entry_ok:
                entry_warnings = entry_verdicts[0].missing_items
            if not hook_ok:
                self._record_gate_failure(
                    event="phase_entry_failed",
                    phase_id=next_ph.id,
                    step_id=None,
                    message=f"Entry pre-hook failed for phase '{next_ph.id}'",
                    state=state,
                    verdicts=all_verdicts,
                )
                raise GateBlockedError(
                    f"Entry pre-hook failed for phase '{next_ph.id}'.",
                    details={"verdicts": [v.to_dict() for v in hook_verdicts]},
                )
        else:
            state["pipeline_complete"] = True

        self.store.save_work_state(state)
        cp = self._record_checkpoint(
            event="phase_approve",
            phase_id=phase.id,
            step_id=None,
            message=f"Approved phase '{phase.id}'" + (f" -> entered '{next_ph.id}'" if next_ph else " (pipeline complete)"),
            state=state,
            verdicts=all_verdicts,
        )
        return {
            "workflow": self.store.name,
            "approved_phase": phase.id,
            "next_phase": next_ph.id if next_ph else None,
            "pipeline_complete": bool(state["pipeline_complete"]),
            "handoff_file": handoff_rel,
            "checkpoint_id": cp["id"],
            "entry_warnings": entry_warnings,
        }

    # INFO: List steps in the active (or specified) phase.
    def step_list(self, phase_id: str | None = None) -> dict[str, Any]:
        _, state, spec = self._load_checked()
        pid = phase_id or state["active_phase"]
        phase = spec.get_phase(pid)
        if phase is None:
            raise ValidationError(f"Unknown phase '{pid}'.")
        ps = state["phases"][pid]
        return {
            "workflow": self.store.name,
            "phase": pid,
            "steps": [
                {
                    "id": s.id,
                    "title": s.title,
                    "required": s.required,
                    "status": ps["steps"][s.id]["status"],
                    "notes_count": len(ps["steps"][s.id].get("notes", [])),
                }
                for s in phase.steps
            ],
        }

    # INFO: Inspect details, instructions, deliverables, gate rules, and notes for one step.
    def step_inspect(self, step_ref: str) -> dict[str, Any]:
        config, state, spec = self._load_checked()
        phase, step = self._resolve_step(spec, state["active_phase"], step_ref)
        st = state["phases"][phase.id]["steps"][step.id]
        docs_root = self.store.docs_root(config["docs_dir"])
        prefix = self.store.docs_display_prefix(config["docs_dir"])
        return {
            "workflow": self.store.name,
            "phase": phase.id,
            "id": step.id,
            "title": step.title,
            "status": st["status"],
            "required": step.required,
            "instructions": step.instructions or phase.instructions,
            "agents": [
                {"path": f".kynes/workflows/{self.store.name}/{p}", "exists": (self.store.wf_dir / p).is_file()}
                for p in step.agents
            ],
            "skills": [
                {"path": f".kynes/workflows/{self.store.name}/{p}", "exists": (self.store.wf_dir / p).is_file()}
                for p in step.skills
            ],
            "entry_required_files": [
                {"path": f"{prefix}{i.path}", "exists": (docs_root / i.path).is_file(), "description": i.description}
                for i in step.entry_gate.required_files
            ],
            "exit_required_files": [
                {"path": f"{prefix}{a.path}", "exists": (docs_root / a.path).is_file(), "description": a.description}
                for a in step.exit_gate.required_files
            ],
            "entry_scripts": list(step.entry_gate.scripts),
            "exit_scripts": list(step.exit_gate.scripts),
            "notes": st.get("notes", []),
        }

    # INFO: Run entry gate and pre_hooks for a step and mark it in_progress.
    def step_enter(self, step_ref: str) -> dict[str, Any]:
        config, state, spec = self._load_checked()
        phase, step = self._resolve_step(spec, state["active_phase"], step_ref)
        verdicts = self._run_step_entry(config, state, phase, step)
        state["phases"][phase.id]["steps"][step.id]["status"] = "in_progress"
        self.store.save_work_state(state)
        cp = self._record_checkpoint(
            event="step_enter",
            phase_id=phase.id,
            step_id=step.id,
            message=f"Entered step '{phase.id}/{step.id}'",
            state=state,
            verdicts=verdicts,
        )
        return {"workflow": self.store.name, "phase": phase.id, "step": step.id, "status": "in_progress", "checkpoint_id": cp["id"]}

    # INFO: Validate entry gate + pre_hooks for a step, raising GateBlockedError on failure.
    def _run_step_entry(
        self,
        config: dict[str, Any],
        state: dict[str, Any],
        phase: PhaseSpec,
        step: StepSpec,
    ) -> list[GateVerdict]:
        docs_dir = config["docs_dir"]
        docs_root = self.store.docs_root(docs_dir)
        prefix = self.store.docs_display_prefix(docs_dir)
        target = f"{phase.id}/{step.id}"

        entry_ok, entry_verdicts = evaluate_entry_gate(
            target=target, gate=step.entry_gate, docs_root=docs_root, docs_display_prefix=prefix
        )
        if not entry_ok:
            self._record_gate_failure(
                event="step_entry_failed",
                phase_id=phase.id,
                step_id=step.id,
                message=f"Entry gate blocked for step '{target}'",
                state=state,
                verdicts=entry_verdicts,
            )
            raise GateBlockedError(
                f"Entry gate blocked for step '{target}': {'; '.join(entry_verdicts[0].missing_items)}",
                details={"verdicts": [v.to_dict() for v in entry_verdicts]},
            )

        hook_ok, hook_verdicts = run_pre_hooks(
            hooks=step.entry_gate.scripts,
            target=target,
            phase_id=phase.id,
            workflow_name=self.store.name,
            repo_root=self.store.repo_root,
            docs_root=docs_root,
        )
        if not hook_ok:
            self._record_gate_failure(
                event="step_entry_failed",
                phase_id=phase.id,
                step_id=step.id,
                message=f"Entry pre-hook failed for step '{target}'",
                state=state,
                verdicts=entry_verdicts + hook_verdicts,
            )
            raise GateBlockedError(
                f"Pre-hook failed for step '{target}'.",
                details={"verdicts": [v.to_dict() for v in hook_verdicts]},
            )
        return entry_verdicts + hook_verdicts

    # INFO: Complete a step after verifying entry (if unstarted) and exit gates.
    def step_exit(self, step_ref: str) -> dict[str, Any]:
        config, state, spec = self._load_checked()
        phase, step = self._resolve_step(spec, state["active_phase"], step_ref)
        p_state = state["phases"][phase.id]
        st_state = p_state["steps"][step.id]

        verdicts: list[GateVerdict] = []
        if st_state["status"] == "pending":
            verdicts.extend(self._run_step_entry(config, state, phase, step))

        docs_dir = config["docs_dir"]
        docs_root = self.store.docs_root(docs_dir)
        prefix = self.store.docs_display_prefix(docs_dir)
        target = f"{phase.id}/{step.id}"

        exit_ok, exit_verdicts = evaluate_exit_gate(
            target=target,
            gate=step.exit_gate,
            docs_root=docs_root,
            repo_root=self.store.repo_root,
            docs_display_prefix=prefix,
            run_scripts=True,
        )
        verdicts.extend(exit_verdicts)
        if not exit_ok:
            self._record_gate_failure(
                event="step_exit_failed",
                phase_id=phase.id,
                step_id=step.id,
                message=f"Exit gate failed for step '{target}'",
                state=state,
                verdicts=verdicts,
            )
            raise GateBlockedError(
                f"Exit gate failed for step '{target}'.",
                details={"verdicts": [v.to_dict() for v in exit_verdicts]},
            )

        st_state["status"] = "completed"
        if p_state["status"] == "completed":
            p_state["status"] = "in_progress"
        self.store.save_work_state(state)
        cp = self._record_checkpoint(
            event="step_exit",
            phase_id=phase.id,
            step_id=step.id,
            message=f"Completed step '{target}'",
            state=state,
            verdicts=verdicts,
        )
        return {"workflow": self.store.name, "phase": phase.id, "step": step.id, "status": "completed", "checkpoint_id": cp["id"]}

    # INFO: Mark an optional step as skipped and record an auto-checkpoint.
    def step_skip(self, step_ref: str) -> dict[str, Any]:
        _, state, spec = self._load_checked()
        phase, step = self._resolve_step(spec, state["active_phase"], step_ref)
        if step.required:
            raise ValidationError(f"Step '{phase.id}/{step.id}' is required and cannot be skipped.")
        state["phases"][phase.id]["steps"][step.id]["status"] = "skipped"
        self.store.save_work_state(state)
        cp = self._record_checkpoint(
            event="step_skip",
            phase_id=phase.id,
            step_id=step.id,
            message=f"Skipped optional step '{phase.id}/{step.id}'",
            state=state,
            verdicts=[],
        )
        return {"workflow": self.store.name, "phase": phase.id, "step": step.id, "status": "skipped", "checkpoint_id": cp["id"]}

    # INFO: Attach a review note to a step and mirror it into active-context.yaml.
    def step_note(self, step_ref: str, message: str) -> dict[str, Any]:
        _, state, spec = self._load_checked()
        phase, step = self._resolve_step(spec, state["active_phase"], step_ref)
        text = message.strip()
        if not text:
            raise ValidationError("Note message cannot be empty.")
        entry = {"timestamp": utc_now_iso(), "text": text}
        state["phases"][phase.id]["steps"][step.id]["notes"].append(entry)
        self.store.save_work_state(state)

        ctx = self.store.load_active_context()
        ctx.setdefault("notes", []).append({"step": f"{phase.id}/{step.id}", **entry})
        self.store.save_active_context(ctx)
        return {"workflow": self.store.name, "phase": phase.id, "step": step.id, "note": entry}
