"""Execution variants, harness paths, host-OS selection, and case validation."""

from __future__ import annotations

import hashlib
import sys
from collections.abc import (
    Mapping,
    Sequence,
)
from dataclasses import dataclass
from pathlib import Path

from literate_ai.adapters.models import SUPPORTED_IMPLEMENTATION_LANGUAGES
from literate_ai.contracts import (
    ContentReference,
    FlavorAxis,
)
from literate_ai.projects import (
    PinnedInputClosure,
    PinnedInputClosureError,
    project_boundary,
)
from tests.conformance.support.sample_runner_diagnostics import (
    SAMPLE_HARNESS_DIRECTORY,
    SampleFailure,
)


@dataclass(frozen=True, slots=True)
class _ExecutionVariant:
    variant_id: str
    slot_values: tuple[tuple[str, str], ...]
    languages: tuple[str, ...]

    def value_for(self, slot_id: str) -> str:
        values = self.values_for(slot_id)
        if len(values) != 1:
            raise SampleFailure(
                f"sample slot {slot_id!r} does not have one scalar value"
            )
        return values[0]

    def values_for(self, slot_id: str) -> tuple[str, ...]:
        return tuple(
            value
            for selected_slot, value in self.slot_values
            if selected_slot == slot_id
        )

    def has_value(self, slot_id: str) -> bool:
        return any(
            selected_slot == slot_id for selected_slot, _value in self.slot_values
        )

    def slot_values_dict(self) -> dict[str, object]:
        result: dict[str, object] = {}
        for slot_id, _value in self.slot_values:
            values = self.values_for(slot_id)
            result[slot_id] = values[0] if len(values) == 1 else list(values)
        return result


_LANGUAGE_FLAVOR_COORDINATES = {
    language: f"flavor://literate-ai/lang-{language}"
    for language in SUPPORTED_IMPLEMENTATION_LANGUAGES
}


_BUILD_FLAVOR_COORDINATES = {
    "make": "flavor://literate-ai/build-make",
    "bazel": "flavor://literate-ai/build-bazel",
    "cmake": "flavor://literate-ai/build-cmake",
}


_OS_FLAVOR_COORDINATES = {
    "freebsd": "flavor://literate-ai/os-freebsd",
    "linux": "flavor://literate-ai/os-linux",
    "macos": "flavor://literate-ai/os-macos",
    "windows": "flavor://literate-ai/os-windows",
}


_PACKAGE_FLAVOR_COORDINATES = {
    provider: f"flavor://literate-ai/package-{provider}"
    for provider in (
        "apt",
        "brew",
        "chocolatey",
        "conan",
        "npm",
        "pip",
        "winget",
    )
}
_PACKAGE_FLAVOR_COORDINATES["crates"] = "flavor://literate-ai/package-cargo"


_DEPLOY_FLAVOR_COORDINATES = {
    "docker": "flavor://literate-ai/deploy-docker",
    "python-container-base": "flavor://literate-ai/container-python",
}


_UI_FLAVOR_COORDINATES = {
    "react": "flavor://literate-ai/ui-react",
}


_NON_LANGUAGE_LANG_ALIASES = frozenset(
    {
        "lang-javascript-react",
        "flavor://literate-ai/lang-javascript-react",
        "flavor://samples/lang-javascript-react",
    }
)


def _language_target(value: str) -> str:
    """Resolve a canonical language coordinate, retaining legacy target aliases."""

    for language, coordinate in _LANGUAGE_FLAVOR_COORDINATES.items():
        if value in {
            language,
            f"lang-{language}",
            coordinate,
            coordinate.replace("flavor://literate-ai/", "flavor://samples/"),
        }:
            return language
    raise SampleFailure(f"unsupported sample language Flavor: {value}")


def _axis_target(axis: FlavorAxis, value: str) -> str:
    if axis is FlavorAxis.IMPLEMENTATION_LANGUAGE_ECOSYSTEM:
        return _language_target(value)
    if axis is FlavorAxis.BUILD_SYSTEM:
        for target, coordinate in _BUILD_FLAVOR_COORDINATES.items():
            if value in {target, coordinate}:
                return target
    if axis is FlavorAxis.PLATFORM_OS:
        for target, coordinate in _OS_FLAVOR_COORDINATES.items():
            if value in {target, f"os-{target}", coordinate}:
                return target
    if axis is FlavorAxis.PACKAGING:
        for target, coordinate in _PACKAGE_FLAVOR_COORDINATES.items():
            if value in {target, f"package-{target}", f"package.{target}", coordinate}:
                return target
    if axis is FlavorAxis.DEPLOYMENT:
        for target, coordinate in _DEPLOY_FLAVOR_COORDINATES.items():
            if value in {target, f"deploy-{target}", coordinate}:
                return target
    if axis is FlavorAxis.IMPLEMENTATION_UI_FRAMEWORK:
        for target, coordinate in _UI_FLAVOR_COORDINATES.items():
            if value in {
                target,
                f"ui-{target}",
                "lang-javascript-react",
                coordinate,
            }:
                return target
        raise SampleFailure(f"unsupported sample UI Flavor: {value}")
    return value


