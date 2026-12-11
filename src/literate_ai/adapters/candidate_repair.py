"""Conservative production adapter for bounded generated-candidate repair."""

from __future__ import annotations

import ast
import hashlib
import json
import re
import sys
import tomllib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path

from literate_ai.adapters.generation_preparation import (
    FilesystemComponentWorkspaceAllocator,
)
from literate_ai.application.component_generation_context import (
    PreparedComponentGenerationRequest,
)
from literate_ai.application.component_generation_preparation import (
    PreparedComponentGenerationNode,
)
from literate_ai.contracts import ContentIdentity, HashAlgorithm
from literate_ai.contracts.executable_components import (
    CandidateFailureClassification,
    CandidateRepairDiagnostic,
    SourceGenerationRunOutput,
)
from literate_ai.contracts.standard_lifecycle_membership import (
    StandardNodeFailureEvidence,
    StandardNodeFailurePhase,
)

PRE_BUILD_RETRYABLE_CODES = frozenset(
    {
        "pre_build.python_syntax_error",
        "pre_build.json_syntax_error",
        "pre_build.sbom_missing",
        "pre_build.import_sbom_mismatch",
        "pre_build.entrypoint_missing",
        "pre_build.entrypoint_signature_mismatch",
    }
)
PRE_BUILD_TERMINAL_CODES = frozenset({"pre_build.symlink_escape"})

_RETRYABLE_CODES = (
    frozenset(
        {
            "builder.generated-source-rejected",
            "dependencies.import-bom-mismatch",
            "generated-test.failed",
        }
    )
    | PRE_BUILD_RETRYABLE_CODES
)
_MISSING_INCLUDE = re.compile(
    r"fatal error:\s*['\"]?([A-Za-z0-9_.+-]{1,128})['\"]?\s+file not found",
    re.IGNORECASE,
)
_SYNTAX_ERROR = re.compile(r"\b(?:SyntaxError|IndentationError|TabError)\b")
_MODULE_NOT_FOUND = re.compile(
    r"ModuleNotFoundError:\s*No module named ['\"]([A-Za-z0-9_.-]{1,128})['\"]"
)
_GENERATED_TEST_FACTS = (
    "generated-test runner did not emit attributable case results",
    "generated-test runner emitted an invalid case result protocol",
    "generated-test runner emitted an invalid or failed case result",
    "generated-test runner did not execute every and only selected case",
)
_GENERATED_BUILD_FACTS = ("generated build did not produce the exact declared export",)
_IMPORT_BOM_MISMATCH_FACT = (
    "generated external imports are absent from manifests and the source BOM"
)
_ZIPAPP_ARGV_FAILURE = re.compile(
    r"\b_cli\(\) missing 1 required positional argument: ['\"]argv['\"]"
)
_ABSOLUTE_PATH_PATTERN = re.compile(r"(?:^|\s)(?:/|[A-Za-z]:[\\/]|\\\\)")
_SECRET_PATTERN = re.compile(
    r"(?i)(?:api[_-]?key|access[_-]?token|bearer|password|private[_-]?key)"
)
_REQUIREMENT_NAME = re.compile(r"^\s*([A-Za-z0-9][A-Za-z0-9._-]*)")

_PREMISE_CHECKS_BY_CLASS: Mapping[str, tuple[str, ...]] = {
    "syntax_error": (
        "Verify whether the workflow output token budget truncated generated source.",
        "Check whether the selected language Flavor matches the target runtime syntax.",
    ),
    "json_syntax_error": (
        "Verify generated manifest and CycloneDX SBOM emitters produce strict JSON.",
        "Check whether partial writes or schema drift corrupted metadata files.",
    ),
    "sbom_missing": (
        "Verify generation skills require emitting source/.literate/sbom.cdx.json.",
        "Check whether the Component recipe pins the source-SBOM skill contract.",
    ),
    "import_bom_mismatch": (
        "Verify whether a required third-party dependency is missing from the "
        "Component specification, Flavor, or admitted dependency lock.",
        "Check whether the generated code can use the language standard library "
        "instead of an unadmitted external package.",
    ),
    "entrypoint_signature_mismatch": (
        "Verify the declared CLI or zipapp entrypoint ABI in the selected Flavor "
        "and skill instructions (zero-argument callable vs explicit argv parameter).",
        "Check whether __main__.py invokes the declared entrypoint with matching "
        "arity.",
    ),
    "missing_include": (
        "Verify whether the missing header belongs to an undeclared build provider "
        "or missing Flavor include-path contract.",
        "Check whether the generated build file exports the public include directory.",
    ),
    "missing_declared_export": (
        "Verify the Component public export contract agrees with the selected "
        "build-system Flavor output layout.",
        "Check whether the build recipe maps the target artifact path "
        "deterministically.",
    ),
    "generated_test_protocol": (
        "Verify the generated-test manifest schema and runner invocation contract "
        "in the pinned test-generation skill.",
        "Check whether the runner emits attributable per-case status records.",
    ),
    "generated_test_failed": (
        "Verify whether the specification or public contract has an internal "
        "contradiction causing generated tests and implementation to disagree.",
        "Run an isolated failing-case reproducer before requesting another full "
        "regeneration.",
    ),
    "native_acceptance_result_mismatch": (
        "Verify every observable public-boundary rule and exact error condition in "
        "the Component specification before regenerating.",
        "Inspect whether an edge-case assumption in the generated implementation "
        "contradicts the approved contract.",
    ),
    "build_rejected": (
        "Verify whether the selected build-system Flavor, compiler version, or "
        "Component interface contract is incompatible with the generated layout.",
        "Inspect the exact build refusal before repeating code generation.",
    ),
}


