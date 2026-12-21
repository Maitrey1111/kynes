"""Pipeline YAML schema, default 2-phase template, strict validator, parser, and diffing."""

from __future__ import annotations

import difflib
from dataclasses import dataclass, field
from typing import Any

import yaml

from kynes.core.utils import safe_rel_path, validate_slug
from kynes.errors import ValidationError

TOP_KEYS = frozenset({"version", "name", "phases"})
PHASE_KEYS = frozenset({"id", "title", "instructions", "entry_gate", "exit_gate", "steps"})
STEP_KEYS = frozenset({"id", "title", "instructions", "agents", "skills", "required", "entry_gate", "exit_gate"})
GATE_KEYS = frozenset({"required_files", "scripts", "schema_valid"})
FILE_ENTRY_KEYS = frozenset({"path", "description"})
SCHEMA_RULE_KEYS = frozenset({"path", "format", "required_keys", "required_headings"})

RENAMED_GATE_KEYS: dict[str, str] = {
    "required_inputs": "required_files",
    "required_artifacts": "required_files",
    "pre_hooks": "scripts",
    "verify_scripts": "scripts",
}


@dataclass(frozen=True)
class FileSpec:
    """Required file declaration (input or deliverable) with optional reminder text."""

    path: str
    description: str = ""

    # INFO: Convert FileSpec into a YAML-serializable value.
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
    """Unified entry or exit gate rules attached to a phase or step."""

    required_files: list[FileSpec] = field(default_factory=list)
    scripts: list[str] = field(default_factory=list)
    schema_valid: list[SchemaRule] = field(default_factory=list)

    # INFO: Serialize GateSpec into a clean dictionary.
    def to_dict(self) -> dict[str, Any]:
        return {
            "required_files": [item.to_dict() for item in self.required_files],
            "scripts": list(self.scripts),
            "schema_valid": [rule.to_dict() for rule in self.schema_valid],
        }


@dataclass(frozen=True)
class StepSpec:
    """Step definition inside a phase."""

    id: str
    title: str
    instructions: str = ""
    agents: list[str] = field(default_factory=list)
    skills: list[str] = field(default_factory=list)
    required: bool = True
    entry_gate: GateSpec = field(default_factory=GateSpec)
    exit_gate: GateSpec = field(default_factory=GateSpec)

    # INFO: Serialize StepSpec into a dictionary.
    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "title": self.title,
            "instructions": self.instructions,
            "agents": list(self.agents),
            "skills": list(self.skills),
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


# INFO: Build the default 2-phase starter pipeline dictionary (plan -> build).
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
                    "required_files": [],
                    "scripts": ["scan"],
                },
                "exit_gate": {
                    "required_files": ["plan/design.md"],
                    "scripts": [],
                },
                "steps": [
                    {
                        "id": "design",
                        "title": "Solution Design",
                        "instructions": "Write the conceptual and technical design in plan/design.md.",
                        "agents": [],
                        "skills": [],
                        "required": True,
                        "entry_gate": {"required_files": [], "scripts": []},
                        "exit_gate": {"required_files": ["plan/design.md"], "scripts": []},
                    }
                ],
            },
            {
                "id": "build",
                "title": "Build",
                "instructions": "Implement code and tests using plan/handoff.json, then summarize in build/summary.md.",
                "entry_gate": {
                    "required_files": [
                        {
                            "path": "plan/handoff.json",
                            "description": "Sealed handoff receipt from the plan phase.",
                        }
                    ],
                    "scripts": [],
                },
                "exit_gate": {
                    "required_files": ["build/summary.md"],
                    "scripts": [],
                },
                "steps": [
                    {
                        "id": "implement",
                        "title": "Implement & Verify",
                        "instructions": "Implement changes, run tests, and record verification in build/summary.md.",
                        "agents": [],
                        "skills": [],
                        "required": True,
                        "entry_gate": {"required_files": ["plan/handoff.json"], "scripts": []},
                        "exit_gate": {"required_files": ["build/summary.md"], "scripts": []},
                    }
                ],
            },
        ],
    }