def _matrix_languages(flavor_selectors: Sequence[str]) -> tuple[str, ...]:
    requested: list[str] = []
    for raw in flavor_selectors:
        selector = raw.removeprefix("+")
        if selector in {
            "lang.*",
            "flavor://samples/lang-*",
            "flavor://literate-ai/lang-*",
        }:
            return tuple(SUPPORTED_IMPLEMENTATION_LANGUAGES)
        if selector in _NON_LANGUAGE_LANG_ALIASES:
            continue
        if selector.startswith(
            ("lang-", "flavor://samples/lang-", "flavor://literate-ai/lang-")
        ):
            language = _language_target(selector)
            if language not in requested:
                requested.append(language)
    return tuple(requested) or ("python",)


def _filter_pinned_languages(
    pinned_languages: tuple[str, ...], flavor_selectors: Sequence[str]
) -> tuple[str, ...]:
    """Apply ordered +/- selectors without expanding explicit sample authority."""

    selected = list(pinned_languages)
    pinned = frozenset(pinned_languages)
    for raw in flavor_selectors:
        if not raw.startswith(("+", "-")):
            continue
        operation, selector = raw[0], raw[1:]
        if selector in {
            "lang.*",
            "flavor://samples/lang-*",
            "flavor://literate-ai/lang-*",
        }:
            selected = list(pinned_languages) if operation == "+" else []
            continue
        if selector in _NON_LANGUAGE_LANG_ALIASES:
            continue
        if not selector.startswith(
            ("lang-", "flavor://samples/lang-", "flavor://literate-ai/lang-")
        ):
            continue
        language = _language_target(selector)
        if operation == "-":
            selected = [item for item in selected if item != language]
        elif language in pinned and language not in selected:
            selected.append(language)
    if not selected:
        raise SampleFailure("language Flavor selectors removed every pinned language")
    return tuple(selected)


def _matrix_builds(flavor_selectors: Sequence[str]) -> tuple[str, ...]:
    requested: list[str] = []
    for raw in flavor_selectors:
        selector = raw.removeprefix("+")
        if selector in {"build.*", "flavor://literate-ai/build-*"}:
            return ("make", "bazel")
        for target, coordinate in _BUILD_FLAVOR_COORDINATES.items():
            if selector in {coordinate, coordinate.rsplit("/", 1)[-1]}:
                if target not in requested:
                    requested.append(target)
    return tuple(requested) or ("make",)


def _require_host_os_selection(flavor_selectors: Sequence[str]) -> None:
    host = _host_os()
    for raw in flavor_selectors:
        selector = raw.removeprefix("+")
        if selector in {
            "os.*",
            "flavor://samples/os-*",
            "flavor://literate-ai/os-*",
        }:
            continue
        for os_name, coordinate in _OS_FLAVOR_COORDINATES.items():
            if (
                selector
                in {
                    f"os-{os_name}",
                    coordinate,
                    coordinate.replace("flavor://literate-ai/", "flavor://samples/"),
                }
                and os_name != host
            ):
                raise SampleFailure(
                    f"selected OS Flavor {selector!r} is incompatible with host "
                    f"{_OS_FLAVOR_COORDINATES[host]}"
                )


@dataclass(frozen=True, slots=True)
class _SampleInputClosures:
    generation: PinnedInputClosure
    verifier: PinnedInputClosure

    def __post_init__(self) -> None:
        generation = self.generation.to_dict()["inputs"]
        if any(
            str(label).startswith("verifier:")
            for item in generation
            if isinstance(item, Mapping)
            for label in item.get("labels", ())
        ):
            raise SampleFailure(
                "private sample verifier authority entered generation context"
            )


