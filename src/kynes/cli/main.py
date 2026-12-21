"""Click CLI entrypoint for `kynes`."""

from __future__ import annotations

import json
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Sequence

import click
from rich.console import Console

from kynes.cli.ui import (
    render_audit,
    render_diff,
    render_header,
    render_history,
    render_init,
    render_next,
    render_phase_list,
    render_pipeline_list,
    render_status,
    render_step_list,
)
from kynes.constants import APP_VERSION, CLI_NAME, DEFAULT_DOCS_DIR
from kynes.engine.service import KynesEngine
from kynes.errors import ExitCode, KynesError


@dataclass
class CliContext:
    """Shared CLI runtime flags and console writer."""

    repo_path: Path | None
    json_mode: bool
    console: Console


# INFO: Return shared Click option decorator for `--json` on subcommands too.
def json_option(func: Callable[..., Any]) -> Callable[..., Any]:
    return click.option(
        "--json",
        "sub_json",
        is_flag=True,
        default=False,
        help="Emit machine-readable JSON output.",
    )(func)


# INFO: Print a unified JSON envelope to stdout.
def _emit_json(payload: dict[str, Any]) -> None:
    click.echo(json.dumps(payload, indent=2, ensure_ascii=False))


# INFO: Execute a CLI action, handle KynesError codes, audit commands, and render output.
def _execute(
    cli_ctx: CliContext,
    command_name: str,
    action: Callable[[], dict[str, Any]],
    render: Callable[[dict[str, Any]], None],
    *,
    audit_engine: Callable[[], KynesEngine | None] | None = None,
    sub_json: bool = False,
) -> None:
    use_json = cli_ctx.json_mode or sub_json
    try:
        data = action()
    except KynesError as exc:
        if audit_engine is not None:
            try:
                eng = audit_engine()
                if eng is not None:
                    eng.record_audit(command_name, False, exc.message)
            except Exception:
                pass
        if use_json:
            _emit_json({"ok": False, "command": command_name, "error": exc.to_dict()})
        else:
            cli_ctx.console.print(f"[red]Error ({exc.code}):[/red] {exc.message}")
            issues = exc.details.get("issues", [])
            for issue in issues:
                cli_ctx.console.print(
                    f"  [red]- {issue.get('field')}:[/red] {issue.get('message')} "
                    f"[dim](expected: {issue.get('expected')}; got: {issue.get('got')})[/dim]"
                )
                suggestion = issue.get("suggestion", "")
                if suggestion:
                    cli_ctx.console.print("    [yellow]Try:[/yellow]")
                    for line in suggestion.splitlines():
                        cli_ctx.console.print(f"      [cyan]{line}[/cyan]")
            for warn in exc.details.get("warnings", []):
                cli_ctx.console.print(f"  [yellow]! Warning:[/yellow] {warn}")
            verdicts = exc.details.get("verdicts", [])
            for v in verdicts:
                if not v.get("passed"):
                    cli_ctx.console.print(f"  [red]- {v.get('check_name')}:[/red] {v.get('message')}")
                    if v.get("output_tail"):
                        cli_ctx.console.print(f"    {v['output_tail']}")
            if exc.details.get("pipeline_diff"):
                pd = exc.details["pipeline_diff"]
                cli_ctx.console.print(
                    f"  [yellow]Pipeline changes:[/yellow] +{pd.get('added_phases', [])} "
                    f"-{pd.get('removed_phases', [])}"
                )
        raise SystemExit(int(exc.exit_code)) from exc

    if audit_engine is not None:
        try:
            eng = audit_engine()
            if eng is not None:
                eng.record_audit(command_name, True)
        except Exception:
            pass

    if use_json:
        _emit_json({"ok": True, "command": command_name, "data": data})
    else:
        render(data)