# INFO: Render default pipeline template into documented YAML text for end-users.
def default_pipeline_yaml() -> str:
    return """# Kynes pipeline definition.
# Field reference:
#   required_files: YAML list of relative paths (or {path, description} objects).
#                   Under entry_gate, files must exist before entering.
#                   Under exit_gate, files must exist before completing.
#   scripts:        Optional YAML list of shell commands run right after required_files checks.
#                   Leave as [] if none needed. In entry_gate, 'scan' is a built-in workspace scan.
#                   Custom entries MUST be runnable shell commands (exit 0 = pass, non-zero = block).
#   agents / skills: Optional YAML lists of relative file paths under this workflow's
#                   agents/ and skills/ folders, surfaced to the AI in 'kynes next --json'.
version: 1
name: default-2phase
phases:
  - id: plan
    title: Plan
    instructions: Analyze requirements and document the solution design in plan/design.md.
    entry_gate:
      required_files: []
      scripts:
        - scan
    exit_gate:
      required_files:
        - plan/design.md
      scripts: []
    steps:
      - id: design
        title: Solution Design
        instructions: Write the conceptual and technical design in plan/design.md.
        agents: []
        skills: []
        required: true
        entry_gate:
          required_files: []
          scripts: []
        exit_gate:
          required_files:
            - plan/design.md
          scripts: []
  - id: build
    title: Build
    instructions: Implement code and tests using plan/handoff.json, then summarize in build/summary.md.
    entry_gate:
      required_files:
        - path: plan/handoff.json
          description: Sealed handoff receipt from the plan phase.
      scripts: []
    exit_gate:
      required_files:
        - build/summary.md
      scripts: []
    steps:
      - id: implement
        title: Implement & Verify
        instructions: Implement changes, run tests, and record verification in build/summary.md.
        agents: []
        skills: []
        required: true
        entry_gate:
          required_files:
            - plan/handoff.json
          scripts: []
        exit_gate:
          required_files:
            - build/summary.md
          scripts: []
"""


# INFO: Return a human-readable type label and short preview for a parsed YAML value.
def _describe_value(value: Any) -> str:
    type_name = type(value).__name__
    if value is None:
        return "null"
    if isinstance(value, (str, int, float, bool)):
        preview = repr(value)
        if len(preview) > 48:
            preview = preview[:45] + "..."
        return f"{type_name} ({preview})"
    return type_name


# INFO: Append one structured validation issue record.
def _add_issue(
    issues: list[dict[str, str]],
    *,
    field_path: str,
    expected: str,
    got: Any,
    message: str,
    suggestion: str,
) -> None:
    issues.append(
        {
            "field": field_path,
            "expected": expected,
            "got": _describe_value(got),
            "message": message,
            "suggestion": suggestion,
        }
    )


# INFO: Check for unknown keys in a YAML mapping and record non-blocking warnings.
def _warn_unknown_keys(
    mapping: dict[str, Any],
    allowed: frozenset[str],
    context: str,
    warnings: list[str],
    *,
    renamed: dict[str, str] | None = None,
) -> None:
    for key in mapping:
        if key in allowed:
            continue
        if renamed and key in renamed:
            warnings.append(
                f"Unknown key '{key}' at '{context}'. It was renamed to '{renamed[key]}'."
            )
            continue
        matches = difflib.get_close_matches(str(key), sorted(allowed), n=1, cutoff=0.6)
        hint = f" Did you mean '{matches[0]}'?" if matches else ""
        warnings.append(f"Unknown key '{key}' at '{context}'.{hint}")


