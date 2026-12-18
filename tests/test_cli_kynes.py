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

            # Pipeline list & status render cleanly.
            self.assertEqual(self._run(runner, repo, ["pipeline", "list"]).exit_code, ExitCode.OK)
            self.assertEqual(self._run(runner, repo, ["status"]).exit_code, ExitCode.OK)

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

            self.assertEqual(self._run(runner, repo, ["config", "list"]).exit_code, ExitCode.OK)
            self.assertEqual(self._run(runner, repo, ["config", "get", "docs_dir"]).exit_code, ExitCode.OK)
            self.assertEqual(
                self._run(runner, repo, ["config", "set", "docs_dir", "my-docs"]).exit_code,
                ExitCode.OK,
            )
            self.assertTrue((repo / "my-docs/plan/design.md").is_file())

            # Second workflow + pipeline use + diff --pipeline + pipeline apply.
            self.assertEqual(self._run(runner, repo, ["init", "beta"]).exit_code, ExitCode.OK)
            self.assertEqual(self._run(runner, repo, ["pipeline", "use", "alpha"]).exit_code, ExitCode.OK)
            self.assertEqual(self._run(runner, repo, ["diff", "--pipeline"]).exit_code, ExitCode.OK)
            self.assertEqual(
                self._run(runner, repo, ["pipeline", "apply", "--strategy", "follow"]).exit_code,
                ExitCode.OK,
            )