def sample_harness_root(sample_root: Path) -> Path:
    """Return the central verifier-only authority directory for one sample."""

    project_root = project_boundary(sample_root, legacy=sample_root.parent)
    catalog_root = (
        project_root
        if project_root.name == "samples"
        and sample_root.parent.resolve(strict=True) == project_root.resolve(strict=True)
        else project_root / "samples"
    )
    root = catalog_root / SAMPLE_HARNESS_DIRECTORY / sample_root.name
    if root.is_symlink():
        raise SampleFailure("sample harness directory cannot be a symbolic link")
    try:
        resolved = root.resolve(strict=True)
    except OSError as exc:
        raise SampleFailure(
            f"sample harness is unavailable: {sample_root.name}"
        ) from exc
    expected_parent = (catalog_root / SAMPLE_HARNESS_DIRECTORY).resolve(strict=True)
    if not resolved.is_relative_to(expected_parent) or not resolved.is_dir():
        raise SampleFailure("sample harness escapes its central authority root")
    return resolved


def sample_harness_manifest(sample_root: Path) -> Path:
    """Locate verifier metadata without searching author-facing Component files."""

    path = sample_harness_root(sample_root) / "sample.json"
    if path.is_symlink() or not path.is_file():
        raise SampleFailure("sample harness manifest is unavailable")
    return path


def sample_harness_oracle(sample_root: Path, reference: ContentReference) -> Path:
    """Resolve the canonical private oracle strictly beneath the harness root."""

    if (
        reference.kind != "acceptance-oracle"
        or reference.uri != "acceptance/oracle.json"
    ):
        raise SampleFailure("sample must use its canonical verifier-only oracle")
    root = sample_harness_root(sample_root)
    configured = root.joinpath(*Path(reference.uri).parts)
    if configured.is_symlink():
        raise SampleFailure("sample acceptance oracle cannot be a symbolic link")
    try:
        path = configured.resolve(strict=True)
    except OSError as exc:
        raise SampleFailure("sample acceptance oracle is unavailable") from exc
    if not path.is_relative_to(root) or not path.is_file():
        raise SampleFailure("sample acceptance oracle escapes its harness")
    return path


def _require_sample_inputs_unchanged(
    closure: PinnedInputClosure, *, label: str
) -> None:
    try:
        closure.require_unchanged()
    except PinnedInputClosureError as exc:
        raise SampleFailure(f"{label} input closure changed: {exc.message}") from exc


def _sample_input_closure_report(closure: PinnedInputClosure) -> dict[str, object]:
    return {
        "identity": closure.identity,
        "file_count": closure.file_count,
        "total_bytes": closure.total_bytes,
    }


_RESULT_PRIMITIVES = frozenset(
    {
        "boolean",
        "integer",
        "null",
        "sha256-hex",
        "sha256-prefix-12",
        "string",
    }
)


_MAXIMUM_RESULT_SHAPE_DEPTH = 16


def _require_valid_result_shape(
    shape: object, *, path: str = "$", depth: int = 0
) -> None:
    if depth > _MAXIMUM_RESULT_SHAPE_DEPTH:
        raise SampleFailure("sample result shape exceeds its nesting limit")
    if isinstance(shape, str):
        alternatives = shape.split("|")
        if (
            not alternatives
            or alternatives != sorted(set(alternatives))
            or any(item not in _RESULT_PRIMITIVES for item in alternatives)
        ):
            raise SampleFailure(f"sample result shape has an invalid type at {path}")
        return
    if isinstance(shape, list):
        if len(shape) != 1:
            raise SampleFailure(
                f"sample result array shape must contain one item at {path}"
            )
        _require_valid_result_shape(shape[0], path=f"{path}[]", depth=depth + 1)
        return
    if isinstance(shape, dict):
        if not shape or any(not isinstance(key, str) or not key for key in shape):
            raise SampleFailure(f"sample result object shape is invalid at {path}")
        for key, child in shape.items():
            _require_valid_result_shape(child, path=f"{path}.{key}", depth=depth + 1)
        return
    raise SampleFailure(f"sample result shape is invalid at {path}")