@click.group(
    context_settings={"help_option_names": ["-h", "--help"]},
    help=f"{CLI_NAME}: Deterministic AIDLC ledger, gatekeeper, and context CLI.",
)
@click.version_option(version=APP_VERSION, prog_name=CLI_NAME)
@click.option("-C", "--repo", "repo_path", type=click.Path(path_type=Path), default=None, help="Run against repository PATH.")
@click.option("--json", "json_mode", is_flag=True, default=False, help="Emit machine-readable JSON output.")
@click.pass_context
# INFO: Initialize shared CLI runtime flags and Rich console.
def cli(ctx: click.Context, repo_path: Path | None, json_mode: bool) -> None:
    """Initialize CLI runtime context."""
    ctx.obj = CliContext(
        repo_path=repo_path.resolve() if repo_path else None,
        json_mode=json_mode,
        console=Console(),
    )


# INFO: Return helper that opens the active KynesEngine for the configured repo_path.
def _open(cli_ctx: CliContext) -> KynesEngine:
    return KynesEngine.open_active(cli_ctx.repo_path)


@cli.command("init")
@click.argument("workflow")
@click.option("--pipeline", "pipeline_path", type=click.Path(exists=True, path_type=Path), default=None, help="Custom pipeline.yml template path.")
@click.option("--docs-dir", default=DEFAULT_DOCS_DIR, show_default=True, help="Relative deliverables directory.")
@json_option
@click.pass_obj
# INFO: Initialize a new workflow inside `.kynes/workflows/<workflow>/`.
def init_cmd(cli_ctx: CliContext, workflow: str, pipeline_path: Path | None, docs_dir: str, sub_json: bool) -> None:
    """Initialize a new isolated AIDLC workflow."""
    holder: list[KynesEngine] = []

    # INFO: Create workflow repository and capture engine for audit logging.
    def run() -> dict[str, Any]:
        target_root = cli_ctx.repo_path or Path.cwd()
        eng, data = KynesEngine.init(target_root, workflow, pipeline_path=pipeline_path, docs_dir=docs_dir)
        holder.append(eng)
        return data

    _execute(
        cli_ctx,
        "init",
        run,
        lambda data: render_init(cli_ctx.console, data),
        audit_engine=lambda: holder[0] if holder else None,
        sub_json=sub_json,
    )


@cli.command("status")
@json_option
@click.pass_obj
# INFO: Show active workflow, phase/step status, missing inputs, and pending gates.
def status_cmd(cli_ctx: CliContext, sub_json: bool) -> None:
    """Show active workflow, phase/step status, and gate readiness."""
    _execute(
        cli_ctx,
        "status",
        lambda: _open(cli_ctx).status(),
        lambda data: render_status(cli_ctx.console, data),
        audit_engine=lambda: _open(cli_ctx),
        sub_json=sub_json,
    )


@cli.command("next")
@json_option
@click.pass_obj
# INFO: Return next action and token-scoped active phase/step context.
def next_cmd(cli_ctx: CliContext, sub_json: bool) -> None:
    """Show next action and token-scoped active context."""
    _execute(
        cli_ctx,
        "next",
        lambda: _open(cli_ctx).next(),
        lambda data: render_next(cli_ctx.console, data),
        audit_engine=lambda: _open(cli_ctx),
        sub_json=sub_json,
    )


@cli.command("diff")
@click.option("--pipeline", "pipeline_only", is_flag=True, help="Compare changes in pipeline.yml only.")
@json_option
@click.pass_obj
# INFO: Show phase deliverable changes or pipeline.yml changes (`--pipeline`).
def diff_cmd(cli_ctx: CliContext, pipeline_only: bool, sub_json: bool) -> None:
    """Compare working phase deliverables or pipeline.yml changes."""
    _execute(
        cli_ctx,
        "diff",
        lambda: _open(cli_ctx).diff(pipeline_only=pipeline_only),
        lambda data: render_diff(cli_ctx.console, data),
        audit_engine=lambda: _open(cli_ctx),
        sub_json=sub_json,
    )


