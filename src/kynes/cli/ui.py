"""Rich terminal presentation helpers for kynes."""

from __future__ import annotations

from typing import Any

from rich import box
from rich.console import Console
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from kynes.constants import CLI_NAME


# INFO: Render a consistent active-workflow header bar above command output.
def render_header(console: Console, workflow: str, phase: str | None = None, *, stale: bool = False) -> None:
    parts = [f"[bold cyan]{CLI_NAME}[/bold cyan]", f"workflow: [bold]{workflow}[/bold]"]
    if phase:
        parts.append(f"phase: [magenta]{phase}[/magenta]")
    if stale:
        parts.append("[bold yellow]\\[STALE][/bold yellow]")
    console.print(" | ".join(parts))


# INFO: Render memorable welcome panel after `kynes init`.
def render_init(console: Console, data: dict[str, Any]) -> None:
    table = Table.grid(padding=(0, 2))
    table.add_column(style="bold cyan")
    table.add_column()
    table.add_row("Workflow", data["workflow"])
    table.add_row("Active Phase", data["active_phase"])
    table.add_row("Pipeline File", data["pipeline_file"])
    table.add_row("Inputs Folder", data["inputs_dir"])
    table.add_row("Checkpoint", data["checkpoint_id"])

    panel = Panel(
        table,
        title=f"[bold green]{CLI_NAME.upper()} · AIDLC Workflow Initialized[/bold green]",
        subtitle=f"Run '{CLI_NAME} next' to begin",
        border_style="green",
        box=box.ROUNDED,
    )
    console.print(panel)
    for warn in data.get("entry_warnings", []):
        console.print(f"[yellow]! Prerequisite reminder:[/yellow] {warn}")


# INFO: Render overall pipeline progress, active phase steps, missing inputs, and gate readiness.
def render_status(console: Console, data: dict[str, Any]) -> None:
    render_header(console, data["workflow"], data["active_phase"], stale=data["stale"])
    console.print(f"[dim]Using pipeline: {data['pipeline_file']} (checkpoint {data['head_checkpoint']})[/dim]")

    phases = data.get("phases", [])
    if phases:
        p_done = data.get("phases_completed", 0)
        p_total = data.get("phases_total", len(phases))
        p_table = Table(
            title=f"Pipeline Progress ({p_done}/{p_total} phases completed)",
            box=box.ROUNDED,
            show_lines=False,
        )
        p_table.add_column("Phase", style="cyan", no_wrap=True)
        p_table.add_column("Title")
        p_table.add_column("Status", no_wrap=True)
        p_table.add_column("Steps", no_wrap=True)
        p_table.add_column("Stale", no_wrap=True)
        for ph in phases:
            marker = "* " if ph["active"] else "  "
            pst = ph["status"]
            p_color = {"completed": "green", "in_progress": "yellow"}.get(pst, "dim")
            p_table.add_row(
                f"{marker}{ph['id']}",
                ph["title"],
                f"[{p_color}]{pst}[/{p_color}]",
                f"{ph['steps_done']}/{ph['steps_total']}",
                "[yellow]yes[/yellow]" if ph["stale"] else "no",
            )
        console.print(p_table)

    if data.get("pipeline_complete"):
        console.print(Panel("[bold green]Pipeline complete — all phases sealed.[/bold green]", box=box.ROUNDED))
        return

    table = Table(title=f"Active Phase Steps ({data['active_phase']})", box=box.ROUNDED, show_lines=False)
    table.add_column("Step", style="cyan", no_wrap=True)
    table.add_column("Title")
    table.add_column("Required", no_wrap=True)
    table.add_column("Status", no_wrap=True)
    table.add_column("Notes")
    for step in data["steps"]:
        st = step["status"]
        color = {"completed": "green", "in_progress": "yellow", "skipped": "dim"}.get(st, "white")
        notes_text = "; ".join(n["text"] for n in step.get("notes", [])) or "-"
        table.add_row(
            step["id"],
            step["title"],
            "yes" if step["required"] else "optional",
            f"[{color}]{st}[/{color}]",
            notes_text,
        )
    console.print(table)

    if data["missing_inputs"]:
        console.print("[bold yellow]Missing Prerequisites:[/bold yellow]")
        for item in data["missing_inputs"]:
            console.print(f"  - {item}")

    wd = data["working_diff"]
    if not wd["is_clean"]:
        console.print(
            f"[dim]Unsaved changes since checkpoint: +{len(wd['added'])} ~{len(wd['modified'])} -{len(wd['deleted'])}[/dim]"
        )


