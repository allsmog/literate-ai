"""Shared real catalog/lock fixture; no execution or validation trust supplied."""

import json
import shutil
import tempfile
from pathlib import Path

from literate_ai.adapters.repository_lineage import FilesystemRepositoryLineageStore
from literate_ai.contracts import (
    ProjectDefinition,
    RepositoryLineage,
    RepositoryParentSelection,
)
from literate_ai.projects import LoadedProject
from tests.support.fixtures_test_cli_component_locks import _run
from tests.support.fixtures_test_component_lock_planning import _fixture


def initialize_current_component_lock_fixture(case, *, canonical_project=False):
    temporary = tempfile.TemporaryDirectory()
    case.addCleanup(temporary.cleanup)
    case.root = Path(temporary.name).resolve()
    if canonical_project:
        from literate_ai.adapters.project_initialization import (
            FilesystemProjectInitializationAdapter,
        )
        from literate_ai.contracts import ProjectInitializationOrigin

        case.root = case.root / "project"
        FilesystemProjectInitializationAdapter(
            standard_binding_provider=lambda: None,
            initialization_origin_provider=lambda: ProjectInitializationOrigin(
                "https://example.test/framework.git", "a" * 40, "literate-ai", "1.4.0"
            ),
        ).initialize(
            case.root,
            flavor_selectors=("+python", "+macos"),
            source_intelligence_provider="none",
            empty=True,
            parent_selection=RepositoryParentSelection.root(),
        )
    if canonical_project:
        catalog = Path(temporary.name).resolve() / "catalog"
        _fixture(catalog)
        framework_root = (
            case.root / "litai"
            if (case.root / "litai" / "literate.project.json").is_file()
            else case.root
        )
        fw_prefix = "" if framework_root == case.root else "litai/"
        onboarding = (framework_root / "SKILL.md").read_bytes()
        shutil.copytree(catalog, framework_root, dirs_exist_ok=True)
        (framework_root / "SKILL.md").write_bytes(onboarding)
        case.component, flavors = (
            framework_root / "greeting",
            framework_root / "flavors",
        )
        from literate_ai.contracts.authoring_markdown import (
            parse_authoring_markdown,
            render_authoring_markdown,
        )

        document, body = parse_authoring_markdown(
            (case.component / "component.md").read_bytes(),
            source=(case.component / "component.md").as_posix(),
        )
        document["workflow_definition"] = f"{fw_prefix}workflows/sample-host.md"
        document["routing_policy"] = f"{fw_prefix}routing/sample-host.json"
        document["authoring_inputs"] = [
            {
                "kind": "specification-to-source-skill",
                "uri": (
                    f"{fw_prefix}skills/specification-to-source/"
                    "python-portable-application/SKILL.md"
                ),
            }
        ]
        (case.component / "component.md").write_bytes(
            render_authoring_markdown(document, body)
        )
        for name in ("workflows/sample-host.md", "routing/sample-host.json"):
            (framework_root / name).write_bytes(
                (Path(__file__).resolve().parents[2] / name).read_bytes()
            )
        for name in (
            "skills/implement.json",
            "workflows/host.json",
            "routing/default.json",
        ):
            (framework_root / name).unlink()
    else:
        framework_root = case.root
        fw_prefix = ""
        case.component, flavors = _fixture(case.root)
    manifest_path = framework_root / "literate.project.json"
    definition = json.loads(
        (
            manifest_path
            if canonical_project
            else Path(__file__).resolve().parents[2] / "literate.project.json"
        ).read_bytes()
    )
    if "test_receipt_policy" not in definition:
        definition["test_receipt_policy"] = json.loads(
            (Path(__file__).resolve().parents[2] / "literate.project.json").read_bytes()
        )["test_receipt_policy"]
    definition["project_id"] = "typed-lock-fixture"
    definition["component_roots"] = [f"{fw_prefix}greeting"]
    definition["default_flavor_selectors"] = []
    definition["test_receipt_policy"]["suite_id"] = "typed-lock-fixture"
    definition["test_receipt_policy"]["minimum_test_count"] = 1
    manifest_path.write_text(json.dumps(definition))
    case.project = LoadedProject(case.root, ProjectDefinition.from_dict(definition))
    selection = RepositoryParentSelection.root()
    if not canonical_project:
        FilesystemRepositoryLineageStore(case.root).replace(
            selection, RepositoryLineage(selection, (), ()), expected_absent=True
        )
    status, record, error = _run(
        [
            "lock",
            str(case.component),
            "--target",
            "host",
            "--flavor",
            "+python",
            "--flavor",
            "+macos",
            "--flavor-root",
            str(flavors),
            "--json",
        ]
    )
    case.assertEqual(status, 0, (record, error))
