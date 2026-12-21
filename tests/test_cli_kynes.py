"""End-to-end Click CLI tests for `kynes` terminal and `--json` output."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from click.testing import CliRunner

from kynes.cli.main import cli
from kynes.errors import ExitCode


class CliKynesTests(unittest.TestCase):
    """Covers CLI commands, JSON envelopes, TTY confirmation, and logs."""

    # INFO: Invoke kynes CLI inside repo_path and return Click Result.
    def _run(self, runner: CliRunner, repo: Path, args: list[str], input_text: str | None = None):
        return runner.invoke(cli, ["-C", str(repo), *args], input=input_text)

    # INFO: Verify init, status, next --json, step exit, history, and audit end-to-end.
    def test_cli_json_and_human_flow(self) -> None:
        runner = CliRunner()
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)

            res_init = self._run(runner, repo, ["init", "story-1"])
            self.assertEqual(res_init.exit_code, ExitCode.OK, res_init.output)
            self.assertIn("story-1", res_init.output)

            res_next = self._run(runner, repo, ["--json", "next"])
            self.assertEqual(res_next.exit_code, ExitCode.OK, res_next.output)
            payload = json.loads(res_next.output)
            self.assertTrue(payload["ok"])
            self.assertEqual(payload["data"]["active_phase"], "plan")
            self.assertEqual(payload["data"]["current_step"]["id"], "design")

            # Missing deliverable blocks step exit cleanly with exit code 2.
            res_fail = self._run(runner, repo, ["--json", "step", "exit", "design"])
            self.assertEqual(res_fail.exit_code, ExitCode.GATE_BLOCKED)

            # Create deliverable and complete step.
            design_path = repo / ".kynes/workflows/story-1/plan/design.md"
            design_path.write_text("# Design\n", encoding="utf-8")
            res_step = self._run(runner, repo, ["step", "exit", "design"])
            self.assertEqual(res_step.exit_code, ExitCode.OK, res_step.output)

            # --json phase approve must be blocked even when exit gate passes.
            res_app = self._run(runner, repo, ["--json", "phase", "approve"])
            self.assertEqual(res_app.exit_code, ExitCode.GATE_BLOCKED)

            # History and audit commands succeed and show expected records.
            res_hist = self._run(runner, repo, ["history"])
            self.assertEqual(res_hist.exit_code, ExitCode.OK, res_hist.output)
            self.assertIn("checkpoint", res_hist.output)

            res_audit = self._run(runner, repo, ["audit"])
            self.assertEqual(res_audit.exit_code, ExitCode.OK, res_audit.output)
            self.assertIn("step.exit", res_audit.output)

            # Pipeline list & status render cleanly with overall phase progress and active-phase steps only.
            self.assertEqual(self._run(runner, repo, ["pipeline", "list"]).exit_code, ExitCode.OK)
            res_status = self._run(runner, repo, ["status"])
            self.assertEqual(res_status.exit_code, ExitCode.OK)
            self.assertIn("Pipeline Progress (0/2 phases completed)", res_status.output)
            self.assertIn("Active Phase Steps (plan)", res_status.output)
            status_data = json.loads(self._run(runner, repo, ["--json", "status"]).output)["data"]
            self.assertEqual(status_data["phases_completed"], 0)
            self.assertEqual(status_data["phases_total"], 2)
            self.assertEqual([p["id"] for p in status_data["phases"]], ["plan", "build"])
            self.assertEqual([s["id"] for s in status_data["steps"]], ["design"])

    # INFO: Verify phase/step inspect, diff, pipeline use/apply, rollback, and config CLI commands.
    def test_cli_remaining_commands(self) -> None:
        runner = CliRunner()
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            self.assertEqual(self._run(runner, repo, ["init", "alpha"]).exit_code, ExitCode.OK)
            self.assertEqual(self._run(runner, repo, ["phase", "list"]).exit_code, ExitCode.OK)
            self.assertEqual(self._run(runner, repo, ["phase", "inspect"]).exit_code, ExitCode.OK)
            self.assertEqual(self._run(runner, repo, ["step", "list"]).exit_code, ExitCode.OK)
            self.assertEqual(self._run(runner, repo, ["step", "inspect", "design"]).exit_code, ExitCode.OK)
            self.assertEqual(
                self._run(runner, repo, ["step", "note", "design", "-m", "Check schema"]).exit_code,
                ExitCode.OK,
            )
            self.assertEqual(self._run(runner, repo, ["step", "enter", "design"]).exit_code, ExitCode.OK)

            design_path = repo / ".kynes/workflows/alpha/plan/design.md"
            design_path.write_text("# Draft\n", encoding="utf-8")
            self.assertEqual(self._run(runner, repo, ["diff"]).exit_code, ExitCode.OK)
            res_exit = self._run(runner, repo, ["--json", "step", "exit", "design"])
            self.assertEqual(res_exit.exit_code, ExitCode.OK)
            cp_id = json.loads(res_exit.output)["data"]["checkpoint_id"]

            self.assertEqual(self._run(runner, repo, ["history", cp_id]).exit_code, ExitCode.OK)
            design_path.write_text("# Broken\n", encoding="utf-8")
            self.assertEqual(self._run(runner, repo, ["step", "enter", "design"]).exit_code, ExitCode.OK)
            self.assertEqual(self._run(runner, repo, ["rollback", cp_id]).exit_code, ExitCode.OK)
            self.assertEqual(design_path.read_text(encoding="utf-8"), "# Draft\n")

            # kynes config has been removed; config.yaml must not exist.
            self.assertNotEqual(self._run(runner, repo, ["config", "list"]).exit_code, ExitCode.OK)
            self.assertFalse((repo / ".kynes/workflows/alpha/config.yaml").exists())

            # Second workflow + pipeline use + diff --pipeline + pipeline apply.
            self.assertEqual(self._run(runner, repo, ["init", "beta", "--docs-dir", "beta-docs"]).exit_code, ExitCode.OK)
            self.assertTrue((repo / "beta-docs/inputs").is_dir())
            self.assertFalse((repo / ".kynes/workflows/beta/config.yaml").exists())
            self.assertEqual(self._run(runner, repo, ["pipeline", "use", "alpha"]).exit_code, ExitCode.OK)
            self.assertEqual(self._run(runner, repo, ["diff", "--pipeline"]).exit_code, ExitCode.OK)
            self.assertEqual(
                self._run(runner, repo, ["pipeline", "apply", "--strategy", "reset"]).exit_code,
                ExitCode.OK,
            )

    # INFO: Verify pipeline validate, agents/skills folders in next --json, and invalid-edit fallback.
    def test_pipeline_validate_agents_skills_and_fallback(self) -> None:
        runner = CliRunner()
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            self.assertEqual(self._run(runner, repo, ["init", "val-wf"]).exit_code, ExitCode.OK)
            wf_dir = repo / ".kynes/workflows/val-wf"
            self.assertTrue((wf_dir / "agents").is_dir())
            self.assertTrue((wf_dir / "skills").is_dir())
            self.assertTrue((wf_dir / "inputs").is_dir())

            # Validate default pipeline succeeds cleanly.
            res_val = self._run(runner, repo, ["--json", "pipeline", "validate"])
            self.assertEqual(res_val.exit_code, ExitCode.OK, res_val.output)
            self.assertTrue(json.loads(res_val.output)["data"]["valid"])

            # Break pipeline.yml: pipeline validate & apply must fail with structured issues,
            # while status/next continue using the previous valid pipeline.
            pipeline_file = wf_dir / "pipeline.yml"
            pipeline_file.write_text(
                "version: 1\nname: broken\nphases:\n  - id: plan\n    exit_gate:\n      required_files: plan/a.md\n",
                encoding="utf-8",
            )
            res_bad = self._run(runner, repo, ["--json", "pipeline", "validate"])
            self.assertEqual(res_bad.exit_code, ExitCode.ERROR)
            bad_payload = json.loads(res_bad.output)
            self.assertIn("issues", bad_payload["error"]["details"])

            res_apply_bad = self._run(runner, repo, ["--json", "pipeline", "apply", "--strategy", "reset"])
            self.assertEqual(res_apply_bad.exit_code, ExitCode.ERROR)
            # Even revert must be blocked while pipeline.yml is invalid.
            res_apply_nc_bad = self._run(runner, repo, ["--json", "pipeline", "apply", "--strategy", "revert"])
            self.assertEqual(res_apply_nc_bad.exit_code, ExitCode.ERROR)

            # Previous valid pipeline is still used across status/next without crashing.
            res_status = self._run(runner, repo, ["--json", "status"])
            self.assertEqual(res_status.exit_code, ExitCode.OK, res_status.output)
            self.assertEqual(json.loads(res_status.output)["data"]["active_phase"], "plan")

            # Valid pipeline with agents & skills surfaces them in next --json.
            (wf_dir / "agents/reviewer.md").write_text("# Reviewer\n", encoding="utf-8")
            (wf_dir / "skills/design.md").write_text("# Skill\n", encoding="utf-8")
            pipeline_file.write_text(
                """