def _prompt_identity(prompt: bytes) -> ContentIdentity:
    return ContentIdentity(HashAlgorithm.SHA256, hashlib.sha256(prompt).hexdigest())


def _normalize_package_name(name: str) -> str:
    return re.sub(r"[-_.]+", "_", name.strip().lower())


def _sanitize_portable_text(text: str, *, max_length: int = 8192) -> str:
    """Remove control bytes, absolute-path tokens, and secret-bearing tokens."""

    cleaned = "".join(
        ch if (ord(ch) >= 32 or ch in "\n\t") else " " for ch in text
    ).strip()
    cleaned = _ABSOLUTE_PATH_PATTERN.sub(" <path>", cleaned)
    cleaned = _SECRET_PATTERN.sub("<redacted>", cleaned)
    if len(cleaned) > max_length:
        cleaned = cleaned[: max_length - 3].rstrip() + "..."
    return cleaned or "candidate validation rejected generated source"


@dataclass(frozen=True, slots=True)
class PreBuildPruneFinding:
    code: str
    root_cause_class: str
    relative_path: str
    message: str
    line: int | None = None

    def to_dict(self) -> dict[str, object]:
        payload: dict[str, object] = {
            "code": self.code,
            "root_cause_class": self.root_cause_class,
            "relative_path": self.relative_path,
            "message": self.message,
        }
        if self.line is not None:
            payload["line"] = self.line
        return payload


@dataclass(frozen=True, slots=True)
class PreBuildPruneReport:
    findings: tuple[PreBuildPruneFinding, ...]
    checked_python_files: int
    checked_json_files: int
    checked_entrypoints: int

    @property
    def passed(self) -> bool:
        return not self.findings

    @property
    def has_terminal_finding(self) -> bool:
        return any(item.code in PRE_BUILD_TERMINAL_CODES for item in self.findings)

    @property
    def primary_code(self) -> str | None:
        if not self.findings:
            return None
        for item in self.findings:
            if item.code in PRE_BUILD_TERMINAL_CODES:
                return item.code
        return self.findings[0].code

    @property
    def root_cause_classes(self) -> tuple[str, ...]:
        seen: list[str] = []
        for item in self.findings:
            if item.root_cause_class not in seen:
                seen.append(item.root_cause_class)
        return tuple(seen)

    def to_sanitized_diagnostic(self) -> str:
        if not self.findings:
            return "pre-build static and contract pruning passed"
        parts = [
            f"{item.code} ({item.relative_path}"
            + (f":{item.line}" if item.line is not None else "")
            + f"): {item.message}"
            for item in self.findings[:10]
        ]
        if len(self.findings) > 10:
            parts.append(f"... and {len(self.findings) - 10} additional findings")
        return _sanitize_portable_text(
            "pre-build static pruning rejected candidate: " + "; ".join(parts)
        )

    def to_dict(self) -> dict[str, object]:
        return {
            "schema": "literate-ai/pre-build-prune-report@1",
            "passed": self.passed,
            "primary_code": self.primary_code,
            "root_cause_classes": list(self.root_cause_classes),
            "checked_python_files": self.checked_python_files,
            "checked_json_files": self.checked_json_files,
            "checked_entrypoints": self.checked_entrypoints,
            "findings": [item.to_dict() for item in self.findings],
        }


