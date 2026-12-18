"""Deterministic pre-hook runners including built-in workspace scan."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from kynes.constants import HIDDEN_DIR_NAME, IGNORED_DIRS
from kynes.core.gatekeeper import GateVerdict, run_shell_command

LANGUAGE_EXTENSIONS: dict[str, str] = {
    ".py": "Python",
    ".ts": "TypeScript",
    ".tsx": "TypeScript",
    ".js": "JavaScript",
    ".jsx": "JavaScript",
    ".go": "Go",
    ".rs": "Rust",
    ".java": "Java",
    ".kt": "Kotlin",
    ".cs": "C#",
    ".rb": "Ruby",
    ".php": "PHP",
    ".sql": "SQL",
    ".tf": "Terraform",
}

MANIFEST_FILES = frozenset(
    {
        "pyproject.toml",
        "setup.py",
        "requirements.txt",
        "package.json",
        "Cargo.toml",
        "go.mod",
        "pom.xml",
        "build.gradle",
        "Dockerfile",
        "docker-compose.yml",
        "compose.yaml",
    }
)


# INFO: Deterministically scan repository structure while skipping nested .kynes sub-roots.
def scan_workspace(repo_root: Path) -> dict[str, Any]:
    root = repo_root.resolve()
    languages: set[str] = set()
    manifests: list[str] = []
    source_count = 0

    for current, dirnames, filenames in os.walk(root):
        cur_path = Path(current)
        # Skip ignored dirs and any nested child directory that manages its own .kynes root.
        kept: list[str] = []
        for dname in sorted(dirnames):
            if dname in IGNORED_DIRS:
                continue
            if (cur_path / dname / HIDDEN_DIR_NAME).is_dir():
                continue
            kept.append(dname)
        dirnames[:] = kept

        for fname in sorted(filenames):
            fpath = cur_path / fname
            source_count += 1
            if fname in MANIFEST_FILES:
                manifests.append(fpath.relative_to(root).as_posix())
            lang = LANGUAGE_EXTENSIONS.get(fpath.suffix.lower())
            if lang:
                languages.add(lang)

    return {
        "project_type": "brownfield" if (source_count > 0 or manifests) else "greenfield",
        "has_git": (root / ".git").exists(),
        "source_file_count": source_count,
        "languages": sorted(languages),
        "manifests": sorted(manifests),
    }


# INFO: Format workspace scan findings into Markdown for the active phase folder.
def render_scan_markdown(scan: dict[str, Any], workflow_name: str) -> str:
    langs = ", ".join(scan["languages"]) or "None"
    manifests = ", ".join(f"`{m}`" for m in scan["manifests"]) or "None"
    return "\n".join(
        [
            f"# Workspace Scan ({workflow_name})",
            "",
            f"- **Type**: `{scan['project_type']}`",
            f"- **Git Present**: `{'yes' if scan['has_git'] else 'no'}`",
            f"- **Source Files**: `{scan['source_file_count']}`",
            f"- **Languages**: {langs}",
            f"- **Manifests**: {manifests}",
            "",
        ]
    )


# INFO: Execute deterministic pre_hooks (built-in 'scan' or shell commands) and return verdicts.
def run_pre_hooks(
    *,
    hooks: list[str],
    target: str,
    phase_id: str,
    workflow_name: str,
    repo_root: Path,
    docs_root: Path,
) -> tuple[bool, list[GateVerdict]]:
    verdicts: list[GateVerdict] = []
    for hook in hooks:
        if hook == "scan":
            summary = scan_workspace(repo_root)
            out_path = docs_root / phase_id / "workspace-scan.md"
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_text(render_scan_markdown(summary, workflow_name), encoding="utf-8")
            verdicts.append(
                GateVerdict(
                    gate_type="entry",
                    target=target,
                    check_name="pre_hook:scan",
                    passed=True,
                    exit_code=0,
                    message=f"Scanned workspace ({summary['project_type']}, {summary['source_file_count']} files).",
                )
            )
        else:
            code, output = run_shell_command(hook, repo_root)
            ok = code == 0
            verdicts.append(
                GateVerdict(
                    gate_type="entry",
                    target=target,
                    check_name=f"pre_hook:{hook}",
                    passed=ok,
                    exit_code=code,
                    message=f"Pre-hook passed: {hook}" if ok else f"Pre-hook failed (exit {code}): {hook}",
                    output_tail="" if ok else output,
                )
            )
            if not ok:
                return False, verdicts
    return True, verdicts
