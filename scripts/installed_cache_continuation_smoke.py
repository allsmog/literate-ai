"""Qualify public retained continuation with real installed distribution metadata."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
from dataclasses import replace
from pathlib import Path

import literate_ai
from literate_ai.adapters.project_initialization import (
    FilesystemProjectInitializationAdapter,
    record_project_authority_review,
)
from literate_ai.adapters.standard_lifecycle_binding import (
    observe_installed_framework_distribution,
)
from literate_ai.contracts import (
    RepositoryParentSelection,
    SourceCacheConfiguration,
    SourceCacheMode,
    SourceCacheRootKind,
    SourceCacheTarget,
)
from literate_ai.projects import ProjectConfigurationStore

COMPONENT = "samples/hello-component"
OTHER_COMPONENT = "components/other-component"
DECLARED_CACHE = "generated/committed-source-cache"
MALFORMED_CACHE_ERROR = "execution.accepted_source_cache_invalid"
MISSING_CACHE_ERROR = "execution.accepted_source_cache_missing"


def inventory(root: Path) -> dict[str, str]:
    return {
        path.relative_to(root).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in root.rglob("*")
        if path.is_file()
    }


def invoke(
    project: Path,
    *arguments: str,
    error: str | None = None,
    project_option: bool = True,
) -> dict:
    completed = subprocess.run(
        [
            sys.executable,
            "-I",
            "-m",
            "literate_ai.cli",
            "--json",
            *arguments,
            *(("--project", str(project)) if project_option else ()),
        ],
        cwd=project,
        capture_output=True,
        # The CLI writes UTF-8 JSON; never decode through a Windows ANSI page.
        encoding="utf-8",
        errors="replace",
        timeout=300,
        check=False,
    )
    try:
        result = json.loads(completed.stdout or completed.stderr)
    except json.JSONDecodeError as exc:
        raise RuntimeError(
            f"installed continuation returned non-JSON: {completed.stderr[-2000:]}"
        ) from exc
    if error is not None:
        if completed.returncode == 0 or result.get("error", {}).get("code") != error:
            raise RuntimeError(f"expected {error}: {result}")
    elif completed.returncode != 0 or not result.get("ok"):
        raise RuntimeError(f"installed continuation failed: {result}")
    return result


def initialize(root: Path, *, declared: bool):
    """Initialize one installed project and select its declared cache target."""

    root.mkdir()
    project = root / "project"
    project.mkdir()
    os.environ.update(
        BUILD_DIR=str(root / "build"),
        OBJ_DIR=str(root / "obj"),
        # Expected bytecode is authored by this installed interpreter. Select
        # that same runtime through the public operator binding rather than
        # allowing a different supported Python on PATH to change its format.
        PYTHON=sys.executable,
        CODING_CLI="no-generation-provider",
        LITAI_CODING_PROVIDER="coding-cli",
    )
    # Default owners observe the installed wheel; no injected distribution,
    # lifecycle binding, acceptance, model provider or receipt implementation.
    FilesystemProjectInitializationAdapter().initialize(
        project,
        parent_selection=RepositoryParentSelection.root(),
        source_intelligence_provider="none",
    )
    store = ProjectConfigurationStore(project)
    context = store.context(project)
    cache = root / "build/accepted-source-cache"
    if declared:
        snapshot = store.read()
        store.update(
            snapshot,
            replace(
                snapshot.definition,
                source_cache=SourceCacheConfiguration(
                    mode=SourceCacheMode.READ_WRITE,
                    targets=(
                        SourceCacheTarget(
                            target_id="project-committed",
                            root_kind=SourceCacheRootKind.PROJECT_RELATIVE,
                            root_reference=DECLARED_CACHE,
                        ),
                    ),
                    write_target_id="project-committed",
                    require_unique=True,
                ),
            ),
        )
        record_project_authority_review(project)
        cache = project / DECLARED_CACHE
    return project, store, context, cache


# The local exact-byte oracle. Marshal records whether the code's filename string
# is interned, so bytecode compiled inside this long-lived harness differs from a
# fresh build's once "main.py" has been interned here (for example by
# Path("main.py") or sys.intern), although the code is equal. Compile in a fresh
# isolated process of the subject interpreter instead, the same executable this
# harness selects as the project's PYTHON, with nothing interned before.
EXPECTED_COMPILE = (
    "import py_compile,sys\n"
    "py_compile.compile(sys.argv[1],cfile=sys.argv[2],dfile='main.py',"
    "doraise=True,invalidation_mode=py_compile.PycInvalidationMode.CHECKED_HASH)\n"
)


def expected_bytecode(source: Path, compiled: Path) -> bytes:
    subprocess.run(
        [
            sys.executable,
            "-I",
            "-c",
            EXPECTED_COMPILE,
            str(source / "main.py"),
            str(compiled),
        ],
        capture_output=True,
        timeout=60,
        check=True,
    )
    return compiled.read_bytes()


def require_exact_artifact(built: dict, expected: bytes) -> None:
    """Refuse a failed build or any exported artifact not byte-identical."""

    if not built["passed"] or Path(built["artifact"]).read_bytes() != expected:
        raise RuntimeError("installed exact selection exported different bytes")


def admit(project: Path, component: str, source: Path) -> list[str]:
    """Plan, authorize and commit one public retained-source admission."""

    rebuild = (
        "rebuild",
        component,
        "--allow-host-execution",
        "--update-receipt",
        "--retained-source",
        str(source),
    )
    plan = invoke(project, *rebuild, "--retained-source-plan")
    admitted = invoke(
        project,
        *rebuild,
        "--authorize-retained-source",
        plan["result"]["authorization_identity"],
    )["result"]
    if not admitted["passed"] or not admitted["receipt_committed"]:
        raise RuntimeError("installed retained admission did not commit success")
    published = admitted["source_cache_published_entry_identities"]
    if len(published) != 1:
        raise RuntimeError("installed admission omitted a distinct publication")
    return list(published)


def run_payload(project: Path, component: str) -> str:
    payload = {"name": "Ada"}
    if "| `messages` |" in (project / component / "component.md").read_text(
        encoding="utf-8"
    ):
        payload["messages"] = ["hello", "world"]
    return json.dumps([payload])


def scenario(root: Path, *, declared: bool, author_fixture) -> dict:
    project, store, context, cache = initialize(root, declared=declared)
    component = context.framework_path(COMPONENT).relative_to(context.root).as_posix()
    source = root / "retained"
    author_fixture(project, source, component_path=component)
    identities, expected = [], []
    previous = {}
    for revision in range(2):
        if revision:
            with (source / "main.py").open("a", encoding="utf-8") as stream:
                stream.write("\n# independently admitted second retained revision\n")
        expected.append(expected_bytecode(source, root / f"expected-{revision}.pyc"))
        published = admit(project, component, source)
        if published[0] in identities:
            raise RuntimeError("installed admission omitted a distinct publication")
        identities.extend(published)
        current = inventory(cache)
        if not current or any(current.get(k) != v for k, v in previous.items()):
            raise RuntimeError("successive admission changed historical cache bytes")
        previous = current
        if revision == 0:
            invoke(project, "build", component, "--from-accepted-source")
    receipt = project / store.read().definition.test_receipt
    committed = receipt.read_bytes()
    invoke(
        project,
        "build",
        component,
        "--from-accepted-source",
        error="execution.accepted_source_provider_ambiguous",
    )
    invoke(
        project,
        "build",
        component,
        "--from-accepted-source",
        "--source-cache-entry",
        "sha256:" + "0" * 64,
        error="source-cache.entry-not-found",
    )
    if receipt.read_bytes() != committed:
        raise RuntimeError("refused installed continuation changed the receipt")
    for index in (1, 0):
        built = invoke(
            project,
            "build",
            component,
            "--from-accepted-source",
            "--source-cache-entry",
            identities[index],
        )["result"]
        require_exact_artifact(built, expected[index])
        ran = invoke(project, "run", component, run_payload(project, component))[
            "result"
        ]
        if ran["exit_status"] != 0:
            raise RuntimeError("installed accepted-source run failed")
    if inventory(cache) != previous:
        raise RuntimeError("installed continuation changed retained cache bytes")
    return {"admissions": 2, "exact_builds": 2, "runs": 2, "history_unchanged": True}


def add_second_component(project: Path, context) -> str:
    """Author a second current Component through the public lock owner."""

    original = context.framework_path(COMPONENT)
    other = context.framework_path(OTHER_COMPONENT)
    shutil.copytree(original, other)
    specification = other / "component.md"
    text = specification.read_text(encoding="utf-8")
    if "namespace: example" not in text:
        raise RuntimeError("installed sample namespace changed; update the fixture")
    specification.write_text(
        text.replace("namespace: example", "namespace: second-example", 1),
        encoding="utf-8",
    )
    (other / "component.lock.json").unlink(missing_ok=True)
    invoke(project, "lock", str(other), project_option=False)
    # Adding a catalog member changes the resolution audit for existing roots.
    invoke(project, "lock", str(original), project_option=False)
    locked = json.loads((other / "component.lock.json").read_text(encoding="utf-8"))
    identity = next(
        node["revision"]["specification_set_identity"]
        for node in locked["nodes"]
        if node["revision"]["coordinate"]["name"] == "other-component"
    )
    acceptance = context.framework_path("verification/acceptance")
    oracle = json.loads(
        (acceptance / "hello-component.json").read_text(encoding="utf-8")
    )
    # The independently authored JSON expectations are unchanged; only the
    # Component coordinate and its specification binding differ.
    oracle["component"] = "other-component"
    oracle["specification_set_identity"] = (
        f"{identity['algorithm']}:{identity['digest']}"
    )
    (acceptance / "other-component.json").write_text(
        json.dumps(oracle, indent=2) + "\n", encoding="utf-8"
    )
    record_project_authority_review(project)
    return other.relative_to(context.root).as_posix()


def multi_component_scenario(root: Path, *, declared: bool, author_fixture) -> dict:
    """Two current Components, successive revisions and project-root selection."""

    project, store, context, cache = initialize(root, declared=declared)
    first = context.framework_path(COMPONENT).relative_to(context.root).as_posix()
    second = add_second_component(project, context)
    sources = {first: root / "retained-first", second: root / "retained-second"}
    for component, source in sources.items():
        author_fixture(project, source, component_path=component)
    expected: dict[str, list[bytes]] = {first: [], second: []}
    identities: dict[str, list[str]] = {first: [], second: []}
    previous: dict[str, str] = {}
    # The first Component receives two successive admitted revisions, so its
    # unselected accepted-only continuation is genuinely ambiguous; the second
    # Component's single membership must stay unique beside it.
    for index, component in enumerate((first, second, first)):
        source = sources[component]
        if identities[component]:
            with (source / "main.py").open("a", encoding="utf-8") as stream:
                stream.write("\n# independently admitted second retained revision\n")
        expected[component].append(
            expected_bytecode(source, root / f"expected-{index}.pyc")
        )
        published = admit(project, component, source)
        if any(published[0] in values for values in identities.values()):
            raise RuntimeError("installed admission repeated a publication")
        identities[component].extend(published)
        current = inventory(cache)
        if not current or any(current.get(k) != v for k, v in previous.items()):
            raise RuntimeError("successive admission changed historical cache bytes")
        previous = current
    receipt = project / store.read().definition.test_receipt
    committed = receipt.read_bytes()
    root_rebuild = (
        "rebuild",
        ".",
        "--allow-host-execution",
        "--update-receipt",
        "--from-accepted-source",
    )

    def selectors(*entries: str) -> tuple[str, ...]:
        return tuple(
            value for entry in entries for value in ("--source-cache-entry", entry)
        )

    refusals = {}
    # Ambiguous: two applicable memberships for the first root, none selected.
    refusals["ambiguous"] = invoke(
        project,
        *root_rebuild,
        error="execution.accepted_source_provider_ambiguous",
    )["error"]["code"]
    # Absent: an identity no readable membership supplies.
    refusals["absent"] = invoke(
        project,
        *root_rebuild,
        *selectors("sha256:" + "0" * 64),
        error="source-cache.entry-not-found",
    )["error"]["code"]
    if receipt.read_bytes() != committed:
        raise RuntimeError("refused project-root continuation changed the receipt")
    selected_roots = []
    for revision in (0, 1):
        rebuilt = invoke(
            project,
            *root_rebuild,
            *selectors(identities[first][revision], identities[second][0]),
        )["result"]
        if (
            not rebuilt["passed"]
            or len(rebuilt["components"]) != 2
            or rebuilt["test_summary"]["total"] != 6
            or rebuilt["source_cache_published_entry_identities"]
        ):
            raise RuntimeError("installed project-root exact selection failed")
        selected_roots.append(len(rebuilt["components"]))
        if inventory(cache) != previous:
            raise RuntimeError("project-root continuation changed cache bytes")
    # A selector supplements unique memberships of the other current root.
    partial = invoke(project, *root_rebuild, *selectors(identities[first][1]))["result"]
    if not partial["passed"] or len(partial["components"]) != 2:
        raise RuntimeError("partial selection did not restore the unique root")
    committed = receipt.read_bytes()
    # Foreign: a valid membership for one Component never selects another.
    refusals["foreign"] = invoke(
        project,
        "build",
        second,
        "--from-accepted-source",
        *selectors(identities[first][0]),
        error="source-cache.selection-not-applicable",
    )["error"]["code"]
    # Stale: an immutable membership whose Component lock is no longer part of
    # the current project lock set refuses before any host build.
    lock = project / second / "component.lock.json"
    retained_lock = root / "second-retained.lock.json"
    lock.rename(retained_lock)
    try:
        refusals["stale"] = invoke(
            project,
            *root_rebuild,
            *selectors(identities[first][0], identities[second][0]),
            error="source-cache.selection-not-applicable",
        )["error"]["code"]
    finally:
        retained_lock.rename(lock)
    if receipt.read_bytes() != committed:
        raise RuntimeError("refused selection changed the receipt")
    runs = 0
    for component, revision in ((first, 1), (first, 0), (second, 0)):
        built = invoke(
            project,
            "build",
            component,
            "--from-accepted-source",
            *selectors(identities[component][revision]),
        )["result"]
        require_exact_artifact(built, expected[component][revision])
        ran = invoke(project, "run", component, run_payload(project, component))[
            "result"
        ]
        if ran["exit_status"] != 0:
            raise RuntimeError("installed accepted-source run failed")
        runs += 1
    if inventory(cache) != previous:
        raise RuntimeError("installed continuation changed retained cache bytes")
    # Malformed: corrupt one copy of the retained cache and require refusal
    # without changing the receipt; the original store is restored afterward.
    pristine = root / "cache-pristine"
    shutil.copytree(cache, pristine)
    try:
        target = (sources[second] / "main.py").read_bytes()
        corrupted = [
            path
            for path in sorted(cache.rglob("*"))
            if path.is_file() and path.read_bytes() == target
        ]
        if not corrupted:
            raise RuntimeError("retained source blob is absent from the cache store")
        corrupted[0].chmod(0o600)
        corrupted[0].write_bytes(b"changed retained cache bytes")
        committed = receipt.read_bytes()
        refusals["malformed"] = invoke(
            project,
            "build",
            second,
            "--from-accepted-source",
            *selectors(identities[second][0]),
            error=MALFORMED_CACHE_ERROR,
        )["error"]["code"]
        if receipt.read_bytes() != committed:
            raise RuntimeError("malformed cache refusal changed the receipt")
    finally:
        shutil.rmtree(cache)
        shutil.copytree(pristine, cache)
        shutil.rmtree(pristine)
    if inventory(cache) != previous:
        raise RuntimeError("restored retained cache differs from admitted history")
    # Missing: the declared store is absent entirely; nothing may recreate it
    # or fall back to an unbound directory.
    withdrawn = root / "cache-withdrawn"
    cache.rename(withdrawn)
    try:
        committed = receipt.read_bytes()
        refusals["missing_store"] = invoke(
            project,
            "build",
            second,
            "--from-accepted-source",
            error=MISSING_CACHE_ERROR,
        )["error"]["code"]
        if cache.exists() or receipt.read_bytes() != committed:
            raise RuntimeError("missing cache refusal created a store or receipt")
    finally:
        withdrawn.rename(cache)
    if inventory(cache) != previous:
        raise RuntimeError("withdrawn retained cache differs from admitted history")
    return {
        "components": 2,
        "admissions": 3,
        "project_root_rebuilds": len(selected_roots) + 1,
        "exact_builds": runs,
        "runs": runs,
        "refusals": refusals,
        "history_unchanged": True,
    }


# Every scenario runs by default; explicit names select a diagnostic subset.
SCENARIOS = {
    "default": (scenario, False),
    "project-relative": (scenario, True),
    "multi-component-default": (multi_component_scenario, False),
    "multi-component-project-relative": (multi_component_scenario, True),
}


def main() -> int:
    root, expected_distribution = Path(sys.argv[1]).resolve(), sys.argv[2]
    repository = Path(__file__).resolve().parents[1]
    if Path(literate_ai.__file__).resolve().is_relative_to(repository):
        raise RuntimeError("installed continuation imported the source checkout")
    observed = observe_installed_framework_distribution()
    if observed.identity.uri != expected_distribution:
        raise RuntimeError(
            "installed continuation distribution differs from wheel smoke"
        )
    # Only untrusted fixture authoring is imported from the test tree. This is
    # a src-layout repository: never add repository/src to the installed process.
    sys.path.insert(0, str(repository))
    try:
        from tests.support.fixtures_retained_native import (
            author_retained_native_fixture,
        )
    finally:
        del sys.path[0]
    selected = tuple(sys.argv[3:]) or tuple(SCENARIOS)
    if not selected or any(name not in SCENARIOS for name in selected):
        raise RuntimeError(f"installed continuation scenarios are {sorted(SCENARIOS)}")
    root.mkdir()
    results = {}
    for name in selected:
        owner, declared = SCENARIOS[name]
        results[name] = owner(
            root / name,
            declared=declared,
            author_fixture=author_retained_native_fixture,
        )
    if observe_installed_framework_distribution().identity != observed.identity:
        raise RuntimeError("installed continuation changed the framework distribution")
    print(
        json.dumps(
            {"distribution": observed.identity.uri, "scenarios": results},
            sort_keys=True,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