# INFO: Validate an optional string field strictly (rejects lists, dicts, bools, ints, null).
def _expect_str(
    mapping: dict[str, Any],
    key: str,
    field_path: str,
    issues: list[dict[str, str]],
    *,
    default: str = "",
    example: str | None = None,
) -> str:
    if key not in mapping:
        return default
    raw = mapping[key]
    if not isinstance(raw, str):
        sample = example if example is not None else f'{key}: "Example text"'
        _add_issue(
            issues,
            field_path=field_path,
            expected="string",
            got=raw,
            message=f"'{key}' must be a string, not {type(raw).__name__}.",
            suggestion=sample,
        )
        return default
    return raw.strip()


# INFO: Validate an optional boolean field strictly (rejects string "false", null, etc.).
def _expect_bool(
    mapping: dict[str, Any],
    key: str,
    field_path: str,
    issues: list[dict[str, str]],
    *,
    default: bool = True,
) -> bool:
    if key not in mapping:
        return default
    raw = mapping[key]
    if not isinstance(raw, bool):
        _add_issue(
            issues,
            field_path=field_path,
            expected="boolean (true or false)",
            got=raw,
            message=f"'{key}' must be true or false, not {type(raw).__name__}.",
            suggestion=f"{key}: {'true' if default else 'false'}",
        )
        return default
    return raw


# INFO: Validate an optional integer field strictly (rejects bool, str, null).
def _expect_int(
    mapping: dict[str, Any],
    key: str,
    field_path: str,
    issues: list[dict[str, str]],
    *,
    default: int = 1,
) -> int:
    if key not in mapping:
        return default
    raw = mapping[key]
    if not isinstance(raw, int) or isinstance(raw, bool):
        _add_issue(
            issues,
            field_path=field_path,
            expected="integer",
            got=raw,
            message=f"'{key}' must be an integer, not {type(raw).__name__}.",
            suggestion=f"{key}: {default}",
        )
        return default
    return raw


# INFO: Validate an optional YAML list of strings, suggesting list syntax if a bare string is given.
def _expect_str_list(
    mapping: dict[str, Any],
    key: str,
    field_path: str,
    issues: list[dict[str, str]],
    *,
    as_paths: bool = False,
    strip_empty: bool = False,
    example_item: str = "item",
) -> list[str]:
    if key not in mapping:
        return []
    raw = mapping[key]
    if raw is None:
        return []
    if not isinstance(raw, list):
        item = raw if isinstance(raw, str) and raw.strip() else example_item
        _add_issue(
            issues,
            field_path=field_path,
            expected="list of strings",
            got=raw,
            message=f"'{key}' must be a YAML list, not {type(raw).__name__}.",
            suggestion=f"{key}:\n  - {item}",
        )
        return []

    result: list[str] = []
    for idx, entry in enumerate(raw):
        item_path = f"{field_path}[{idx}]"
        if not isinstance(entry, str):
            _add_issue(
                issues,
                field_path=item_path,
                expected="string",
                got=entry,
                message=f"Each entry in '{key}' must be a string, not {type(entry).__name__}.",
                suggestion=f"{key}:\n  - {example_item}",
            )
            continue
        text = entry.strip()
        if not text:
            if strip_empty:
                continue
            _add_issue(
                issues,
                field_path=item_path,
                expected="non-empty string",
                got=entry,
                message=f"Entry in '{key}' cannot be empty.",
                suggestion=f"{key}:\n  - {example_item}",
            )
            continue
        if as_paths:
            try:
                result.append(safe_rel_path(text))
            except ValidationError as exc:
                _add_issue(
                    issues,
                    field_path=item_path,
                    expected="portable relative POSIX path",
                    got=entry,
                    message=exc.message,
                    suggestion=f"{key}:\n  - {example_item}",
                )
        else:
            result.append(text)
    return result


