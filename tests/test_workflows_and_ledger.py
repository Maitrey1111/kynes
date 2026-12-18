"""Integration tests for KynesEngine multi-workflow ledger, gates, rollback, and portability."""

from __future__ import annotations

import json
import shutil
import tempfile
import unittest
from pathlib import Path

from kynes.engine.service import KynesEngine
from kynes.errors import GateBlockedError, PipelineChangedError, ValidationError


class WorkflowAndLedgerTests(unittest.TestCase):
    """Covers workflow isolation, gates, handoff, rollback, pipeline guard, and config migration."""

    # INFO: Verify init creates .kynes layout, updates .gitignore, and skips nested .kynes in scan.
    def test_init_gitignore_and_nested_scan_isolation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".git").mkdir()
            (root / "app.py").write_text("print('hi')\n", encoding="utf-8")

            # Nested sub-project with its own .kynes must be ignored by parent scan.
            sub = root / "sub_service"
            sub.mkdir()
            (sub / "sub.ts").write_text("export const x = 1;\n", encoding="utf-8")
            KynesEngine.init(sub, "sub-wf")

            eng, info = KynesEngine.init(root, "main-wf")
            self.assertEqual(info["active_phase"], "plan")
            self.assertIn(".kynes/", (root / ".gitignore").read_text(encoding="utf-8"))

            scan_md = (eng.store.wf_dir / "plan/workspace-scan.md").read_text(encoding="utf-8")
            self.assertIn("Python", scan_md)
            self.assertNotIn("TypeScript", scan_md)

    # INFO: Verify multi-workflow discovery ignores invalid folders and supports cross-PC copy.
    def test_multi_workflow_and_cross_pc_copy(self) -> None:
        with tempfile.TemporaryDirectory() as pc1, tempfile.TemporaryDirectory() as pc2:
            r1, r2 = Path(pc1), Path(pc2)
            eng1, _ = KynesEngine.init(r1, "wf-one")
            (eng1.store.wf_dir / "plan/design.md").write_text("# Design\n", encoding="utf-8")
            eng1.step_exit("design")

            KynesEngine.init(r1, "wf-two")
            # Invalid folder without pipeline.yml should be hidden from pipeline list.
            (r1 / ".kynes/workflows/junk-folder").mkdir(parents=True)

            listed = KynesEngine.pipeline_list(r1)
            names = [w["workflow"] for w in listed["workflows"]]
            self.assertEqual(names, ["wf-one", "wf-two"])

            # Copy wf-one to PC2 and resume seamlessly.
            KynesEngine.init(r2, "starter")
            shutil.copytree(r1 / ".kynes/workflows/wf-one", r2 / ".kynes/workflows/wf-one")
            res = KynesEngine.pipeline_use("wf-one", r2)
            self.assertEqual(res["workflow"], "wf-one")
            resumed = KynesEngine.open_active(r2)
            self.assertEqual(resumed.step_inspect("design")["status"], "completed")

    # INFO: Verify full 2-phase lifecycle, optional step enter, TTY [y/N] guard, handoff.json, and completion.
    def test_full_lifecycle_tty_guard_and_handoff(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            eng, _ = KynesEngine.init(root, "auth")

            # Add review note and verify it appears in next() token-scoped payload.
            eng.step_note("design", "Keep token payload minimal")
            nxt = eng.next()
            self.assertEqual(nxt["current_step"]["notes"][0]["text"], "Keep token payload minimal")

            # Step exit without calling step enter works when entry gate passes.
            (eng.store.wf_dir / "plan/design.md").write_text("# Auth Design\n", encoding="utf-8")
            eng.step_exit("design")

            # Headless / non-TTY phase approve must be blocked.
            with self.assertRaises(GateBlockedError) as ctx:
                eng.phase_approve(is_tty=False, json_mode=True, confirm_fn=lambda _: True)
            self.assertTrue(ctx.exception.details.get("requires_human_confirmation"))

            # Interactive TTY approval seals handoff.json and enters build.
            res = eng.phase_approve(is_tty=True, json_mode=False, confirm_fn=lambda _: True)
            self.assertEqual(res["next_phase"], "build")
            handoff_path = eng.store.wf_dir / "plan/handoff.json"
            self.assertTrue(handoff_path.is_file())
            handoff = json.loads(handoff_path.read_text(encoding="utf-8"))
            self.assertEqual(handoff["phase"], "plan")
            self.assertEqual(len(handoff["artifacts"]), 1)

            # Finish build phase and verify final next() boundary guard.
            (eng.store.wf_dir / "build/summary.md").write_text("# Built\n", encoding="utf-8")
            eng.step_exit("implement")
            final_res = eng.phase_approve(is_tty=True, json_mode=False, confirm_fn=lambda _: True)
            self.assertTrue(final_res["pipeline_complete"])
            self.assertTrue(eng.next()["pipeline_complete"])

    # INFO: Verify upstream edit triggers stale flag and phase_switch blocks jumping ahead.
    def test_stale_detection_and_phase_switch_guards(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            eng, _ = KynesEngine.init(root, "stale-test")
            with self.assertRaises(GateBlockedError):
                eng.phase_switch("build")

            (eng.store.wf_dir / "plan/design.md").write_text("v1\n", encoding="utf-8")
            eng.step_exit("design")
            eng.phase_approve(is_tty=True, json_mode=False, confirm_fn=lambda _: True)

            # Edit sealed plan deliverable directly on disk while active phase is build.
            (eng.store.wf_dir / "plan/design.md").write_text("v2 edited\n", encoding="utf-8")
            st = eng.status()
            self.assertTrue(st["stale"])

            # Switching back to plan is allowed.
            sw = eng.phase_switch("plan")
            self.assertEqual(sw["active_phase"], "plan")

    # INFO: Verify fixed pipeline.yml hash guard and follow/keep/map strategies.
    def test_fixed_pipeline_guard_and_apply_strategies(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            eng, _ = KynesEngine.init(root, "pipe-guard")
            (eng.store.wf_dir / "plan/design.md").write_text("v1\n", encoding="utf-8")
            eng.step_exit("design")
            eng.phase_approve(is_tty=True, json_mode=False, confirm_fn=lambda _: True)

            # Edit pipeline.yml to completely different phases (A -> B).
            new_yml = """
version: 1
name: restructured
phases:
  - id: a
    title: Phase A
    steps: []
  - id: b
    title: Phase B
    steps: []
"""
            eng.store.pipeline_file.write_text(new_yml, encoding="utf-8")
            with self.assertRaises(PipelineChangedError):
                eng.status()

            diff = eng.diff(pipeline_only=True)
            self.assertEqual(diff["added_phases"], ["a", "b"])
            applied = eng.pipeline_apply(strategy="follow")
            self.assertEqual(applied["active_phase"], "a")

    # INFO: Verify rollback blocks at root, rewinds deliverables, and leaves edited pipeline.yml intact.
    def test_rollback_guards_and_preserves_pipeline_yml(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            eng, init_info = KynesEngine.init(root, "rb-test")

            # Cannot rollback at initial root checkpoint.
            with self.assertRaises(ValidationError):
                eng.rollback(init_info["checkpoint_id"])

            design_file = eng.store.wf_dir / "plan/design.md"
            design_file.write_text("first version\n", encoding="utf-8")
            cp_exit = eng.step_exit("design")["checkpoint_id"]

            design_file.write_text("second bad version\n", encoding="utf-8")
            eng.step_enter("design")  # creates another checkpoint with bad content

            # Edit pipeline.yml too; rollback must NOT overwrite pipeline.yml.
            eng.store.pipeline_file.write_text(
                eng.store.pipeline_file.read_text(encoding="utf-8") + "\n# user edit\n",
                encoding="utf-8",
            )
            rb = eng.rollback(cp_exit)
            self.assertEqual(design_file.read_text(encoding="utf-8"), "first version\n")
            self.assertTrue(rb["pipeline_differs_from_checkpoint"])
            self.assertIn("# user edit", eng.store.pipeline_file.read_text(encoding="utf-8"))

    # INFO: Verify changing docs_dir migrates files without losing active pipeline state.
    def test_config_set_docs_dir_auto_migrates(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            eng, _ = KynesEngine.init(root, "mig")
            (eng.store.wf_dir / "inputs/domain.md").write_text("Domain\n", encoding="utf-8")
            (eng.store.wf_dir / "plan/design.md").write_text("Design\n", encoding="utf-8")
            eng.step_exit("design")

            res = eng.config_set("docs_dir", "custom-docs")
            self.assertIn("plan/design.md", res["moved_files"])
            self.assertTrue((root / "custom-docs/plan/design.md").is_file())
            self.assertTrue((root / "custom-docs/inputs/domain.md").is_file())
            self.assertEqual(eng.step_inspect("design")["status"], "completed")
