"""Pipeline YAML schema, default 2-phase template, parser, and diffing."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import yaml

from kynes.core.utils import safe_rel_path, validate_slug
from kynes.errors import ValidationError


@dataclass(frozen=True)
class InputSpec:
    """Prerequisite input file declaration with optional user reminder text."""

    path: str
    description: str = ""

    # INFO: Convert InputSpec into a YAML-serializable value.
    def to_dict(self) -> dict[str, str]:
        data: dict[str, str] = {"path": self.path}
        if self.description:
            data["description"] = self.description
        return data


@dataclass(frozen=True)
class SchemaRule:
    """Deterministic format/structure rule for a deliverable artifact."""

    path: str
    format: str  # "json" | "yaml" | "markdown"
    required_keys: list[str] = field(default_factory=list)
    required_headings: list[str] = field(default_factory=list)

    # INFO: Convert SchemaRule into a dictionary.
    def to_dict(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "format": self.format,
            "required_keys": list(self.required_keys),
            "required_headings": list(self.required_headings),
        }


@dataclass(frozen=True)
class GateSpec:
    """Entry or exit gate rules attached to a phase or step."""

    required_inputs: list[InputSpec] = field(default_factory=list)
    required_artifacts: list[str] = field(default_factory=list)
    pre_hooks: list[str] = field(default_factory=list)
    verify_scripts: list[str] = field(default_factory=list)
    schema_valid: list[SchemaRule] = field(default_factory=list)

    # INFO: Serialize GateSpec into a clean dictionary.
    def to_dict(self) -> dict[str, Any]:
        return {
            "required_inputs": [item.to_dict() for item in self.required_inputs],
            "required_artifacts": list(self.required_artifacts),
            "pre_hooks": list(self.pre_hooks),
            "verify_scripts": list(self.verify_scripts),
            "schema_valid": [rule.to_dict() for rule in self.schema_valid],
        }


@dataclass(frozen=True)
class StepSpec:
    """Step definition inside a phase."""

    id: str
    title: str
    instructions: str = ""
    required: bool = True
    entry_gate: GateSpec = field(default_factory=GateSpec)
    exit_gate: GateSpec = field(default_factory=GateSpec)

    # INFO: Serialize StepSpec into a dictionary.
    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "title": self.title,
            "instructions": self.instructions,
            "required": self.required,
            "entry_gate": self.entry_gate.to_dict(),
            "exit_gate": self.exit_gate.to_dict(),
        }


@dataclass(frozen=True)
class PhaseSpec:
    """Phase definition containing ordered steps and gate rules."""

    id: str
    title: str
    instructions: str = ""
    entry_gate: GateSpec = field(default_factory=GateSpec)
    exit_gate: GateSpec = field(default_factory=GateSpec)
    steps: list[StepSpec] = field(default_factory=list)

    # INFO: Look up a step definition by ID inside this phase.
    def get_step(self, step_id: str) -> StepSpec | None:
        return next((step for step in self.steps if step.id == step_id), None)

    # INFO: Serialize PhaseSpec into a dictionary.
    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "title": self.title,
            "instructions": self.instructions,
            "entry_gate": self.entry_gate.to_dict(),
            "exit_gate": self.exit_gate.to_dict(),
            "steps": [step.to_dict() for step in self.steps],
        }


@dataclass(frozen=True)
class PipelineSpec:
    """Top-level ordered pipeline definition parsed from pipeline.yml."""

    version: int
    name: str
    phases: list[PhaseSpec]

    # INFO: Look up a phase definition by ID.
    def get_phase(self, phase_id: str) -> PhaseSpec | None:
        return next((phase for phase in self.phases if phase.id == phase_id), None)

    # INFO: Return ordered list of phase IDs.
    def phase_ids(self) -> list[str]:
        return [phase.id for phase in self.phases]

    # INFO: Return the phase following phase_id, or None if already at the end.
    def next_phase(self, phase_id: str) -> PhaseSpec | None:
        ids = self.phase_ids()
        idx = ids.index(phase_id)
        return self.phases[idx + 1] if idx + 1 < len(self.phases) else None

    # INFO: Serialize PipelineSpec into a dictionary.
    def to_dict(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "name": self.name,
            "phases": [phase.to_dict() for phase in self.phases],
        }


# INFO: Build the default 2-phase starter pipeline (plan -> build).
def default_pipeline_dict() -> dict[str, Any]:
    return {
        "version": 1,
        "name": "default-2phase",
        "phases": [
            {
                "id": "plan",
                "title": "Plan",
                "instructions": "Analyze requirements and document the solution design in plan/design.md.",
                "entry_gate": {
                    "required_inputs": [],
                    "pre_hooks": ["scan"],
                },
                "exit_gate": {
                    "required_artifacts": ["plan/design.md"],
                    "verify_scripts": [],
                },
                "steps": [
                    {
                        "id": "design",
                        "title": "Solution Design",
                        "instructions": "Write the conceptual and technical design in plan/design.md.",
                        "required": True,
                        "entry_gate": {"required_inputs": [], "pre_hooks": []},
                        "exit_gate": {"required_artifacts": ["plan/design.md"], "verify_scripts": []},
                    }
                ],
            },
            {
                "id": "build",
                "title": "Build",
                "instructions": "Implement code and tests using plan/handoff.json, then summarize in build/summary.md.",
                "entry_gate": {
                    "required_inputs": [
                        {
                            "path": "plan/handoff.json",
                            "description": "Sealed handoff receipt from the plan phase.",
                        }
                    ],
                    "pre_hooks": [],
                },
                "exit_gate": {
                    "required_artifacts": ["build/summary.md"],
                    "verify_scripts": [],
                },
                "steps": [
                    {
                        "id": "implement",
                        "title": "Implement & Verify",
                        "instructions": "Implement changes, run tests, and record verification in build/summary.md.",
                        "required": True,
                        "entry_gate": {"required_inputs": ["plan/handoff.json"], "pre_hooks": []},
                        "exit_gate": {"required_artifacts": ["build/summary.md"], "verify_scripts": []},
                    }
                ],
            },
        ],
    }


# INFO: Render default pipeline dictionary into readable YAML text.
def default_pipeline_yaml() -> str:
    return yaml.safe_dump(default_pipeline_dict(), sort_keys=False, allow_unicode=True)


# INFO: Parse a list of required_inputs entries into InputSpec objects.
def _parse_inputs(raw: Any) -> list[InputSpec]:
    if not raw:
        return []
    if not isinstance(raw, list):
        raise ValidationError("'required_inputs' must be a list.")
    items: list[InputSpec] = []
    for entry in raw:
        if isinstance(entry, str):
            items.append(InputSpec(path=safe_rel_path(entry)))
        elif isinstance(entry, dict) and "path" in entry:
            items.append(
                InputSpec(
                    path=safe_rel_path(str(entry["path"])),
                    description=str(entry.get("description", "")).strip(),
                )
            )
        else:
            raise ValidationError("Each entry in 'required_inputs' must be a string or {path, description}.")
    return items


# INFO: Parse a list of schema_valid entries into SchemaRule objects.
def _parse_schema_rules(raw: Any) -> list[SchemaRule]:
    if not raw:
        return []
    if not isinstance(raw, list):
        raise ValidationError("'schema_valid' must be a list.")
    rules: list[SchemaRule] = []
    for entry in raw:
        if not isinstance(entry, dict) or "path" not in entry or "format" not in entry:
            raise ValidationError("Each 'schema_valid' entry requires 'path' and 'format'.")
        fmt = str(entry["format"]).strip().lower()
        if fmt not in ("json", "yaml", "markdown"):
            raise ValidationError(f"Unsupported schema format '{fmt}'. Use json, yaml, or markdown.")
        rules.append(
            SchemaRule(
                path=safe_rel_path(str(entry["path"])),
                format=fmt,
                required_keys=[str(k) for k in entry.get("required_keys", [])],
                required_headings=[str(h) for h in entry.get("required_headings", [])],
            )
        )
    return rules


# INFO: Parse an entry_gate or exit_gate mapping into a GateSpec.
def _parse_gate(raw: Any) -> GateSpec:
    if not raw:
        return GateSpec()
    if not isinstance(raw, dict):
        raise ValidationError("Gate definition must be a YAML mapping.")
    artifacts = [safe_rel_path(str(a)) for a in (raw.get("required_artifacts") or [])]
    pre_hooks = [str(h).strip() for h in (raw.get("pre_hooks") or []) if str(h).strip()]
    scripts = [str(s).strip() for s in (raw.get("verify_scripts") or []) if str(s).strip()]
    return GateSpec(
        required_inputs=_parse_inputs(raw.get("required_inputs")),
        required_artifacts=artifacts,
        pre_hooks=pre_hooks,
        verify_scripts=scripts,
        schema_valid=_parse_schema_rules(raw.get("schema_valid")),
    )


# INFO: Parse and validate pipeline.yml text into a PipelineSpec.
def parse_pipeline_yaml(raw_text: str) -> PipelineSpec:
    try:
        data = yaml.safe_load(raw_text)
    except yaml.YAMLError as exc:
        raise ValidationError(f"Invalid pipeline.yml YAML syntax: {exc}") from exc
    if not isinstance(data, dict):
        raise ValidationError("pipeline.yml must define a YAML mapping.")

    raw_phases = data.get("phases")
    if not isinstance(raw_phases, list) or not raw_phases:
        raise ValidationError("pipeline.yml must define a non-empty 'phases' list.")

    seen_phases: set[str] = set()
    phases: list[PhaseSpec] = []
    for raw_phase in raw_phases:
        if not isinstance(raw_phase, dict) or not raw_phase.get("id"):
            raise ValidationError("Every phase in pipeline.yml requires a non-empty 'id'.")
        phase_id = validate_slug(str(raw_phase["id"]), label="phase id")
        if phase_id in seen_phases:
            raise ValidationError(f"Duplicate phase id '{phase_id}' in pipeline.yml.")
        seen_phases.add(phase_id)

        raw_steps = raw_phase.get("steps") or []
        if not isinstance(raw_steps, list):
            raise ValidationError(f"'steps' in phase '{phase_id}' must be a list.")
        seen_steps: set[str] = set()
        steps: list[StepSpec] = []
        for raw_step in raw_steps:
            if not isinstance(raw_step, dict) or not raw_step.get("id"):
                raise ValidationError(f"Every step in phase '{phase_id}' requires an 'id'.")
            step_id = validate_slug(str(raw_step["id"]), label="step id")
            if step_id in seen_steps:
                raise ValidationError(f"Duplicate step id '{step_id}' in phase '{phase_id}'.")
            seen_steps.add(step_id)
            steps.append(
                StepSpec(
                    id=step_id,
                    title=str(raw_step.get("title") or step_id),
                    instructions=str(raw_step.get("instructions") or "").strip(),
                    required=bool(raw_step.get("required", True)),
                    entry_gate=_parse_gate(raw_step.get("entry_gate")),
                    exit_gate=_parse_gate(raw_step.get("exit_gate")),
                )
            )

        phases.append(
            PhaseSpec(
                id=phase_id,
                title=str(raw_phase.get("title") or phase_id),
                instructions=str(raw_phase.get("instructions") or "").strip(),
                entry_gate=_parse_gate(raw_phase.get("entry_gate")),
                exit_gate=_parse_gate(raw_phase.get("exit_gate")),
                steps=steps,
            )
        )

    return PipelineSpec(
        version=int(data.get("version", 1)),
        name=str(data.get("name") or "custom-pipeline"),
        phases=phases,
    )


# INFO: Compare two PipelineSpec versions and summarize structural changes.
def diff_pipelines(old_spec: PipelineSpec, new_spec: PipelineSpec) -> dict[str, Any]:
    old_map = {p.id: p for p in old_spec.phases}
    new_map = {p.id: p for p in new_spec.phases}

    added = [p.id for p in new_spec.phases if p.id not in old_map]
    removed = [p.id for p in old_spec.phases if p.id not in new_map]
    modified: list[dict[str, Any]] = []
    unchanged: list[str] = []

    for pid in new_spec.phase_ids():
        if pid not in old_map:
            continue
        old_p = old_map[pid]
        new_p = new_map[pid]
        if old_p.to_dict() == new_p.to_dict():
            unchanged.append(pid)
            continue
        old_steps = {s.id: s for s in old_p.steps}
        new_steps = {s.id: s for s in new_p.steps}
        modified.append(
            {
                "phase": pid,
                "added_steps": [s.id for s in new_p.steps if s.id not in old_steps],
                "removed_steps": [s.id for s in old_p.steps if s.id not in new_steps],
                "changed_steps": [
                    s.id
                    for s in new_p.steps
                    if s.id in old_steps and s.to_dict() != old_steps[s.id].to_dict()
                ],
                "phase_rules_changed": (
                    old_p.instructions != new_p.instructions
                    or old_p.entry_gate.to_dict() != new_p.entry_gate.to_dict()
                    or old_p.exit_gate.to_dict() != new_p.exit_gate.to_dict()
                ),
            }
        )

    order_changed = [p for p in old_spec.phase_ids() if p in new_map] != [
        p for p in new_spec.phase_ids() if p in old_map
    ]
    has_changes = bool(added or removed or modified or order_changed)
    return {
        "has_changes": has_changes,
        "added_phases": added,
        "removed_phases": removed,
        "modified_phases": modified,
        "unchanged_phases": unchanged,
        "order_changed": order_changed,
        "overlapping_phases": [p for p in new_spec.phase_ids() if p in old_map],
    }