# INFO: Render `kynes next` guidance, allowed inputs, and recommended commands.
def render_next(console: Console, data: dict[str, Any]) -> None:
    render_header(console, data["workflow"], data["active_phase"], stale=data.get("stale", False))
    console.print(f"[dim]Using pipeline: {data['pipeline_file']}[/dim]")
    if data.get("pipeline_complete"):
        console.print("[bold green]Pipeline complete — no further steps.[/bold green]")
        return

    step = data.get("current_step")
    if step:
        console.print(f"\n[bold]Current Step:[/bold] [cyan]{step['id']}[/cyan] ({step['status']})")
        if step.get("instructions"):
            console.print(f"[bold]Instructions:[/bold] {step['instructions']}")
        if step.get("agents"):
            console.print("[bold]Agents:[/bold]")
            for agent in step["agents"]:
                flag = "[green]OK[/green]" if agent["exists"] else "[yellow]MISSING[/yellow]"
                console.print(f"  - {agent['path']} ({flag})")
        if step.get("skills"):
            console.print("[bold]Skills:[/bold]")
            for skill in step["skills"]:
                flag = "[green]OK[/green]" if skill["exists"] else "[yellow]MISSING[/yellow]"
                console.print(f"  - {skill['path']} ({flag})")
        for note in step.get("notes", []):
            console.print(f"  [yellow]Note:[/yellow] {note['text']}")
    if data.get("allowed_inputs"):
        console.print("\n[bold]Declared Inputs:[/bold]")
        for inp in data["allowed_inputs"]:
            flag = "[green]OK[/green]" if inp["exists"] else "[red]MISSING[/red]"
            console.print(f"  - {inp['path']} ({flag})")

    console.print("\n[bold]Next Actions:[/bold]")
    for rec in data.get("recommended_actions", []):
        console.print(f"  -> {rec}")


# INFO: Render phase or pipeline diff output cleanly.
def render_diff(console: Console, data: dict[str, Any]) -> None:
    render_header(console, data["workflow"], data.get("active_phase"))
    if data["mode"] == "pipeline":
        console.print(f"[dim]Comparing pipeline: {data['pipeline_file']}[/dim]")
        if not data["has_changes"]:
            console.print("[green]No changes in pipeline.yml.[/green]")
            return
        for pid in data["added_phases"]:
            console.print(f"[green]+ added phase:[/green] {pid}")
        for pid in data["removed_phases"]:
            console.print(f"[red]- removed phase:[/red] {pid}")
        for mod in data["modified_phases"]:
            console.print(f"[yellow]~ modified phase:[/yellow] {mod['phase']}")
            for s in mod["added_steps"]:
                console.print(f"    [green]+ step:[/green] {s}")
            for s in mod["removed_steps"]:
                console.print(f"    [red]- step:[/red] {s}")
            for s in mod["changed_steps"]:
                console.print(f"    [yellow]~ step:[/yellow] {s}")
        return

    if data["is_clean"]:
        console.print("[green]No working file or context changes since last checkpoint.[/green]")
        return
    for p in data["added"]:
        console.print(f"[green]+ {p}[/green]")
    for p in data["modified"]:
        console.print(f"[yellow]~ {p}[/yellow]")
    for p in data["deleted"]:
        console.print(f"[red]- {p}[/red]")
    if data.get("active_context_changed"):
        console.print("[cyan]~ active-context.yaml updated[/cyan]")


# INFO: Render Git-style checkpoint history and gate-script evidence.
def render_history(console: Console, data: dict[str, Any]) -> None:
    render_header(console, data["workflow"])
    if "checkpoint" in data:
        cp = data["checkpoint"]
        console.print(f"[bold yellow]checkpoint {cp['id']}[/bold yellow] ({cp['event']})")
        console.print(f"Phase:  {cp['phase']}" + (f" / {cp['step']}" if cp.get("step") else ""))
        console.print(f"Date:   {cp['timestamp']}")
        console.print(f"\n    {cp['message']}\n")
        _render_verdicts(console, cp.get("gate_verdicts", []))
        fc = data["file_changes"]
        if any(fc.values()):
            console.print("[bold]Files Changed:[/bold]")
            for p in fc["added"]:
                console.print(f"  [green]+ {p}[/green]")
            for p in fc["modified"]:
                console.print(f"  [yellow]~ {p}[/yellow]")
            for p in fc["deleted"]:
                console.print(f"  [red]- {p}[/red]")
        return

    entries = data.get("entries", [])
    if not entries:
        console.print("[dim]No history checkpoints yet.[/dim]")
        return
    for item in entries:
        step_part = f"/{item['step']}" if item.get("step") else ""
        console.print(f"[bold yellow]checkpoint {item['id']}[/bold yellow] [cyan]({item['event']})[/cyan]")
        console.print(f"Phase: {item['phase']}{step_part}  |  Date: {item['timestamp']}")
        console.print(f"    {item['message']}")
        _render_verdicts(console, item.get("gate_verdicts", []), indent="    ")
        console.print()