@cli.command("history")
@click.argument("checkpoint_id", required=False, default=None)
@click.option("-n", "--limit", default=20, show_default=True, type=int, help="Max checkpoints per page.")
@click.option("--offset", default=0, show_default=True, type=int, help="Number of newest checkpoints to skip.")
@click.option("--all", "show_all", is_flag=True, default=False, help="Show all checkpoints without paging.")
@json_option
@click.pass_obj
# INFO: Display Git-style checkpoint history and gate-script verdicts (newest first).
def history_cmd(
    cli_ctx: CliContext,
    checkpoint_id: str | None,
    limit: int,
    offset: int,
    show_all: bool,
    sub_json: bool,
) -> None:
    """View auto-checkpoints and gate-script verdicts (newest first)."""
    use_json = cli_ctx.json_mode or sub_json
    if checkpoint_id is not None or use_json or not sys.stdin.isatty():
        eff_limit = 0 if show_all else limit
        _execute(
            cli_ctx,
            "history",
            lambda: _open(cli_ctx).history(checkpoint_id, limit=eff_limit, offset=offset),
            lambda data: render_history(cli_ctx.console, data),
            audit_engine=lambda: _open(cli_ctx),
            sub_json=sub_json,
        )
        return

    # Interactive TTY pager: git-log style scroll (Enter/Space for older entries, q to quit).
    def run_paged() -> dict[str, Any]:
        page = _open(cli_ctx).history(None, limit=0, offset=offset)
        if not page.get("entries"):
            render_history(cli_ctx.console, page)
            return page
        with cli_ctx.console.pager(styles=True):
            render_history(cli_ctx.console, page)
        return page

    _execute(
        cli_ctx,
        "history",
        run_paged,
        lambda _data: None,
        audit_engine=lambda: _open(cli_ctx),
        sub_json=sub_json,
    )


@cli.command("audit")
@click.option("-n", "--limit", default=50, show_default=True, type=int, help="Max audit records per page.")
@click.option("--offset", default=0, show_default=True, type=int, help="Number of newest records to skip.")
@click.option("--all", "show_all", is_flag=True, default=False, help="Show all audit records without paging.")
@json_option
@click.pass_obj
# INFO: View append-only ledger of all past CLI commands run (newest first).
def audit_cmd(cli_ctx: CliContext, limit: int, offset: int, show_all: bool, sub_json: bool) -> None:
    """View raw past CLI commands ledger (newest first)."""
    use_json = cli_ctx.json_mode or sub_json
    if use_json or not sys.stdin.isatty():
        eff_limit = 0 if show_all else limit
        _execute(
            cli_ctx,
            "audit",
            lambda: _open(cli_ctx).audit(limit=eff_limit, offset=offset),
            lambda data: render_audit(cli_ctx.console, data),
            audit_engine=lambda: _open(cli_ctx),
            sub_json=sub_json,
        )
        return

    # Interactive TTY pager: git-log style scroll (Enter/Space for older entries, q to quit).
    def run_paged() -> dict[str, Any]:
        page = _open(cli_ctx).audit(limit=0, offset=offset)
        if not page.get("events"):
            render_audit(cli_ctx.console, page)
            return page
        with cli_ctx.console.pager(styles=True):
            render_audit(cli_ctx.console, page)
        return page

    _execute(
        cli_ctx,
        "audit",
        run_paged,
        lambda _data: None,
        audit_engine=lambda: _open(cli_ctx),
        sub_json=sub_json,
    )