def _require_result_matches_shape(
    value: object, shape: object, *, path: str = "$"
) -> None:
    if isinstance(shape, str):
        alternatives = shape.split("|")
        is_text = type(value) is str
        is_lower_hex = is_text and all(
            character in "0123456789abcdef" for character in value
        )
        matches = {
            "boolean": type(value) is bool,
            "integer": type(value) is int,
            "null": value is None,
            "sha256-hex": is_lower_hex and len(value) == 64,
            "sha256-prefix-12": is_lower_hex and len(value) == 12,
            "string": type(value) is str,
        }
        if not any(matches[item] for item in alternatives):
            raise SampleFailure(f"sample result does not match its shape at {path}")
        return
    if isinstance(shape, list):
        if not isinstance(value, list):
            raise SampleFailure(f"sample result does not match its shape at {path}")
        for index, item in enumerate(value):
            _require_result_matches_shape(item, shape[0], path=f"{path}[{index}]")
        return
    assert isinstance(shape, dict)
    if not isinstance(value, dict) or set(value) != set(shape):
        raise SampleFailure(f"sample result does not match its shape at {path}")
    for key, child in shape.items():
        _require_result_matches_shape(value[key], child, path=f"{path}.{key}")


def _verification_cases(
    generated_test_suite,
    invocations: Sequence[object],
    oracle_results: Sequence[object],
    runtime_probe,
) -> list[tuple[str, list[object], object, str]]:
    """Compose generated checks and independent verifier checks without conflation."""

    cases: list[tuple[str, list[object], object, str]] = [
        (
            case.case_id,
            list(case.arguments),
            case.expected_result,
            "generated-implementation-test",
        )
        for case in generated_test_suite.cases
    ]
    cases.extend(
        _independent_verification_cases(
            invocations,
            oracle_results,
            runtime_probe,
            reserved_case_ids=tuple(item[0] for item in cases),
        )
    )
    return cases


def _independent_verification_cases(
    invocations: Sequence[object],
    oracle_results: Sequence[object],
    runtime_probe,
    *,
    reserved_case_ids: Sequence[str] = (),
) -> list[tuple[str, list[object], object, str]]:
    """Compose verifier-only fixed and post-build cases outside model authority."""

    cases: list[tuple[str, list[object], object, str]] = []
    for invocation, expected in zip(invocations, oracle_results, strict=True):
        if not isinstance(invocation, Mapping) or not isinstance(expected, Mapping):
            raise SampleFailure("verifier case is not an object")
        arguments = invocation.get("arguments")
        if not isinstance(arguments, list):
            raise SampleFailure("verifier case arguments are not an array")
        cases.append(
            (
                str(invocation.get("case_id")),
                arguments,
                expected.get("expected_result"),
                "pinned-oracle",
            )
        )
    cases.append(
        (
            runtime_probe.case_id,
            runtime_probe.arguments,
            runtime_probe.expected_result,
            "post-build-runtime-oracle",
        )
    )
    case_ids = [*reserved_case_ids, *(item[0] for item in cases)]
    if len(case_ids) != len(set(case_ids)):
        raise SampleFailure(
            "generated implementation and verifier test case IDs must be disjoint"
        )
    return cases


def _primary_pinned_case(
    case_results: Sequence[Mapping[str, object]],
    primary_case_id: str,
) -> Mapping[str, object]:
    """Select the acceptance result explicitly; report ordering is not authority."""

    for result in case_results:
        if (
            result.get("verification_source") == "pinned-oracle"
            and result.get("case_id") == primary_case_id
        ):
            return result
    raise SampleFailure(
        f"pinned primary acceptance result is missing for {primary_case_id!r}"
    )


def _host_os() -> str:
    if sys.platform.startswith("freebsd"):
        return "freebsd"
    if sys.platform.startswith("linux"):
        return "linux"
    if sys.platform == "darwin":
        return "macos"
    if sys.platform in {"win32", "cygwin"}:
        return "windows"
    raise SampleFailure(f"sample host platform is unsupported: {sys.platform}")


def _pinned_project_content(
    root: Path,
    reference: ContentReference,
    *,
    boundary: Path,
    source: str,
) -> bytes:
    configured = root / reference.uri
    try:
        path = configured.resolve(strict=True)
        resolved_boundary = boundary.resolve(strict=True)
    except OSError as exc:
        raise SampleFailure(f"pinned {source} is unavailable") from exc
    if (
        configured.is_symlink()
        or not path.is_file()
        or not path.is_relative_to(resolved_boundary)
    ):
        raise SampleFailure(
            f"pinned {source} must be a regular file inside the project boundary"
        )
    try:
        content = path.read_bytes()
    except OSError as exc:
        raise SampleFailure(f"pinned {source} is unreadable") from exc
    if hashlib.sha256(content).hexdigest() != reference.identity.digest:
        raise SampleFailure(f"pinned {source} identity changed")
    return content