# INFO: Render gate-verdict evidence lines with failure tail if present.
def _render_verdicts(console: Console, verdicts: list[dict[str, Any]], indent: str = "  ") -> None:
    for v in verdicts:
        badge = "[green]PASS[/green]" if v["passed"] else f"[red]FAIL (exit {v['exit_code']})[/red]"
        console.print(f"{indent}{badge} {v['gate_type']}:{v['check_name']} — {v['message']}")
        if v.get("output_tail"):
            console.print(Text(f"{indent}  output: {v['output_tail']}", style="dim"))


# INFO: Render Git-style append-only audit command log.
def render_audit(console: Console, data: dict[str, Any]) -> None:
    render_header(console, data["workflow"])
    events = data.get("events", [])
    if not events:
        console.print("[dim]No audit records yet.[/dim]")
        return
    table = Table(title="Command Audit Ledger", box=box.ROUNDED)
    table.add_column("Timestamp", style="dim", no_wrap=True)
    table.add_column("Command", style="cyan", no_wrap=True)
    table.add_column("Outcome", no_wrap=True)
    table.add_column("Summary")
    for ev in events:
        outcome = "[green]OK[/green]" if ev["ok"] else "[red]FAIL[/red]"
        table.add_row(ev["timestamp"], ev["command"], outcome, ev.get("summary", ""))
    console.print(table)


# INFO: Render phases table for `kynes phase list`.
def render_phase_list(console: Console, data: dict[str, Any]) -> None:
    render_header(console, data["workflow"])
    table = Table(title="Pipeline Phases", box=box.ROUNDED)
    table.add_column("Phase", style="cyan", no_wrap=True)
    table.add_column("Title")
    table.add_column("Status", no_wrap=True)
    table.add_column("Steps", no_wrap=True)
    table.add_column("Stale", no_wrap=True)
    for ph in data["phases"]:
        prefix = "* " if ph["active"] else "  "
        st = ph["status"]
        color = {"completed": "green", "in_progress": "yellow"}.get(st, "dim")
        table.add_row(
            f"{prefix}{ph['id']}",
            ph["title"],
            f"[{color}]{st}[/{color}]",
            f"{ph['steps_done']}/{ph['steps_total']}",
            "[yellow]yes[/yellow]" if ph["stale"] else "no",
        )
    console.print(table)


# INFO: Render steps table for `kynes step list`.
def render_step_list(console: Console, data: dict[str, Any]) -> None:
    render_header(console, data["workflow"], data["phase"])
    table = Table(title=f"Steps in '{data['phase']}'", box=box.ROUNDED)
    table.add_column("Step", style="cyan", no_wrap=True)
    table.add_column("Title")
    table.add_column("Required", no_wrap=True)
    table.add_column("Status", no_wrap=True)
    table.add_column("Notes", no_wrap=True)
    for st in data["steps"]:
        table.add_row(
            st["id"],
            st["title"],
            "yes" if st["required"] else "optional",
            st["status"],
            str(st["notes_count"]),
        )
    console.print(table)


# INFO: Render workflows table for `kynes pipeline list`.
def render_pipeline_list(console: Console, data: dict[str, Any]) -> None:
    table = Table(title="Available Workflows", box=box.ROUNDED)
    table.add_column("Workflow", style="cyan", no_wrap=True)
    table.add_column("Active Phase", no_wrap=True)
    table.add_column("State", no_wrap=True)
    for wf in data["workflows"]:
        mark = "* " if wf["active"] else "  "
        state_lbl = "[green]complete[/green]" if wf["pipeline_complete"] else "active"
        table.add_row(f"{mark}{wf['workflow']}", str(wf["active_phase"]), state_lbl)
    if not data["workflows"]:
        console.print("[dim]No valid workflows found in .kynes/workflows/.[/dim]")
        return
    console.print(table)