@cli.command("rollback")
@click.argument("checkpoint_id")
@json_option
@click.pass_obj
# INFO: Non-destructively rewind deliverables, state, and active-context.yaml to checkpoint_id.
def rollback_cmd(cli_ctx: CliContext, checkpoint_id: str, sub_json: bool) -> None:
    """Rewind deliverables and state to an earlier checkpoint."""

    # INFO: Render rollback confirmation and pipeline mismatch notice if applicable.
    def render(data: dict[str, Any]) -> None:
        render_header(cli_ctx.console, data["workflow"], data["active_phase"])
        cli_ctx.console.print(
            f"[green]Rolled back[/green] to {data['rolled_back_to']} (new checkpoint {data['new_checkpoint_id']})."
        )
        if data.get("pipeline_differs_from_checkpoint"):
            cli_ctx.console.print(
                "[yellow]Note:[/yellow] pipeline.yml differs from that checkpoint. Run 'kynes pipeline apply' to choose a strategy (reset, revert, overlap, or refresh)."
            )

    _execute(
        cli_ctx,
        "rollback",
        lambda: _open(cli_ctx).rollback(checkpoint_id),
        render,
        audit_engine=lambda: _open(cli_ctx),
        sub_json=sub_json,
    )


@cli.group("phase")
# INFO: Group for phase lifecycle commands.
def phase_group() -> None:
    """Manage workflow phases."""


@phase_group.command("list")
@json_option
@click.pass_obj
# INFO: List all phases in the active workflow.
def phase_list_cmd(cli_ctx: CliContext, sub_json: bool) -> None:
    """List phases and their status."""
    _execute(
        cli_ctx,
        "phase.list",
        lambda: _open(cli_ctx).phase_list(),
        lambda data: render_phase_list(cli_ctx.console, data),
        audit_engine=lambda: _open(cli_ctx),
        sub_json=sub_json,
    )


@phase_group.command("inspect")
@click.argument("phase_id", required=False, default=None)
@json_option
@click.pass_obj
# INFO: Inspect details, steps, gates, and handoff metadata of a phase.
def phase_inspect_cmd(cli_ctx: CliContext, phase_id: str | None, sub_json: bool) -> None:
    """Inspect a phase and its gate status."""

    # INFO: Render phase inspection details.
    def render(data: dict[str, Any]) -> None:
        render_header(cli_ctx.console, data["workflow"], data["id"], stale=data["stale"])
        cli_ctx.console.print(f"Title: {data['title']} | Status: {data['status']}")
        if data.get("instructions"):
            cli_ctx.console.print(f"Instructions: {data['instructions']}")
        if data.get("handoff_file"):
            cli_ctx.console.print(f"Handoff: {data['handoff_file']}")
        for st in data["steps"]:
            cli_ctx.console.print(f"  - {st['id']}: {st['status']}")

    _execute(
        cli_ctx,
        "phase.inspect",
        lambda: _open(cli_ctx).phase_inspect(phase_id),
        render,
        audit_engine=lambda: _open(cli_ctx),
        sub_json=sub_json,
    )


@phase_group.command("approve")
@json_option
@click.pass_obj
# INFO: Verify exit gate, enforce interactive [y/N] TTY confirmation, seal handoff.json, and advance.
def phase_approve_cmd(cli_ctx: CliContext, sub_json: bool) -> None:
    """Approve current phase [y/N] and advance to next phase."""
    use_json = cli_ctx.json_mode or sub_json

    # INFO: Render phase approval summary.
    def render(data: dict[str, Any]) -> None:
        render_header(cli_ctx.console, data["workflow"], data.get("next_phase") or data["approved_phase"])
        cli_ctx.console.print(
            f"[green]Approved phase '{data['approved_phase']}'[/green] -> sealed {data['handoff_file']} "
            f"(checkpoint {data['checkpoint_id']})"
        )
        if data.get("next_phase"):
            cli_ctx.console.print(f"Entered next phase: [magenta]{data['next_phase']}[/magenta]")
        else:
            cli_ctx.console.print("[bold green]Pipeline complete![/bold green]")
        for warn in data.get("entry_warnings", []):
            cli_ctx.console.print(f"[yellow]! Prerequisite reminder:[/yellow] {warn}")

    _execute(
        cli_ctx,
        "phase.approve",
        lambda: _open(cli_ctx).phase_approve(
            is_tty=sys.stdin.isatty(),
            json_mode=use_json,
            confirm_fn=lambda msg: click.confirm(msg, default=False),
        ),
        render,
        audit_engine=lambda: _open(cli_ctx),
        sub_json=sub_json,
    )