@dataclass(frozen=True, slots=True)
class PremiseChallengeDiagnostic:
    component_revision: ContentIdentity
    phase: StandardNodeFailurePhase
    code: str
    root_cause_class: str
    strike_count: int
    failure_evidence_identities: tuple[ContentIdentity, ...]
    premise_checks: tuple[str, ...]
    sanitized_summary: str

    def to_dict(self) -> dict[str, object]:
        return {
            "schema": "literate-ai/candidate-premise-challenge@1",
            "component_revision": self.component_revision.to_dict(),
            "phase": self.phase.value,
            "code": self.code,
            "root_cause_class": self.root_cause_class,
            "strike_count": self.strike_count,
            "failure_evidence_identities": [
                item.to_dict() for item in self.failure_evidence_identities
            ],
            "premise_checks": list(self.premise_checks),
            "sanitized_summary": self.sanitized_summary,
        }


def _is_within_root(root: Path, candidate: Path) -> bool:
    try:
        candidate.resolve(strict=False).relative_to(root)
    except ValueError:
        return False
    return True


def _collect_local_module_roots(
    source_root: Path, python_files: Sequence[Path]
) -> set[str]:
    roots: set[str] = set()
    search_bases = [source_root]
    src_dir = source_root / "src"
    if src_dir.is_dir() and not src_dir.is_symlink():
        search_bases.append(src_dir)
    for base in search_bases:
        for path in python_files:
            try:
                relative = path.relative_to(base)
            except ValueError:
                continue
            parts = relative.parts
            if not parts:
                continue
            if len(parts) == 1:
                roots.add(relative.stem)
            else:
                roots.add(parts[0])
    return roots


