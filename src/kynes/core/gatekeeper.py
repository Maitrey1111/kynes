"""Deterministic entry/exit gate evaluation, schema checks, and script runners."""

from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from kynes.constants import MAX_SCRIPT_ERROR_LINES
from kynes.core.pipeline import GateSpec, SchemaRule


@dataclass(frozen=True)
class GateVerdict:
    """Single deterministic check result stored in history as gate evidence."""

    gate_type: str  # "entry" | "exit"
    target: str     # e.g. "plan" or "plan/design"
    check_name: str
    passed: bool
    exit_code: int = 0
    message: str = ""
    missing_items: list[str] = field(default_factory=list)
    output_tail: str = ""

    # INFO: Serialize GateVerdict into a dictionary for JSON and history logs.
    def to_dict(self) -> dict[str, Any]:
        return {
            "gate_type": self.gate_type,
            "target": self.target,
            "check_name": self.check_name,
            "passed": self.passed,
            "exit_code": self.exit_code,
            "message": self.message,
            "missing_items": list(self.missing_items),
            "output_tail": self.output_tail,
        }

    @classmethod
    # INFO: Deserialize a dictionary into a GateVerdict instance.
    def from_dict(cls, data: dict[str, Any]) -> GateVerdict:
        return cls(
            gate_type=str(data.get("gate_type", "exit")),
            target=str(data.get("target", "")),
            check_name=str(data.get("check_name", "")),
            passed=bool(data.get("passed", False)),
            exit_code=int(data.get("exit_code", 0 if data.get("passed") else 1)),
            message=str(data.get("message", "")),
            missing_items=[str(x) for x in data.get("missing_items", [])],
            output_tail=str(data.get("output_tail", "")),
        )


# INFO: Return up to the last max_lines lines of combined script output.
def tail_lines(text: str, max_lines: int = MAX_SCRIPT_ERROR_LINES) -> str:
    lines = [line.rstrip() for line in text.strip().splitlines()]
    if len(lines) <= max_lines:
        return "\n".join(lines)
    return "\n".join(lines[-max_lines:])


