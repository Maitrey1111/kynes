"""Tests for pipeline YAML parsing, portability checks, and gatekeeper evaluation."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from kynes.core.gatekeeper import evaluate_entry_gate, evaluate_exit_gate, tail_lines
from kynes.core.pipeline import (
    FileSpec,
    GateSpec,
    SchemaRule,
    default_pipeline_yaml,
    diff_pipelines,
    parse_pipeline_yaml,
    parse_pipeline_yaml_with_warnings,
)
from kynes.core.utils import safe_rel_path, validate_slug
from kynes.errors import ValidationError


class PipelineAndGateTests(unittest.TestCase):
    """Covers pure pipeline parsing, path validation, and gate evaluation."""

    # INFO: Verify default pipeline YAML parses into 2 phases: plan and build.
    def test_default_two_phase_pipeline(self) -> None:
        spec = parse_pipeline_yaml(default_pipeline_yaml())
        self.assertEqual(spec.phase_ids(), ["plan", "build"])
        self.assertEqual([s.id for s in spec.phases[0].steps], ["design"])
        self.assertEqual([s.id for s in spec.phases[1].steps], ["implement"])

    # INFO: Verify absolute and traversal paths are rejected for cross-PC portability.
    def test_portability_path_guards(self) -> None:
        self.assertEqual(safe_rel_path("inputs\\domain.md"), "inputs/domain.md")
        with self.assertRaises(ValidationError):
            safe_rel_path("C:\\Users\\alice\\doc.md")
        with self.assertRaises(ValidationError):
            safe_rel_path("/etc/passwd")
        with self.assertRaises(ValidationError):
            safe_rel_path("../outside.md")
        with self.assertRaises(ValidationError):
            validate_slug("bad/name")

    # INFO: Verify entry gate returns actionable missing-file reminders pointing to inputs/.
    def test_entry_gate_missing_input_reminder(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            docs_root = Path(tmp)
            gate = GateSpec(
                required_files=[
                    FileSpec(path="inputs/business-domain.md", description="Business rules")
                ]
            )
            ok, verdicts = evaluate_entry_gate(
                target="plan",
                gate=gate,
                docs_root=docs_root,
                docs_display_prefix=".kynes/workflows/demo/",
            )
            self.assertFalse(ok)
            self.assertIn(".kynes/workflows/demo/inputs/business-domain.md", verdicts[0].missing_items[0])

            inputs_dir = docs_root / "inputs"
            inputs_dir.mkdir(parents=True, exist_ok=True)
            (inputs_dir / "business-domain.md").write_text("Domain glossary", encoding="utf-8")
            ok2, _ = evaluate_entry_gate(target="plan", gate=gate, docs_root=docs_root)
            self.assertTrue(ok2)

    # INFO: Verify exit gate validates schema_valid rules, verify_scripts exit code, and 30-line output cap.
    def test_exit_gate_schema_and_script_tail(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "plan").mkdir()
            (root / "plan/spec.json").write_text('{"title": "ok"}', encoding="utf-8")

            long_out = "\n".join(f"line-{i}" for i in range(45))
            self.assertEqual(len(tail_lines(long_out).splitlines()), 30)
            self.assertIn("line-44", tail_lines(long_out))
            self.assertNotIn("line-0\n", tail_lines(long_out))

            gate = GateSpec(
                required_files=[FileSpec(path="plan/spec.json")],
                schema_valid=[SchemaRule(path="plan/spec.json", format="json", required_keys=["title"])],
                scripts=['python -c "import sys; print(\'fail-detail\'); sys.exit(1)"'],
            )
            ok, verdicts = evaluate_exit_gate(
                target="plan",
                gate=gate,
                docs_root=root,
                repo_root=root,
                run_scripts=True,
            )
            self.assertFalse(ok)
            script_v = verdicts[-1]
            self.assertEqual(script_v.exit_code, 1)
            self.assertIn("fail-detail", script_v.output_tail)

    # INFO: Verify diff_pipelines detects added, removed, and modified phases.
    def test_diff_pipelines(self) -> None:
        old = parse_pipeline_yaml(default_pipeline_yaml())
        new = parse_pipeline_yaml(
            """
version: 1
name: custom
phases:
  - id: plan
    title: Plan Updated
    steps:
      - id: design
        title: Solution Design
  - id: verify
    title: Verify
    steps: []
"""
        )
        diff = diff_pipelines(old, new)
        self.assertTrue(diff["has_changes"])
        self.assertEqual(diff["added_phases"], ["verify"])
        self.assertEqual(diff["removed_phases"], ["build"])
        self.assertEqual(diff["overlapping_phases"], ["plan"])

    # INFO: Verify strict single-pass schema validation emits template suggestions instead of char iteration.
    def test_strict_validation_collects_all_issues_with_suggestions(self) -> None:
        bad_yml = """
version: "one"
name: demo
phases:
  - id: construction
    title: Construction
    instructions:
      - step 1
      - step 2
    exit_gate:
      required_files: construction/design.md
      scripts: pytest -q
    steps:
      - id: build
        title: Build
        required: "false"
        agents: agents/dev.md
        skills: skills/python.md
"""
        with self.assertRaises(ValidationError) as ctx:
            parse_pipeline_yaml(bad_yml)
        issues = ctx.exception.details.get("issues", [])
        fields = {item["field"] for item in issues}
        self.assertIn("version", fields)
        self.assertIn("phases[construction].instructions", fields)
        self.assertIn("phases[construction].exit_gate.required_files", fields)
        self.assertIn("phases[construction].exit_gate.scripts", fields)
        self.assertIn("phases[construction].steps[build].required", fields)
        self.assertIn("phases[construction].steps[build].agents", fields)
        self.assertIn("phases[construction].steps[build].skills", fields)
        req_issue = next(i for i in issues if i["field"].endswith("exit_gate.required_files"))
        self.assertIn("- construction/design.md", req_issue["suggestion"])
        self.assertNotIn("Absolute paths", req_issue["message"])

    # INFO: Verify unknown and renamed keys emit non-blocking warnings with hints.
    def test_unknown_and_renamed_keys_warn_only(self) -> None:
        yml = """
version: 1
name: warn-test
extra_top: true
phases:
  - id: plan
    title: Plan
    exit_gate:
      required_artifacts:
        - plan/doc.md
    steps:
      - id: s1
        title: Step 1
        skill: skills/foo.md
"""
        spec, warnings = parse_pipeline_yaml_with_warnings(yml)
        self.assertEqual(spec.phase_ids(), ["plan"])
        joined = "\n".join(warnings)
        self.assertIn("extra_top", joined)
        self.assertIn("required_files", joined)
        self.assertIn("Did you mean 'skills'?", joined)