def _extract_declared_packages(
    source_root: Path,
    allowed_external_packages: Sequence[str],
) -> set[str]:
    declared = {
        _normalize_package_name(pkg) for pkg in allowed_external_packages if pkg.strip()
    }
    sbom_path = source_root / ".literate" / "sbom.cdx.json"
    if sbom_path.is_file() and not sbom_path.is_symlink():
        try:
            payload = json.loads(sbom_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            payload = None
        if isinstance(payload, dict):
            components = payload.get("components")
            if isinstance(components, list):
                for component in components:
                    if not isinstance(component, dict):
                        continue
                    name = component.get("name")
                    if isinstance(name, str) and name.strip():
                        declared.add(_normalize_package_name(name))
                    purl = component.get("purl")
                    if isinstance(purl, str) and "pkg:pypi/" in purl:
                        after = purl.split("pkg:pypi/", 1)[1]
                        pkg_name = after.split("@", 1)[0].split("?", 1)[0]
                        if pkg_name.strip():
                            declared.add(_normalize_package_name(pkg_name))
    pyproject = source_root / "pyproject.toml"
    if pyproject.is_file() and not pyproject.is_symlink():
        try:
            data = tomllib.loads(pyproject.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError):
            data = None
        if isinstance(data, dict):
            project = data.get("project")
            if isinstance(project, dict):
                deps = project.get("dependencies")
                if isinstance(deps, list):
                    for dep in deps:
                        if isinstance(dep, str):
                            match = _REQUIREMENT_NAME.match(dep)
                            if match is not None:
                                declared.add(_normalize_package_name(match.group(1)))
    requirements = source_root / "requirements.txt"
    if requirements.is_file() and not requirements.is_symlink():
        try:
            for line in requirements.read_text(encoding="utf-8").splitlines():
                stripped = line.strip()
                if not stripped or stripped.startswith(("#", "-")):
                    continue
                match = _REQUIREMENT_NAME.match(stripped)
                if match is not None:
                    declared.add(_normalize_package_name(match.group(1)))
        except (OSError, UnicodeDecodeError):
            pass
    return declared


def _is_type_checking_guard(node: ast.If) -> bool:
    test = node.test
    if isinstance(test, ast.Name) and test.id == "TYPE_CHECKING":
        return True
    if (
        isinstance(test, ast.Attribute)
        and test.attr == "TYPE_CHECKING"
        and isinstance(test.value, ast.Name)
        and test.value.id == "typing"
    ):
        return True
    return False


def _iter_runtime_imports(tree: ast.AST) -> list[tuple[str, int]]:
    imports: list[tuple[str, int]] = []

    def visit(node: ast.AST) -> None:
        if isinstance(node, ast.If) and _is_type_checking_guard(node):
            for child in node.orelse:
                visit(child)
            return
        if isinstance(node, ast.Import):
            for alias in node.names:
                top = alias.name.split(".", 1)[0]
                if top:
                    imports.append((top, getattr(node, "lineno", 1)))
            return
        if isinstance(node, ast.ImportFrom):
            if node.level == 0 and node.module:
                top = node.module.split(".", 1)[0]
                if top:
                    imports.append((top, getattr(node, "lineno", 1)))
            return
        for child in ast.iter_child_nodes(node):
            visit(child)

    visit(tree)
    return imports


def _required_positional_args(fn: ast.FunctionDef | ast.AsyncFunctionDef) -> int:
    total = len(fn.args.posonlyargs) + len(fn.args.args)
    return max(0, total - len(fn.args.defaults))


def _resolve_entrypoint_file(source_root: Path, target: str) -> Path | None:
    if target.endswith(".py"):
        candidate = source_root / Path(target)
        if (
            candidate.is_file()
            and not candidate.is_symlink()
            and _is_within_root(source_root, candidate)
        ):
            return candidate
        return None
    parts = [part for part in target.split(".") if part]
    if not parts or any(part in {".", ".."} for part in parts):
        return None
    for base in (source_root, source_root / "src"):
        module_file = base.joinpath(*parts).with_suffix(".py")
        if (
            module_file.is_file()
            and not module_file.is_symlink()
            and _is_within_root(source_root, module_file)
        ):
            return module_file
        package_init = base.joinpath(*parts, "__init__.py")
        if (
            package_init.is_file()
            and not package_init.is_symlink()
            and _is_within_root(source_root, package_init)
        ):
            return package_init
    return None


def _check_main_zero_arg_calls(
    source_root: Path,
    main_path: Path,
    parsed_trees: Mapping[Path, ast.Module],
    findings: list[PreBuildPruneFinding],
) -> int:
    tree = parsed_trees.get(main_path)
    if tree is None:
        return 0
    local_defs: dict[str, ast.FunctionDef | ast.AsyncFunctionDef] = {
        node.name: node
        for node in tree.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    }
    imported_defs: dict[str, tuple[Path, ast.FunctionDef | ast.AsyncFunctionDef]] = {}
    for node in tree.body:
        if isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            target_file = _resolve_entrypoint_file(source_root, node.module)
            if target_file is None or target_file not in parsed_trees:
                continue
            target_tree = parsed_trees[target_file]
            target_fns = {
                item.name: item
                for item in target_tree.body
                if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef))
            }
            for alias in node.names:
                local_name = alias.asname or alias.name
                if alias.name in target_fns:
                    imported_defs[local_name] = (target_file, target_fns[alias.name])

    checked = 0
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        if node.args or node.keywords:
            continue
        if not isinstance(node.func, ast.Name):
            continue
        name = node.func.id
        fn_node: ast.FunctionDef | ast.AsyncFunctionDef | None = None
        rel_path = main_path.relative_to(source_root).as_posix()
        if name in local_defs:
            fn_node = local_defs[name]
        elif name in imported_defs:
            target_file, fn_node = imported_defs[name]
            rel_path = target_file.relative_to(source_root).as_posix()
        if fn_node is None:
            continue
        checked += 1
        required = _required_positional_args(fn_node)
        if required > 0:
            findings.append(
                PreBuildPruneFinding(
                    code="pre_build.entrypoint_signature_mismatch",
                    root_cause_class="entrypoint_signature_mismatch",
                    relative_path=rel_path,
                    line=fn_node.lineno,
                    message=(
                        f"zero-argument invocation of {name}() mismatches "
                        f"definition requiring {required} positional argument(s)"
                    ),
                )
            )
    return checked