@phase_group.command("switch")
@click.argument("phase_id")
@json_option
@click.pass_obj
# INFO: Switch active cursor back to an earlier or already-started phase.
def phase_switch_cmd(cli_ctx: CliContext, phase_id: str, sub_json: bool) -> None:
    """Switch active cursor to an earlier or started phase."""
    _execute(
        cli_ctx,
        "phase.switch",
        lambda: _open(cli_ctx).phase_switch(phase_id),
        lambda data: cli_ctx.console.print(
            f"[magenta]Switched phase:[/magenta] {data['previous_phase']} -> {data['active_phase']}"
        ),
        audit_engine=lambda: _open(cli_ctx),
        sub_json=sub_json,
    )


@cli.group("step")
# INFO: Group for step lifecycle commands.
def step_group() -> None:
    """Manage steps inside a phase."""


@step_group.command("list")
@click.option("--phase", "phase_id", default=None, help="Filter steps by phase ID.")
@json_option
@click.pass_obj
# INFO: List steps in the active or given phase.
def step_list_cmd(cli_ctx: CliContext, phase_id: str | None, sub_json: bool) -> None:
    """List steps in a phase."""
    _execute(
        cli_ctx,
        "step.list",
        lambda: _open(cli_ctx).step_list(phase_id),
        lambda data: render_step_list(cli_ctx.console, data),
        audit_engine=lambda: _open(cli_ctx),
        sub_json=sub_json,
    )


@step_group.command("inspect")
@click.argument("step_id")
@json_option
@click.pass_obj
# INFO: Inspect details, deliverables, gate checks, and notes for a step.
def step_inspect_cmd(cli_ctx: CliContext, step_id: str, sub_json: bool) -> None:
    """Inspect a step's details, inputs, deliverables, and notes."""

    # INFO: Render step inspection summary.
    def render(data: dict[str, Any]) -> None:
        render_header(cli_ctx.console, data["workflow"], data["phase"])
        cli_ctx.console.print(f"[bold cyan]{data['phase']}/{data['id']}[/bold cyan] - {data['title']} ({data['status']})")
        if data.get("instructions"):
            cli_ctx.console.print(f"Instructions: {data['instructions']}")
        for agent in data.get("agents", []):
            state = "[green]present[/green]" if agent["exists"] else "[yellow]missing[/yellow]"
            cli_ctx.console.print(f"  Agent: {agent['path']} ({state})")
        for skill in data.get("skills", []):
            state = "[green]present[/green]" if skill["exists"] else "[yellow]missing[/yellow]"
            cli_ctx.console.print(f"  Skill: {skill['path']} ({state})")
        for art in data.get("exit_required_files", []):
            state = "[green]present[/green]" if art["exists"] else "[yellow]missing[/yellow]"
            cli_ctx.console.print(f"  Required File: {art['path']} ({state})")
        for note in data.get("notes", []):
            cli_ctx.console.print(f"  Note \\[{note['timestamp']}]: {note['text']}")

    _execute(
        cli_ctx,
        "step.inspect",
        lambda: _open(cli_ctx).step_inspect(step_id),
        render,
        audit_engine=lambda: _open(cli_ctx),
        sub_json=sub_json,
    )