# INFO: Execute a deterministic verification command and return exit code and tailed output.
def run_shell_command(command: str, cwd: Path) -> tuple[int, str]:
    result = subprocess.run(
        command,
        cwd=str(cwd),
        shell=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    combined = "\n".join(part for part in (result.stdout, result.stderr) if part.strip())
    return result.returncode, tail_lines(combined)


# INFO: Validate an artifact file against JSON, YAML, or Markdown structure rules.
def validate_schema_file(file_path: Path, rule: SchemaRule) -> tuple[bool, str]:
    if not file_path.is_file():
        return False, f"File not found for schema validation: '{rule.path}'."
    raw = file_path.read_text(encoding="utf-8")
    if not raw.strip():
        return False, f"File is empty: '{rule.path}'."

    if rule.format == "json":
        try:
            data = json.loads(raw)
        except json.JSONDecodeError as exc:
            return False, f"Invalid JSON in '{rule.path}': {exc}"
        if rule.required_keys:
            if not isinstance(data, dict):
                return False, f"Expected JSON object in '{rule.path}'."
            missing = [k for k in rule.required_keys if k not in data]
            if missing:
                return False, f"Missing JSON key(s) in '{rule.path}': {', '.join(missing)}"
        return True, f"JSON schema valid for '{rule.path}'."

    if rule.format == "yaml":
        try:
            data = yaml.safe_load(raw)
        except yaml.YAMLError as exc:
            return False, f"Invalid YAML in '{rule.path}': {exc}"
        if rule.required_keys:
            if not isinstance(data, dict):
                return False, f"Expected YAML mapping in '{rule.path}'."
            missing = [k for k in rule.required_keys if k not in data]
            if missing:
                return False, f"Missing YAML key(s) in '{rule.path}': {', '.join(missing)}"
        return True, f"YAML schema valid for '{rule.path}'."

    headings = {line.strip() for line in raw.splitlines() if line.lstrip().startswith("#")}
    missing_h = [h for h in rule.required_headings if h not in headings]
    if missing_h:
        return False, f"Missing Markdown heading(s) in '{rule.path}': {', '.join(missing_h)}"
    return True, f"Markdown structure valid for '{rule.path}'."


# INFO: Evaluate entry gate prerequisites (required inputs present and non-empty).
def evaluate_entry_gate(
    *,
    target: str,
    gate: GateSpec,
    docs_root: Path,
    docs_display_prefix: str = "",
) -> tuple[bool, list[GateVerdict]]:
    if not gate.required_inputs:
        return True, [
            GateVerdict(
                gate_type="entry",
                target=target,
                check_name="required_inputs",
                passed=True,
                exit_code=0,
                message="No prerequisite input files required.",
            )
        ]

    missing: list[str] = []
    for item in gate.required_inputs:
        candidate = docs_root / item.path
        shown_path = f"{docs_display_prefix}{item.path}" if docs_display_prefix else item.path
        desc = f" ({item.description})" if item.description else ""
        if not candidate.is_file():
            missing.append(f"Place missing file at '{shown_path}'{desc}")
        elif candidate.stat().st_size == 0:
            missing.append(f"Prerequisite file is empty at '{shown_path}'{desc}")

    passed = len(missing) == 0
    verdict = GateVerdict(
        gate_type="entry",
        target=target,
        check_name="required_inputs",
        passed=passed,
        exit_code=0 if passed else 1,
        message=(
            "All prerequisite input files are present."
            if passed
            else f"Missing {len(missing)} prerequisite input(s)."
        ),
        missing_items=missing,
    )
    return passed, [verdict]


# INFO: Evaluate exit gate deliverables, schemas, and deterministic verify_scripts.
def evaluate_exit_gate(
    *,
    target: str,
    gate: GateSpec,
    docs_root: Path,
    repo_root: Path,
    docs_display_prefix: str = "",
    run_scripts: bool = True,
) -> tuple[bool, list[GateVerdict]]:
    verdicts: list[GateVerdict] = []

    missing_artifacts: list[str] = []
    for rel in gate.required_artifacts:
        candidate = docs_root / rel
        shown = f"{docs_display_prefix}{rel}" if docs_display_prefix else rel
        if not candidate.is_file():
            missing_artifacts.append(f"{shown} (missing)")
        elif candidate.stat().st_size == 0:
            missing_artifacts.append(f"{shown} (empty)")

    art_ok = len(missing_artifacts) == 0
    verdicts.append(
        GateVerdict(
            gate_type="exit",
            target=target,
            check_name="required_artifacts",
            passed=art_ok,
            exit_code=0 if art_ok else 1,
            message=(
                "All required deliverable artifacts exist and are non-empty."
                if art_ok
                else f"Missing or empty deliverable(s): {', '.join(missing_artifacts)}"
            ),
            missing_items=missing_artifacts,
        )
    )

    for rule in gate.schema_valid:
        ok, msg = validate_schema_file(docs_root / rule.path, rule)
        verdicts.append(
            GateVerdict(
                gate_type="exit",
                target=target,
                check_name=f"schema:{rule.path}",
                passed=ok,
                exit_code=0 if ok else 1,
                message=msg,
                missing_items=[] if ok else [rule.path],
            )
        )

    if run_scripts:
        for script in gate.verify_scripts:
            code, output = run_shell_command(script, repo_root)
            passed = code == 0
            verdicts.append(
                GateVerdict(
                    gate_type="exit",
                    target=target,
                    check_name=f"script:{script}",
                    passed=passed,
                    exit_code=code,
                    message=(
                        f"Script passed (exit 0): {script}"
                        if passed
                        else f"Script failed (exit {code}): {script}"
                    ),
                    output_tail="" if passed else output,
                )
            )
    elif gate.verify_scripts:
        verdicts.append(
            GateVerdict(
                gate_type="exit",
                target=target,
                check_name="verify_scripts",
                passed=True,
                exit_code=0,
                message=f"{len(gate.verify_scripts)} verification script(s) configured (runs on exit/approve).",
            )
        )

    return all(v.passed for v in verdicts), verdicts
