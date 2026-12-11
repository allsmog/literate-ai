"""Isolated hashed deterministic coding-CLI child executable for authored E2E tests.

Installs a standalone Python executable named `claude` in a private temporary
directory. On `--version`, reports a deterministic version string. On source
generation, reads `.literate-ai-generation-request.md` in the fresh workspace,
extracts the exact `recipe_identity`, allowed specification references, and
CycloneDX SBOM from the ordinary generation request, selects the matching
component payload from its sidecar `<exe>.files.json`, and writes the Rust
source files, `source/tests/manifest.json`, and `source/.literate/sbom.cdx.json`
exclusively without touching any framework module or outside path.
"""

from __future__ import annotations

import json
import os
import re
import stat
import sys
from pathlib import Path, PurePosixPath

MAX_PAYLOAD_BYTES = 2 * 1024 * 1024


def _checked_component_files(value: object) -> dict[str, str]:
    if not isinstance(value, dict) or not value:
        raise ValueError("component payload must be a non-empty object")
    checked: dict[str, str] = {}
    for name, text in value.items():
        if not isinstance(name, str) or not isinstance(text, str):
            raise ValueError("component payload entries must be strings")
        parsed = PurePosixPath(name)
        if (
            parsed.is_absolute()
            or not parsed.parts
            or any(part in ("", ".", "..") for part in parsed.parts)
            or "\\" in name
            or any(
                part.startswith(".")
                and name != "source/.literate/sbom.cdx.json"
                and part != ".literate"
                for part in parsed.parts
            )
            or name != parsed.as_posix()
        ):
            raise ValueError(f"unsafe relative path in component payload: {name!r}")
        checked[name] = text
    return checked


def checked_payload(value: object) -> dict[str, dict[str, str]]:
    if not isinstance(value, dict) or not value:
        raise ValueError("payload must be a non-empty component mapping")
    return {str(comp): _checked_component_files(files) for comp, files in value.items()}