@step_group.command("enter")
@click.argument("step_id")
@json_option
@click.pass_obj
# INFO: Enter a step (runs entry_gate + pre_hooks and creates auto-checkpoint).
def step_enter_cmd(cli_ctx: CliContext, step_id: str, sub_json: bool) -> None:
    """Enter a step (optional before step exit)."""
    _execute(
        cli_ctx,
        "step.enter",
        lambda: _open(cli_ctx).step_enter(step_id),
        lambda data: cli_ctx.console.print(
            f"[cyan]Entered {data['phase']}/{data['step']}[/cyan] (checkpoint {data['checkpoint_id']})"
        ),
        audit_engine=lambda: _open(cli_ctx),
        sub_json=sub_json,
    )


@step_group.command("exit")
@click.argument("step_id")
@json_option
@click.pass_obj
# INFO: Exit a step (auto-runs entry if pending, verifies exit_gate, auto-checkpoints).
def step_exit_cmd(cli_ctx: CliContext, step_id: str, sub_json: bool) -> None:
    """Complete a step after passing exit gates."""
    _execute(
        cli_ctx,
        "step.exit",
        lambda: _open(cli_ctx).step_exit(step_id),
        lambda data: cli_ctx.console.print(
            f"[green]Completed {data['phase']}/{data['step']}[/green] (checkpoint {data['checkpoint_id']})"
        ),
        audit_engine=lambda: _open(cli_ctx),
        sub_json=sub_json,
    )


@step_group.command("skip")
@click.argument("step_id")
@json_option
@click.pass_obj
# INFO: Skip an optional step.
def step_skip_cmd(cli_ctx: CliContext, step_id: str, sub_json: bool) -> None:
    """Skip an optional step."""
    _execute(
        cli_ctx,
        "step.skip",
        lambda: _open(cli_ctx).step_skip(step_id),
        lambda data: cli_ctx.console.print(
            f"[yellow]Skipped {data['phase']}/{data['step']}[/yellow] (checkpoint {data['checkpoint_id']})"
        ),
        audit_engine=lambda: _open(cli_ctx),
        sub_json=sub_json,
    )


@step_group.command("note")
@click.argument("step_id")
@click.option("-m", "--message", required=True, help="Note text.")
@json_option
@click.pass_obj
# INFO: Attach a review note to a step.
def step_note_cmd(cli_ctx: CliContext, step_id: str, message: str, sub_json: bool) -> None:
    """Attach a review note to a step."""
    _execute(
        cli_ctx,
        "step.note",
        lambda: _open(cli_ctx).step_note(step_id, message),
        lambda data: cli_ctx.console.print(f"[cyan]Added note[/cyan] to {data['phase']}/{data['step']}."),
        audit_engine=lambda: _open(cli_ctx),
        sub_json=sub_json,
    )


@cli.group("pipeline")
# INFO: Group for workflow discovery, switching, and pipeline.yml updates.
def pipeline_group() -> None:
    """Manage workflows and pipeline.yml updates."""


@pipeline_group.command("list")
@json_option
@click.pass_obj
# INFO: List valid workflows under `.kynes/workflows/`.
def pipeline_list_cmd(cli_ctx: CliContext, sub_json: bool) -> None:
    """List valid workflows."""
    _execute(
        cli_ctx,
        "pipeline.list",
        lambda: KynesEngine.pipeline_list(cli_ctx.repo_path),
        lambda data: render_pipeline_list(cli_ctx.console, data),
        sub_json=sub_json,
    )


@pipeline_group.command("use")
@click.argument("workflow")
@json_option
@click.pass_obj
# INFO: Validate and switch `.kynes/CURRENT` to another workflow.
def pipeline_use_cmd(cli_ctx: CliContext, workflow: str, sub_json: bool) -> None:
    """Switch active workflow pointer."""
    _execute(
        cli_ctx,
        "pipeline.use",
        lambda: KynesEngine.pipeline_use(workflow, cli_ctx.repo_path),
        lambda data: cli_ctx.console.print(
            f"[green]Active workflow:[/green] [bold]{data['workflow']}[/bold] (phase={data['active_phase']})"
        ),
        audit_engine=lambda: _open(cli_ctx),
        sub_json=sub_json,
    )