version: 1
name: with-skills
phases:
  - id: plan
    title: Plan
    steps:
      - id: design
        title: Design
        agents:
          - agents/reviewer.md
        skills:
          - skills/design.md
""",
                encoding="utf-8",
            )
            self.assertEqual(
                self._run(runner, repo, ["pipeline", "apply", "--strategy", "overlap"]).exit_code,
                ExitCode.OK,
            )
            res_next = self._run(runner, repo, ["--json", "next"])
            self.assertEqual(res_next.exit_code, ExitCode.OK, res_next.output)
            step = json.loads(res_next.output)["data"]["current_step"]
            self.assertEqual(step["agents"][0]["exists"], True)
            self.assertEqual(step["skills"][0]["exists"], True)

    # INFO: Verify history and audit return newest-first entries with limit/offset/--all pagination metadata.
    def test_history_and_audit_newest_first_pagination(self) -> None:
        runner = CliRunner()
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            self.assertEqual(self._run(runner, repo, ["init", "pg-wf"]).exit_code, ExitCode.OK)
            self.assertEqual(self._run(runner, repo, ["step", "enter", "design"]).exit_code, ExitCode.OK)
            (repo / ".kynes/workflows/pg-wf/plan/design.md").write_text("# Design\n", encoding="utf-8")
            self.assertEqual(self._run(runner, repo, ["step", "exit", "design"]).exit_code, ExitCode.OK)

            h_p1 = json.loads(self._run(runner, repo, ["--json", "history", "-n", "1", "--offset", "0"]).output)["data"]
            h_p2 = json.loads(self._run(runner, repo, ["--json", "history", "-n", "1", "--offset", "1"]).output)["data"]
            self.assertEqual(h_p1["total"], 3)
            self.assertTrue(h_p1["has_more"])
            self.assertEqual(h_p1["entries"][0]["event"], "step_exit")
            self.assertEqual(h_p2["entries"][0]["event"], "step_enter")

            h_all = json.loads(self._run(runner, repo, ["--json", "history", "--all"]).output)["data"]
            self.assertEqual(len(h_all["entries"]), 3)
            self.assertFalse(h_all["has_more"])

            a_p1 = json.loads(self._run(runner, repo, ["--json", "audit", "-n", "2", "--offset", "0"]).output)["data"]
            self.assertTrue(a_p1["has_more"])
            # Most recent recorded command before this audit call was history.
            self.assertEqual(a_p1["events"][0]["command"], "history")