class AuthoredCodingCLI:
    """Manage an isolated hashed deterministic `claude` child executable."""

    def __init__(self, directory: Path, name: str = "claude") -> None:
        self.directory = directory.resolve()
        self.directory.mkdir(parents=True, exist_ok=True)
        self.script = self.directory / name
        self.payload = self.script.with_suffix(".files.json")
        self.calls_file = self.script.with_suffix(".calls")
        self._install_executable()

    def _install_executable(self) -> None:
        source = Path(__file__).read_text(encoding="utf-8")
        marker = "\n# --- STANDALONE CHILD SCRIPT ---\n"
        _, child_body = source.split(marker, 1)
        preamble = (
            f"#!{sys.executable}\n"
            "import json\n"
            "import re\n"
            "import sys\n"
            "from pathlib import Path, PurePosixPath\n\n"
            f"MAX_PAYLOAD_BYTES = {MAX_PAYLOAD_BYTES}\n\n"
        )
        self.script.write_text(preamble + child_body, encoding="utf-8")
        mode = self.script.stat().st_mode
        self.script.chmod(mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
        if os.name == "nt":
            cmd = self.script.with_suffix(".cmd")
            cmd.write_text(
                f'@echo off\r\n"{sys.executable}" "{self.script}" %*\r\n',
                encoding="utf-8",
            )

    def set_components(self, components: dict[str, dict[str, str]]) -> None:
        validated = checked_payload(components)
        encoded = json.dumps(validated, sort_keys=True, separators=(",", ":")).encode(
            "utf-8"
        )
        if len(encoded) > MAX_PAYLOAD_BYTES:
            raise ValueError("authored payload exceeds bound")
        self.payload.write_bytes(encoded)

    def clear_calls(self) -> None:
        if self.calls_file.exists():
            self.calls_file.unlink()

    def calls(self) -> list[str]:
        if not self.calls_file.exists():
            return []
        return [
            line.strip()
            for line in self.calls_file.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]

    @property
    def executions(self) -> int:
        return len(self.calls())


# --- STANDALONE CHILD SCRIPT ---
def _select_component(request_text: str, components: dict[str, dict[str, str]]) -> str:
    # Match library import surface package or coordinate in the generation request.
    for pattern in (
        r'"package"\s*:\s*"([A-Za-z0-9_.-]+)"',
        r"Component coordinate:\s*`([^`]+)`",
        r"Component:\s*`([^`]+)`",
        r"component://([A-Za-z0-9_./:-]+)",
    ):
        for match in re.finditer(pattern, request_text):
            candidate = match.group(1)
            if candidate in components:
                return candidate
            short = candidate.rsplit("/", 1)[-1].split("@", 1)[0].split(":", 1)[0]
            if short in components:
                return short
    header = request_text[:2048]
    matched = [key for key in components if key in header]
    if len(matched) == 1:
        return matched[0]
    raise ValueError(
        "cannot uniquely identify component from generation request among "
        f"{sorted(components)}"
    )


def _extract_request_metadata(request_text: str) -> tuple[str, list[str], dict]:
    recipe_match = re.search(r"Recipe identity: `([^`]+)`", request_text)
    if recipe_match is None:
        raise ValueError("Recipe identity missing from generation request")
    recipe = recipe_match.group(1)
    marker = request_text.index(
        '"$schema": "http://cyclonedx.org/schema/bom-1.7.schema.json"'
    )
    bom, _ = json.JSONDecoder().raw_decode(
        request_text, request_text.rindex("{", 0, marker)
    )
    lines = request_text.splitlines()
    start = next(i for i, line in enumerate(lines) if "chosen only from:" in line)
    references: list[str] = []
    for line in lines[start + 1 :]:
        match = re.match(r"\s*- `([^`]+)`", line)
        if match:
            references.append(match.group(1))
        elif references:
            break
    if not references:
        raise ValueError("specification references missing from generation request")
    return recipe, references, bom


def main() -> None:
    args = sys.argv[1:]
    if args == ["--version"]:
        print("claude 2.0.0 (authored qualification test fixture)")
        return
    if "--print" not in args:
        raise ValueError(f"unexpected claude invocation arguments: {args!r}")
    root = Path.cwd().resolve(strict=True)
    request_file = root / ".literate-ai-generation-request.md"
    if not request_file.is_file():
        raise ValueError("fresh original request workspace required")
    request_text = request_file.read_text(encoding="utf-8")
    payload = Path(__file__).with_suffix(".files.json")
    with payload.open("rb") as stream:
        content = stream.read(MAX_PAYLOAD_BYTES + 1)
    if len(content) > MAX_PAYLOAD_BYTES:
        raise ValueError("authored payload exceeded bound")
    components = json.loads(content)
    selected = _select_component(request_text, components)
    files = dict(components[selected])
    recipe, references, bom = _extract_request_metadata(request_text)

    if "source/tests/manifest.json" not in files:
        cases = [
            {
                "case_id": f"{selected}-example",
                "category": "example",
                "specification_refs": references[:1],
                "arguments": [7],
                "expected_result": 21,
            },
            {
                "case_id": f"{selected}-boundary",
                "category": "boundary",
                "specification_refs": references[:1],
                "arguments": [0],
                "expected_result": 0,
            },
            {
                "case_id": f"{selected}-invariant",
                "category": "invariant",
                "specification_refs": references[:1],
                "arguments": [10],
                "expected_result": 30,
            },
        ]
        files["source/tests/manifest.json"] = (
            json.dumps(
                {
                    "schema": "urn:literate-ai:schema:v1:generated-test-suite",
                    "recipe_identity": recipe,
                    "generation_mode": "major-rebuild",
                    "cases": cases,
                },
                indent=2,
            )
            + "\n"
        )
    if "source/.literate/sbom.cdx.json" not in files:
        files["source/.literate/sbom.cdx.json"] = json.dumps(bom) + "\n"

    for name in files:
        parsed = PurePosixPath(name)
        if parsed.is_absolute() or ".." in parsed.parts:
            raise ValueError(f"unsafe file path: {name!r}")
        target = root / name
        if target.exists() or target.is_symlink():
            raise ValueError(f"authored output must be new: {name!r}")
    for name, text in files.items():
        target = root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("xb") as stream:
            stream.write(text.encode("utf-8"))
    with Path(__file__).with_suffix(".calls").open("a", encoding="utf-8") as stream:
        stream.write(f"{selected}\n")
    print("done")


if __name__ == "__main__":
    try:
        main()
    except Exception:
        import traceback

        failure = Path(__file__).with_suffix(".last-failure.txt")
        failure.write_text(traceback.format_exc(), encoding="utf-8")
        raise