@pipeline_group.command("validate")
@json_option
@click.pass_obj
# INFO: Validate pipeline.yml schema types, paths, and unknown-key warnings.
def pipeline_validate_cmd(cli_ctx: CliContext, sub_json: bool) -> None:
    """Validate pipeline.yml schema and report actionable suggestions."""

    # INFO: Render validation success and any non-blocking warnings.
    def render(data: dict[str, Any]) -> None:
        cli_ctx.console.print(
            f"[green]Valid pipeline.yml[/green] ({data['pipeline_file']}, phases={len(data['phases'])})."
        )
        for warn in data.get("warnings", []):
            cli_ctx.console.print(f"  [yellow]! Warning:[/yellow] {warn}")

    _execute(
        cli_ctx,
        "pipeline.validate",
        lambda: _open(cli_ctx).pipeline_validate(),
        render,
        audit_engine=lambda: _open(cli_ctx),
        sub_json=sub_json,
    )


@pipeline_group.command("apply")
@click.option(
    "--strategy",
    type=click.Choice(["reset", "revert", "overlap", "refresh"], case_sensitive=False),
    default=None,
    help="Migration strategy for modified pipeline.yml.",
)
@json_option
@click.pass_obj
# INFO: Apply or resolve edits made to pipeline.yml.
def pipeline_apply_cmd(cli_ctx: CliContext, strategy: str | None, sub_json: bool) -> None:
    """Apply or revert manual edits to pipeline.yml."""
    use_json = cli_ctx.json_mode or sub_json

    # INFO: Prompt user interactively to resolve pipeline.yml changes.
    def interactive_choose(diff_info: dict[str, Any]) -> str:
        cli_ctx.console.print("[yellow]pipeline.yml was modified:[/yellow]")
        cli_ctx.console.print(
            f"  Added phases: {diff_info['added_phases']} | Removed phases: {diff_info['removed_phases']}"
        )
        return click.prompt(
            "Choose action",
            type=click.Choice(["reset", "revert", "overlap", "refresh"], case_sensitive=False),
            default="revert",
        )

    # INFO: Render pipeline apply summary, notices, and any non-blocking warnings.
    def render(data: dict[str, Any]) -> None:
        if not data["changed"]:
            cli_ctx.console.print("[green]pipeline.yml is already up to date.[/green]")
        else:
            cli_ctx.console.print(f"[green]Applied pipeline.yml[/green] (strategy={data['strategy']}).")
            removed = data.get("removed_phase_folders", [])
            if removed:
                cli_ctx.console.print(
                    f"  [dim]Removed orphaned phase folder(s):[/dim] {', '.join(removed)}"
                )
            if data.get("notice"):
                cli_ctx.console.print(f"  [bold yellow]Note:[/bold yellow] {data['notice']}")
        for warn in data.get("warnings", []):
            cli_ctx.console.print(f"  [yellow]! Warning:[/yellow] {warn}")

    _execute(
        cli_ctx,
        "pipeline.apply",
        lambda: _open(cli_ctx).pipeline_apply(
            strategy=strategy,
            choose_fn=None if (use_json or not sys.stdin.isatty()) else interactive_choose,
        ),
        render,
        audit_engine=lambda: _open(cli_ctx),
        sub_json=sub_json,
    )


# INFO: Programmatic CLI entrypoint returning integer exit code.
def main(argv: Sequence[str] | None = None) -> int:
    try:
        cli.main(args=list(argv) if argv is not None else None, prog_name=CLI_NAME, standalone_mode=False)
        return int(ExitCode.OK)
    except SystemExit as exc:
        code = exc.code
        return int(code) if isinstance(code, int) else (1 if code else 0)
    except click.ClickException as exc:
        exc.show()
        return exc.exit_code
    except click.Abort:
        return int(ExitCode.ERROR)
