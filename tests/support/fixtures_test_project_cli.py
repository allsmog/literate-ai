"""Shared test fixtures extracted from test_project_cli."""

from __future__ import annotations

import io
import json
import re
import shutil
from pathlib import Path

from literate_ai.cli import main
from tests.support.root_parent_adapter import root_parent_for_fixture_project

REPO_ROOT = Path(__file__).resolve().parents[2]


def invoke(*arguments: str) -> tuple[int, dict[str, object]]:
    output = io.StringIO()
    errors = io.StringIO()
    with root_parent_for_fixture_project(arguments):
        status = main(arguments, stdout=output, stderr=errors)
    content = output.getvalue() if status == 0 else errors.getvalue()
    if not content:
        content = output.getvalue() or errors.getvalue()
    try:
        return status, json.loads(content)
    except json.JSONDecodeError as exc:
        raise AssertionError(f"non-JSON CLI output ({status=}): {content!r}") from exc


def copy_generation_catalogs(target: Path) -> None:
    root = (
        target / "litai"
        if (target / "litai" / "literate.project.json").is_file()
        else target
    )
    shutil.copytree(
        REPO_ROOT / "skills" / "specification-to-source",
        root / "skills" / "specification-to-source",
        dirs_exist_ok=True,
    )
    shutil.copytree(
        REPO_ROOT / "skills" / "agent" / "swift-toolchain-prerequisite",
        root / "skills" / "agent" / "swift-toolchain-prerequisite",
        dirs_exist_ok=True,
    )
    shutil.copytree(
        REPO_ROOT / "skills" / "agent" / "select-nvidia-accelerated-stack",
        root / "skills" / "agent" / "select-nvidia-accelerated-stack",
        dirs_exist_ok=True,
    )
    shutil.copy2(
        REPO_ROOT / "workflows" / "sample-host.md",
        root / "workflows" / "sample-host.md",
    )
    shutil.copy2(
        REPO_ROOT / "routing" / "sample-host.json",
        root / "routing" / "sample-host.json",
    )


def copy_hello_component(target: Path) -> Path:
    root = (
        target / "litai"
        if (target / "litai" / "literate.project.json").is_file()
        else target
    )
    component = root / "samples" / "hello-component"
    if not component.is_dir():
        shutil.copytree(REPO_ROOT / "samples" / "hello-component", component)
    for generated_lock in component.glob("component.*.json"):
        generated_lock.unlink()
    return component


def refresh_authority_review(target: Path) -> None:
    from literate_ai.projects import ProjectConfigurationStore

    context = ProjectConfigurationStore.context(target)
    manifest = json.loads(context.manifest_path.read_text())
    documents = sorted(
        path
        for root in manifest["documentation_roots"]
        for path in (target / root).rglob("*.md")
    )
    assert documents
    marker = re.compile(
        r"<!--\s*literate-ai:authority-reviewed sha256:[0-9a-f]{64}\s*-->"
    )
    selected = next(
        (
            path
            for path in documents
            if marker.search(path.read_text(encoding="utf-8"))
            or "<!-- literate-ai:authority-review-pending -->"
            in path.read_text(encoding="utf-8")
        ),
        documents[0],
    )
    content = selected.read_text(encoding="utf-8")
    if marker.search(content):
        content = marker.sub("<!-- literate-ai:authority-review-pending -->", content)
    elif "<!-- literate-ai:authority-review-pending -->" not in content:
        content += "\n<!-- literate-ai:authority-review-pending -->\n"
    selected.write_text(content, encoding="utf-8")
    status, envelope = invoke("project", "documentation-review", str(target))
    assert status == 0, envelope
    expected = envelope["result"]["expected_marker"]
    selected.write_text(
        selected.read_text(encoding="utf-8").replace(
            "<!-- literate-ai:authority-review-pending -->", expected
        ),
        encoding="utf-8",
    )