def pre_build_prune_candidate(
    source_root: Path,
    *,
    declared_entrypoints: Sequence[str] = (),
    allowed_external_packages: Sequence[str] = (),
    require_sbom: bool = False,
) -> PreBuildPruneReport:
    """Run static syntax, import-and-SBOM closure, and entrypoint signature checks."""

    resolved_root = source_root.resolve(strict=True)
    if not resolved_root.is_dir():
        raise ValueError("pre-build pruning requires an existing source directory")

    findings: list[PreBuildPruneFinding] = []
    python_files: list[Path] = []
    json_files: list[Path] = []

    for candidate in sorted(resolved_root.rglob("*")):
        rel = candidate.relative_to(resolved_root).as_posix()
        if candidate.is_symlink():
            if not _is_within_root(resolved_root, candidate):
                findings.append(
                    PreBuildPruneFinding(
                        code="pre_build.symlink_escape",
                        root_cause_class="symlink_escape",
                        relative_path=rel,
                        message="symbolic link escapes generated source root",
                    )
                )
            continue
        if not candidate.is_file():
            continue
        if candidate.suffix == ".py":
            python_files.append(candidate)
        elif candidate.suffix == ".json":
            json_files.append(candidate)

    parsed_trees: dict[Path, ast.Module] = {}
    for py_file in python_files:
        rel = py_file.relative_to(resolved_root).as_posix()
        try:
            source_text = py_file.read_text(encoding="utf-8")
            parsed_trees[py_file] = ast.parse(source_text, filename=rel)
        except UnicodeDecodeError:
            findings.append(
                PreBuildPruneFinding(
                    code="pre_build.python_syntax_error",
                    root_cause_class="syntax_error",
                    relative_path=rel,
                    message="Python source file is not valid UTF-8",
                )
            )
        except SyntaxError as exc:
            findings.append(
                PreBuildPruneFinding(
                    code="pre_build.python_syntax_error",
                    root_cause_class="syntax_error",
                    relative_path=rel,
                    line=exc.lineno,
                    message=_sanitize_portable_text(
                        f"Python syntax error: {exc.msg or 'invalid syntax'}"
                    ),
                )
            )

    for json_file in json_files:
        rel = json_file.relative_to(resolved_root).as_posix()
        try:
            json.loads(json_file.read_text(encoding="utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            findings.append(
                PreBuildPruneFinding(
                    code="pre_build.json_syntax_error",
                    root_cause_class="json_syntax_error",
                    relative_path=rel,
                    line=getattr(exc, "lineno", None),
                    message=_sanitize_portable_text(f"invalid JSON metadata: {exc}"),
                )
            )

    sbom_path = resolved_root / ".literate" / "sbom.cdx.json"
    if require_sbom and (not sbom_path.is_file() or sbom_path.is_symlink()):
        findings.append(
            PreBuildPruneFinding(
                code="pre_build.sbom_missing",
                root_cause_class="sbom_missing",
                relative_path=".literate/sbom.cdx.json",
                message="required CycloneDX source SBOM is missing",
            )
        )

    local_roots = _collect_local_module_roots(resolved_root, python_files)
    declared_packages = _extract_declared_packages(
        resolved_root, allowed_external_packages
    )
    stdlib_names = sys.stdlib_module_names | {"__future__"}

    for py_file, tree in parsed_trees.items():
        rel = py_file.relative_to(resolved_root).as_posix()
        reported_modules: set[str] = set()
        for module_name, lineno in _iter_runtime_imports(tree):
            if module_name in stdlib_names or module_name in local_roots:
                continue
            if _normalize_package_name(module_name) in declared_packages:
                continue
            if module_name in reported_modules:
                continue
            reported_modules.add(module_name)
            findings.append(
                PreBuildPruneFinding(
                    code="pre_build.import_sbom_mismatch",
                    root_cause_class="import_bom_mismatch",
                    relative_path=rel,
                    line=lineno,
                    message=(
                        f"imported module '{module_name}' is absent from generated "
                        "source paths and declared dependency or SBOM metadata"
                    ),
                )
            )

    checked_entrypoints = 0
    for spec in declared_entrypoints:
        checked_entrypoints += 1
        if ":" not in spec:
            findings.append(
                PreBuildPruneFinding(
                    code="pre_build.entrypoint_missing",
                    root_cause_class="entrypoint_signature_mismatch",
                    relative_path=spec,
                    message="entrypoint must use 'module:callable' format",
                )
            )
            continue
        target_module, callable_name = spec.split(":", 1)
        target_file = _resolve_entrypoint_file(resolved_root, target_module.strip())
        if target_file is None or target_file not in parsed_trees:
            findings.append(
                PreBuildPruneFinding(
                    code="pre_build.entrypoint_missing",
                    root_cause_class="entrypoint_signature_mismatch",
                    relative_path=target_module.strip(),
                    message=(
                        f"declared entrypoint module '{target_module.strip()}' "
                        "not found"
                    ),
                )
            )
            continue
        rel = target_file.relative_to(resolved_root).as_posix()
        fn_name = callable_name.strip()
        fn_node = next(
            (
                node
                for node in parsed_trees[target_file].body
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                and node.name == fn_name
            ),
            None,
        )
        if fn_node is None:
            findings.append(
                PreBuildPruneFinding(
                    code="pre_build.entrypoint_missing",
                    root_cause_class="entrypoint_signature_mismatch",
                    relative_path=rel,
                    message=f"declared entrypoint callable '{fn_name}' is not defined",
                )
            )
            continue
        required = _required_positional_args(fn_node)
        if required > 0:
            findings.append(
                PreBuildPruneFinding(
                    code="pre_build.entrypoint_signature_mismatch",
                    root_cause_class="entrypoint_signature_mismatch",
                    relative_path=rel,
                    line=fn_node.lineno,
                    message=(
                        f"declared zero-argument entrypoint '{fn_name}' requires "
                        f"{required} positional argument(s)"
                    ),
                )
            )

    for py_file in python_files:
        if py_file.name == "__main__.py":
            checked_entrypoints += _check_main_zero_arg_calls(
                resolved_root, py_file, parsed_trees, findings
            )

    return PreBuildPruneReport(
        findings=tuple(findings),
        checked_python_files=len(python_files),
        checked_json_files=len(json_files),
        checked_entrypoints=checked_entrypoints,
    )


def classify_root_cause(
    failure: StandardNodeFailureEvidence, raw: str | None
) -> tuple[str, str]:
    """Return (root_cause_class, sanitized_fact) for one candidate rejection."""

    if (
        failure.phase is StandardNodeFailurePhase.ACCEPT
        and failure.code == "component_acceptance.rust_harness_result_mismatch"
    ):
        return (
            "native_acceptance_result_mismatch",
            "the independent native library verifier rejected the generated public "
            "results; recheck every approved public boundary behavior and exact "
            "static error before producing a complete fresh replacement",
        )
    if (
        failure.phase is StandardNodeFailurePhase.ACCEPT
        and failure.code == "component_acceptance.native_root_result_mismatch"
    ):
        from literate_ai.contracts.executable_components import (
            NATIVE_ROOT_VALUE_MISMATCH_FEEDBACK,
        )

        return (
            "native_acceptance_result_mismatch",
            NATIVE_ROOT_VALUE_MISMATCH_FEEDBACK,
        )

    if failure.code == "pre_build.symlink_escape":
        return (
            "symlink_escape",
            "pre-build static pruning refused a symbolic link escaping the generated "
            "source root",
        )
    if failure.code == "pre_build.python_syntax_error":
        return (
            "syntax_error",
            _sanitize_portable_text(raw)
            if isinstance(raw, str) and raw.strip()
            else "pre-build static pruning detected a Python syntax error",
        )
    if failure.code == "pre_build.json_syntax_error":
        return (
            "json_syntax_error",
            _sanitize_portable_text(raw)
            if isinstance(raw, str) and raw.strip()
            else "pre-build static pruning detected invalid JSON metadata",
        )
    if failure.code == "pre_build.sbom_missing":
        return (
            "sbom_missing",
            "pre-build static pruning detected that source/.literate/sbom.cdx.json "
            "is missing",
        )
    if failure.code == "pre_build.import_sbom_mismatch":
        return (
            "import_bom_mismatch",
            _sanitize_portable_text(raw)
            if isinstance(raw, str) and raw.strip()
            else "pre-build static pruning detected an imported module absent from "
            "generated source paths and declared dependency metadata",
        )
    if failure.code in {
        "pre_build.entrypoint_missing",
        "pre_build.entrypoint_signature_mismatch",
    }:
        return (
            "entrypoint_signature_mismatch",
            _sanitize_portable_text(raw)
            if isinstance(raw, str) and raw.strip()
            else "pre-build static pruning detected a missing or incompatible "
            "entrypoint signature",
        )

    phase = failure.phase.value
    excerpt = raw[:8192] if isinstance(raw, str) else ""
    if excerpt:
        match = _MISSING_INCLUDE.search(excerpt)
        if match is not None:
            return (
                "missing_include",
                f"generated {phase} failed because required file "
                f"{match.group(1)} was unavailable to a generated target",
            )
        for fact in _GENERATED_TEST_FACTS:
            if fact in excerpt:
                return (
                    "generated_test_protocol",
                    f"generated {phase} failed because its {fact}",
                )
        for fact in _GENERATED_BUILD_FACTS:
            if fact in excerpt:
                return (
                    "missing_declared_export",
                    "generated build failed because it did not produce the exact "
                    "declared export",
                )
        if _IMPORT_BOM_MISMATCH_FACT in excerpt:
            return (
                "import_bom_mismatch",
                "generated build failed because an imported module is absent from "
                "both generated source paths and declared dependency metadata",
            )
        module_match = _MODULE_NOT_FOUND.search(excerpt)
        if module_match is not None:
            return (
                "import_bom_mismatch",
                f"generated {phase} failed because module '{module_match.group(1)}' "
                "was unavailable to the generated runtime",
            )
        if _ZIPAPP_ARGV_FAILURE.search(excerpt) is not None:
            return (
                "entrypoint_signature_mismatch",
                "generated test failed because its Python zipapp entry point requires "
                "argv even though the archive invokes that callable with no arguments",
            )
        if _SYNTAX_ERROR.search(excerpt) is not None:
            return (
                "syntax_error",
                f"generated {phase} failed with a Python syntax error; regenerate "
                "syntactically valid source before rebuilding",
            )

    if failure.code == "dependencies.import-bom-mismatch":
        return (
            "import_bom_mismatch",
            "generated build failed because an imported module is absent from "
            "both generated source paths and declared dependency metadata",
        )
    if failure.code == "generated-test.failed":
        return (
            "generated_test_failed",
            f"generated source failed its {phase} command; regenerate a complete "
            "replacement whose source, generated tests, and build metadata agree",
        )
    if failure.code == "builder.generated-source-rejected":
        return (
            "build_rejected",
            f"generated source failed its {phase} command; regenerate a complete "
            "replacement whose source, generated tests, and build metadata agree",
        )
    return (
        f"{phase}:{failure.code}",
        f"generated source failed its {phase} command; regenerate a complete "
        "replacement whose source, generated tests, and build metadata agree",
    )


def _safe_diagnostic(failure: StandardNodeFailureEvidence, raw: str | None) -> str:
    """Return only a bounded, portable fact that is useful for a fresh replacement."""

    _root_cause_class, fact = classify_root_cause(failure, raw)
    return _sanitize_portable_text(fact)


class FilesystemStandardCandidateRepairAdapter:
    """Retry allowlisted candidate rejection in a fresh sibling workspace.

    Enforces pre-build static/contract pruning helpers and a 2-strike
    Attack-the-Premise tripwire that halts blind retries after repeated failures
    sharing one observable root-cause class.
    """

    def __init__(
        self,
        diagnostics: Mapping[str, str],
        *,
        premise_challenge_strike_limit: int = 2,
        include_opaque_acceptance_in_tripwire: bool = False,
    ) -> None:
        if premise_challenge_strike_limit < 2:
            raise ValueError("premise_challenge_strike_limit must be at least 2")
        self._diagnostics = diagnostics
        self._premise_challenge_strike_limit = premise_challenge_strike_limit
        self._include_opaque_acceptance_in_tripwire = (
            include_opaque_acceptance_in_tripwire
        )
        self._failure_history: dict[tuple[str, str], list[ContentIdentity]] = {}
        self._last_root_cause_class: dict[str, str] = {}
        self._pre_build_diagnostics: dict[str, str] = {}
        self._premise_challenges: dict[str, PremiseChallengeDiagnostic] = {}

    @property
    def premise_challenges(self) -> Mapping[str, PremiseChallengeDiagnostic]:
        return dict(self._premise_challenges)

    def premise_challenge_for(
        self, component_revision: ContentIdentity
    ) -> PremiseChallengeDiagnostic | None:
        return self._premise_challenges.get(component_revision.uri)

    def prune_candidate(
        self,
        component_revision: ContentIdentity,
        source_root: Path,
        *,
        declared_entrypoints: Sequence[str] = (),
        allowed_external_packages: Sequence[str] = (),
        require_sbom: bool = False,
    ) -> PreBuildPruneReport:
        """Run pre-build static/contract pruning and record sanitized findings."""

        report = pre_build_prune_candidate(
            source_root,
            declared_entrypoints=declared_entrypoints,
            allowed_external_packages=allowed_external_packages,
            require_sbom=require_sbom,
        )
        if not report.passed:
            self._pre_build_diagnostics[component_revision.uri] = (
                report.to_sanitized_diagnostic()
            )
        else:
            self._pre_build_diagnostics.pop(component_revision.uri, None)
        return report

    def diagnose(
        self,
        failure: StandardNodeFailureEvidence,
        output: SourceGenerationRunOutput,
    ) -> CandidateRepairDiagnostic:
        if not isinstance(failure, StandardNodeFailureEvidence) or not isinstance(
            output, SourceGenerationRunOutput
        ):
            raise TypeError("candidate repair requires typed failure and source output")
        if output.candidate.component_revision != failure.component_revision:
            raise ValueError("candidate repair output names another Component")

        raw = self._diagnostics.get(
            failure.component_revision.uri
        ) or self._pre_build_diagnostics.get(failure.component_revision.uri)
        root_cause_class, sanitized_fact = classify_root_cause(failure, raw)
        self._last_root_cause_class[failure.component_revision.uri] = root_cause_class

        initially_retryable = (
            failure.code in _RETRYABLE_CODES
            and failure.phase
            in {
                StandardNodeFailurePhase.BUILD,
                StandardNodeFailurePhase.TEST,
            }
        ) or (
            failure.phase is StandardNodeFailurePhase.ACCEPT
            and failure.code
            in {
                "component_acceptance.rust_harness_result_mismatch",
                "component_acceptance.native_root_result_mismatch",
            }
        )

        key = (failure.component_revision.uri, root_cause_class)
        history = self._failure_history.setdefault(key, [])
        history.append(failure.identity)
        strike_count = len(history)

        tripwire_eligible = initially_retryable and (
            root_cause_class != "native_acceptance_result_mismatch"
            or self._include_opaque_acceptance_in_tripwire
        )
        if tripwire_eligible and strike_count >= self._premise_challenge_strike_limit:
            checks = _PREMISE_CHECKS_BY_CLASS.get(
                root_cause_class,
                (
                    "Verify the Component specification, Flavor contract, and build "
                    "inputs for an underlying premise mismatch before retrying.",
                ),
            )
            summary = _sanitize_portable_text(
                f"premise-challenge tripwire ({strike_count}-strike halt) for "
                f"root-cause class '{root_cause_class}': blind retry halted after "
                f"{strike_count} rejections sharing one root-cause class. "
                f"Observed fact: {sanitized_fact}. "
                "Premise checks: "
                + " ".join(f"[{idx + 1}] {c}" for idx, c in enumerate(checks))
            )
            self._premise_challenges[failure.component_revision.uri] = (
                PremiseChallengeDiagnostic(
                    component_revision=failure.component_revision,
                    phase=failure.phase,
                    code=failure.code,
                    root_cause_class=root_cause_class,
                    strike_count=strike_count,
                    failure_evidence_identities=tuple(history),
                    premise_checks=checks,
                    sanitized_summary=summary,
                )
            )
            return CandidateRepairDiagnostic(
                failure.component_revision,
                failure.phase,
                failure.code,
                summary,
                CandidateFailureClassification.TERMINAL,
                failure.identity,
            )

        return CandidateRepairDiagnostic(
            failure.component_revision,
            failure.phase,
            failure.code,
            _sanitize_portable_text(sanitized_fact),
            (
                CandidateFailureClassification.RETRYABLE
                if initially_retryable
                else CandidateFailureClassification.TERMINAL
            ),
            failure.identity,
        )

    def prepare_repair(
        self,
        original: PreparedComponentGenerationNode[object, object],
        diagnostic: CandidateRepairDiagnostic,
        predecessor_attempt_identities: tuple[ContentIdentity, ...],
    ) -> PreparedComponentGenerationNode[object, object]:
        if not isinstance(original, PreparedComponentGenerationNode):
            raise TypeError("candidate repair requires one prepared Component")
        if (
            not isinstance(diagnostic, CandidateRepairDiagnostic)
            or diagnostic.classification is not CandidateFailureClassification.RETRYABLE
            or not predecessor_attempt_identities
            or len(predecessor_attempt_identities) > 2
            or any(
                not isinstance(item, ContentIdentity)
                for item in predecessor_attempt_identities
            )
            or len({item.uri for item in predecessor_attempt_identities})
            != len(predecessor_attempt_identities)
            or diagnostic.component_revision != original.plan.component_revision
        ):
            raise ValueError("candidate repair request is not an exact retryable chain")
        root_cause_class = self._last_root_cause_class.get(
            diagnostic.component_revision.uri, diagnostic.code
        )
        prompt = (
            original.request.prompt
            + (
                "\n\n## Bounded candidate-repair evidence\n"
                f"Root-cause class: {root_cause_class}\n"
                f"Failure: {diagnostic.sanitized_text}\n"
                f"Diagnostic identity: {diagnostic.identity.uri}\n"
                "Predecessor candidate attempt identities:\n"
                + "".join(
                    f"- {identity.uri}\n" for identity in predecessor_attempt_identities
                )
                + "Attack the root cause directly; a repeated rejection in the same "
                "root-cause class triggers the 2-strike premise-challenge halt.\n"
                "Produce a complete fresh replacement; do not reuse prior candidate "
                "files.\n"
            ).encode()
        )
        request = replace(
            original.request.request,
            prompt_identity=_prompt_identity(prompt),
        )
        original_workspace = Path(original.workspace.locator).resolve(strict=True)
        workspace = FilesystemComponentWorkspaceAllocator(
            original_workspace.parent
        ).allocate(original.plan)
        return replace(
            original,
            request=PreparedComponentGenerationRequest(request, prompt),
            workspace=workspace,
        )


__all__ = [
    "PRE_BUILD_RETRYABLE_CODES",
    "PRE_BUILD_TERMINAL_CODES",
    "FilesystemStandardCandidateRepairAdapter",
    "PreBuildPruneFinding",
    "PreBuildPruneReport",
    "PremiseChallengeDiagnostic",
    "classify_root_cause",
    "pre_build_prune_candidate",
]