# INFO: Parse a list of required_files entries into FileSpec objects.
def _parse_files(
    raw: Any,
    field_path: str,
    issues: list[dict[str, str]],
    warnings: list[str],
) -> list[FileSpec]:
    if raw is None:
        return []
    if not isinstance(raw, list):
        sample = raw.strip() if isinstance(raw, str) and raw.strip() else "phase/file.md"
        _add_issue(
            issues,
            field_path=field_path,
            expected="list of relative path strings or {path, description} objects",
            got=raw,
            message=f"'required_files' must be a YAML list, not {type(raw).__name__}.",
            suggestion=f"required_files:\n  - {sample}",
        )
        return []

    items: list[FileSpec] = []
    for idx, entry in enumerate(raw):
        item_path = f"{field_path}[{idx}]"
        if isinstance(entry, str):
            try:
                items.append(FileSpec(path=safe_rel_path(entry)))
            except ValidationError as exc:
                _add_issue(
                    issues,
                    field_path=item_path,
                    expected="portable relative POSIX path",
                    got=entry,
                    message=exc.message,
                    suggestion="required_files:\n  - phase/file.md",
                )
        elif isinstance(entry, dict):
            _warn_unknown_keys(entry, FILE_ENTRY_KEYS, item_path, warnings)
            if "path" not in entry or not isinstance(entry["path"], str):
                _add_issue(
                    issues,
                    field_path=f"{item_path}.path",
                    expected="relative path string",
                    got=entry.get("path"),
                    message="Each object in 'required_files' requires a string 'path'.",
                    suggestion="required_files:\n  - path: phase/file.md\n    description: Optional reminder",
                )
                continue
            desc = _expect_str(
                entry,
                "description",
                f"{item_path}.description",
                issues,
                default="",
                example='description: "Why this file is required"',
            )
            try:
                items.append(FileSpec(path=safe_rel_path(entry["path"]), description=desc))
            except ValidationError as exc:
                _add_issue(
                    issues,
                    field_path=f"{item_path}.path",
                    expected="portable relative POSIX path",
                    got=entry["path"],
                    message=exc.message,
                    suggestion="required_files:\n  - path: phase/file.md\n    description: Optional reminder",
                )
        else:
            _add_issue(
                issues,
                field_path=item_path,
                expected="string or {path, description}",
                got=entry,
                message="Each entry in 'required_files' must be a string or {path, description}.",
                suggestion="required_files:\n  - phase/file.md\n  # or:\n  - path: phase/file.md\n    description: Optional reminder",
            )
    return items


# INFO: Parse a list of schema_valid entries into SchemaRule objects.
def _parse_schema_rules(
    raw: Any,
    field_path: str,
    issues: list[dict[str, str]],
    warnings: list[str],
) -> list[SchemaRule]:
    if raw is None:
        return []
    if not isinstance(raw, list):
        _add_issue(
            issues,
            field_path=field_path,
            expected="list of {path, format, required_keys?, required_headings?}",
            got=raw,
            message=f"'schema_valid' must be a YAML list, not {type(raw).__name__}.",
            suggestion="schema_valid:\n  - path: plan/spec.json\n    format: json\n    required_keys:\n      - title",
        )
        return []

    rules: list[SchemaRule] = []
    for idx, entry in enumerate(raw):
        item_path = f"{field_path}[{idx}]"
        if not isinstance(entry, dict):
            _add_issue(
                issues,
                field_path=item_path,
                expected="YAML mapping with 'path' and 'format'",
                got=entry,
                message="Each 'schema_valid' entry must be a YAML mapping.",
                suggestion="schema_valid:\n  - path: plan/spec.json\n    format: json",
            )
            continue
        _warn_unknown_keys(entry, SCHEMA_RULE_KEYS, item_path, warnings)
        path_val = entry.get("path")
        fmt_val = entry.get("format")
        if not isinstance(path_val, str) or not path_val.strip():
            _add_issue(
                issues,
                field_path=f"{item_path}.path",
                expected="relative path string",
                got=path_val,
                message="Each 'schema_valid' entry requires a non-empty string 'path'.",
                suggestion="path: plan/spec.json",
            )
            continue
        if not isinstance(fmt_val, str) or fmt_val.strip().lower() not in ("json", "yaml", "markdown"):
            _add_issue(
                issues,
                field_path=f"{item_path}.format",
                expected="'json', 'yaml', or 'markdown'",
                got=fmt_val,
                message="Unsupported schema format. Use json, yaml, or markdown.",
                suggestion="format: json  # or yaml | markdown",
            )
            continue
        try:
            clean_path = safe_rel_path(path_val)
        except ValidationError as exc:
            _add_issue(
                issues,
                field_path=f"{item_path}.path",
                expected="portable relative POSIX path",
                got=path_val,
                message=exc.message,
                suggestion="path: plan/spec.json",
            )
            continue
        req_keys = _expect_str_list(
            entry, "required_keys", f"{item_path}.required_keys", issues, example_item="title"
        )
        req_headings = _expect_str_list(
            entry, "required_headings", f"{item_path}.required_headings", issues, example_item="# Summary"
        )
        rules.append(
            SchemaRule(
                path=clean_path,
                format=fmt_val.strip().lower(),
                required_keys=req_keys,
                required_headings=req_headings,
            )
        )
    return rules


# INFO: Parse an entry_gate or exit_gate mapping into a GateSpec.
def _parse_gate(
    raw: Any,
    field_path: str,
    issues: list[dict[str, str]],
    warnings: list[str],
) -> GateSpec:
    if raw is None:
        return GateSpec()
    if not isinstance(raw, dict):
        _add_issue(
            issues,
            field_path=field_path,
            expected="YAML mapping (required_files, scripts, schema_valid)",
            got=raw,
            message=f"'{field_path}' must be a YAML mapping, not {type(raw).__name__}.",
            suggestion="entry_gate:\n  required_files: []\n  scripts: []",
        )
        return GateSpec()

    _warn_unknown_keys(raw, GATE_KEYS, field_path, warnings, renamed=RENAMED_GATE_KEYS)
    req_files = _parse_files(raw.get("required_files"), f"{field_path}.required_files", issues, warnings)
    scripts = _expect_str_list(
        raw,
        "scripts",
        f"{field_path}.scripts",
        issues,
        strip_empty=True,
        example_item="pytest -q",
    )
    schema_rules = _parse_schema_rules(raw.get("schema_valid"), f"{field_path}.schema_valid", issues, warnings)
    return GateSpec(required_files=req_files, scripts=scripts, schema_valid=schema_rules)


# INFO: Format collected validation issues into a readable multi-line error summary.
def _format_issues_summary(issues: list[dict[str, str]]) -> str:
    count = len(issues)
    noun = "issue" if count == 1 else "issues"
    first = issues[0]
    return f"Invalid pipeline.yml ({count} {noun}): {first['field']} — {first['message']}"


# INFO: Parse and validate pipeline.yml strictly, returning (PipelineSpec, warnings).
def parse_pipeline_yaml_with_warnings(raw_text: str) -> tuple[PipelineSpec, list[str]]:
    try:
        data = yaml.safe_load(raw_text)
    except yaml.YAMLError as exc:
        raise ValidationError(
            f"Invalid pipeline.yml YAML syntax: {exc}",
            details={
                "issues": [
                    {
                        "field": "<root>",
                        "expected": "valid YAML document",
                        "got": "syntax error",
                        "message": str(exc),
                        "suggestion": "Check indentation (use 2 spaces, not tabs) and colons/quotes.",
                    }
                ]
            },
        ) from exc

    issues: list[dict[str, str]] = []
    warnings: list[str] = []

    if not isinstance(data, dict):
        raise ValidationError(
            "pipeline.yml must define a YAML mapping.",
            details={
                "issues": [
                    {
                        "field": "<root>",
                        "expected": "YAML mapping with version, name, and phases",
                        "got": _describe_value(data),
                        "message": "pipeline.yml must define a top-level YAML mapping.",
                        "suggestion": "version: 1\nname: my-pipeline\nphases:\n  - id: plan\n    title: Plan\n    steps: []",
                    }
                ]
            },
        )

    _warn_unknown_keys(data, TOP_KEYS, "<root>", warnings)
    version = _expect_int(data, "version", "version", issues, default=1)
    name = _expect_str(data, "name", "name", issues, default="custom-pipeline", example="name: my-pipeline")
    if not name:
        name = "custom-pipeline"

    raw_phases = data.get("phases")
    if not isinstance(raw_phases, list) or not raw_phases:
        _add_issue(
            issues,
            field_path="phases",
            expected="non-empty YAML list of phases",
            got=raw_phases,
            message="pipeline.yml must define a non-empty 'phases' list.",
            suggestion="phases:\n  - id: plan\n    title: Plan\n    steps: []",
        )
        raise ValidationError(_format_issues_summary(issues), details={"issues": issues, "warnings": warnings})

    seen_phases: set[str] = set()
    phases: list[PhaseSpec] = []
    for p_idx, raw_phase in enumerate(raw_phases):
        p_path = f"phases[{p_idx}]"
        if not isinstance(raw_phase, dict):
            _add_issue(
                issues,
                field_path=p_path,
                expected="YAML mapping with 'id'",
                got=raw_phase,
                message="Every phase in pipeline.yml must be a YAML mapping.",
                suggestion="phases:\n  - id: plan\n    title: Plan\n    steps: []",
            )
            continue

        raw_pid = raw_phase.get("id")
        if not isinstance(raw_pid, str) or not raw_pid.strip():
            _add_issue(
                issues,
                field_path=f"{p_path}.id",
                expected="non-empty slug string",
                got=raw_pid,
                message="Every phase in pipeline.yml requires a non-empty string 'id'.",
                suggestion="id: plan",
            )
            continue
        try:
            phase_id = validate_slug(raw_pid, label="phase id")
        except ValidationError as exc:
            _add_issue(
                issues,
                field_path=f"{p_path}.id",
                expected="slug (letters, digits, '.', '-', '_')",
                got=raw_pid,
                message=exc.message,
                suggestion="id: plan",
            )
            continue
        p_label = f"phases[{phase_id}]"
        if phase_id in seen_phases:
            _add_issue(
                issues,
                field_path=f"{p_label}.id",
                expected="unique phase id",
                got=raw_pid,
                message=f"Duplicate phase id '{phase_id}' in pipeline.yml.",
                suggestion=f"Rename one of the '{phase_id}' phases to a unique id.",
            )
            continue
        seen_phases.add(phase_id)

        _warn_unknown_keys(raw_phase, PHASE_KEYS, p_label, warnings)
        p_title = _expect_str(raw_phase, "title", f"{p_label}.title", issues, default=phase_id, example=f"title: {phase_id.title()}")
        if not p_title:
            p_title = phase_id
        p_instr = _expect_str(
            raw_phase,
            "instructions",
            f"{p_label}.instructions",
            issues,
            default="",
            example='instructions: "Describe what this phase should accomplish."',
        )
        p_entry = _parse_gate(raw_phase.get("entry_gate"), f"{p_label}.entry_gate", issues, warnings)
        p_exit = _parse_gate(raw_phase.get("exit_gate"), f"{p_label}.exit_gate", issues, warnings)

        raw_steps = raw_phase.get("steps")
        steps: list[StepSpec] = []
        if raw_steps is not None and not isinstance(raw_steps, list):
            _add_issue(
                issues,
                field_path=f"{p_label}.steps",
                expected="YAML list of steps",
                got=raw_steps,
                message=f"'steps' in phase '{phase_id}' must be a list.",
                suggestion="steps:\n  - id: design\n    title: Solution Design",
            )
        elif isinstance(raw_steps, list):
            seen_steps: set[str] = set()
            for s_idx, raw_step in enumerate(raw_steps):
                s_path = f"{p_label}.steps[{s_idx}]"
                if not isinstance(raw_step, dict):
                    _add_issue(
                        issues,
                        field_path=s_path,
                        expected="YAML mapping with 'id'",
                        got=raw_step,
                        message=f"Every step in phase '{phase_id}' must be a YAML mapping.",
                        suggestion="steps:\n  - id: design\n    title: Solution Design",
                    )
                    continue
                raw_sid = raw_step.get("id")
                if not isinstance(raw_sid, str) or not raw_sid.strip():
                    _add_issue(
                        issues,
                        field_path=f"{s_path}.id",
                        expected="non-empty slug string",
                        got=raw_sid,
                        message=f"Every step in phase '{phase_id}' requires a non-empty string 'id'.",
                        suggestion="id: design",
                    )
                    continue
                try:
                    step_id = validate_slug(raw_sid, label="step id")
                except ValidationError as exc:
                    _add_issue(
                        issues,
                        field_path=f"{s_path}.id",
                        expected="slug (letters, digits, '.', '-', '_')",
                        got=raw_sid,
                        message=exc.message,
                        suggestion="id: design",
                    )
                    continue
                s_label = f"{p_label}.steps[{step_id}]"
                if step_id in seen_steps:
                    _add_issue(
                        issues,
                        field_path=f"{s_label}.id",
                        expected="unique step id within phase",
                        got=raw_sid,
                        message=f"Duplicate step id '{step_id}' in phase '{phase_id}'.",
                        suggestion=f"Rename one of the '{step_id}' steps to a unique id.",
                    )
                    continue
                seen_steps.add(step_id)

                _warn_unknown_keys(raw_step, STEP_KEYS, s_label, warnings)
                s_title = _expect_str(raw_step, "title", f"{s_label}.title", issues, default=step_id, example=f"title: {step_id.title()}")
                if not s_title:
                    s_title = step_id
                s_instr = _expect_str(
                    raw_step,
                    "instructions",
                    f"{s_label}.instructions",
                    issues,
                    default="",
                    example='instructions: "Describe the work for this step."',
                )
                s_agents = _expect_str_list(
                    raw_step,
                    "agents",
                    f"{s_label}.agents",
                    issues,
                    as_paths=True,
                    example_item="agents/reviewer.md",
                )
                s_skills = _expect_str_list(
                    raw_step,
                    "skills",
                    f"{s_label}.skills",
                    issues,
                    as_paths=True,
                    example_item="skills/design-skill.md",
                )
                s_req = _expect_bool(raw_step, "required", f"{s_label}.required", issues, default=True)
                s_entry = _parse_gate(raw_step.get("entry_gate"), f"{s_label}.entry_gate", issues, warnings)
                s_exit = _parse_gate(raw_step.get("exit_gate"), f"{s_label}.exit_gate", issues, warnings)
                steps.append(
                    StepSpec(
                        id=step_id,
                        title=s_title,
                        instructions=s_instr,
                        agents=s_agents,
                        skills=s_skills,
                        required=s_req,
                        entry_gate=s_entry,
                        exit_gate=s_exit,
                    )
                )

        phases.append(
            PhaseSpec(
                id=phase_id,
                title=p_title,
                instructions=p_instr,
                entry_gate=p_entry,
                exit_gate=p_exit,
                steps=steps,
            )
        )

    if issues:
        raise ValidationError(_format_issues_summary(issues), details={"issues": issues, "warnings": warnings})

    return PipelineSpec(version=version, name=name, phases=phases), warnings


# INFO: Parse and validate pipeline.yml text into a PipelineSpec.
def parse_pipeline_yaml(raw_text: str) -> PipelineSpec:
    spec, _ = parse_pipeline_yaml_with_warnings(raw_text)
    return spec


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
