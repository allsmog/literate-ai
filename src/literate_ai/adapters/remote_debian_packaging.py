"""Serializable remote Debian package construction, inspection, and verification.

Implements ADR 0045 (Debian Package Worker Custody):
- Non-Linux controllers never execute local ``dpkg-deb`` or forge inspection evidence.
- Compatible remote Linux workers construct ``.deb`` archives under worker ``OBJ_DIR``
  using an exact bound ``dpkg-deb`` binary, independently inspect the produced archive
  in a fresh staging root without installing or executing maintainer scripts, and
  return typed evidence alongside the ``.deb`` bytes.
- The controller verifies worker identity, route identity, tool identity, transfer
  integrity, replay uniqueness, worker-side inspection consistency, and pure-Python
  archive verification before admitting the package.
"""

from __future__ import annotations

import gzip
import hashlib
import io
import json
import os
import platform
import shlex
import shutil
import stat
import subprocess
import tarfile
import tempfile
import threading
import time
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from literate_ai.adapters._processes import run_with_tree_kill
from literate_ai.adapters.debian_packaging import (
    DebianPackageAdapter,
    DebianPackageProjection,
    DpkgDebToolBinding,
    debian_architecture,
    debian_packager_identity,
    project_debian_package,
    verify_debian_package_bytes,
)
from literate_ai.adapters.remote_transport import (
    BoundedRemoteProcessRunner,
    RemoteWorkerTransport,
    SshTransportError,
)
from literate_ai.adapters.ssh_execution import (
    POSIX_REMOTE_TOOL_PATH_PREFIX,
    _posix_launcher_selection,
    _posix_path,
)
from literate_ai.application.packaging import PackagingError
from literate_ai.contracts import (
    BlobRef,
    ContentIdentity,
    ExecutionWorker,
    ExecutionWorkerKind,
    PackagePlan,
    PackageResult,
    canonical_identity,
    canonical_json_bytes,
)

REMOTE_DEBIAN_TOOL_OBSERVATION_SCHEMA = "literate-ai/remote-debian-tool-observation@1"
REMOTE_DEBIAN_PACKAGE_REQUEST_SCHEMA = "literate-ai/remote-debian-package-request@1"
REMOTE_DEBIAN_INSPECTION_EVIDENCE_SCHEMA = (
    "literate-ai/remote-debian-inspection-evidence@1"
)
REMOTE_DEBIAN_PACKAGE_RESPONSE_SCHEMA = "literate-ai/remote-debian-package-response@1"
REMOTE_DEBIAN_CUSTODY_RECORD_SCHEMA = "literate-ai/remote-debian-custody@1"


class RemoteDebianPackagingError(PackagingError):
    """Fail-closed remote Debian packaging refusal with a stable error code."""

    def __init__(self, code: str, message: str) -> None:
        self.code = code
        self.message = message
        super().__init__(f"{code}: {message}")


def _require_str(value: object, *, label: str, code: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise RemoteDebianPackagingError(code, f"{label} must be a non-empty string")
    return value


def _require_bool(value: object, *, label: str, code: str) -> bool:
    if not isinstance(value, bool):
        raise RemoteDebianPackagingError(code, f"{label} must be a boolean")
    return value


def _require_int(value: object, *, label: str, code: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise RemoteDebianPackagingError(
            code, f"{label} must be a non-negative integer"
        )
    return value


def _sha256_uri(data: bytes) -> str:
    return "sha256:" + hashlib.sha256(data).hexdigest()


@dataclass(frozen=True, slots=True)
class RemoteDebianToolObservation:
    """Exact tool and OS observation reported by a remote Debian worker."""

    worker_identity: str
    platform_system: str
    worker_architecture: str
    tool_identity: str
    tool_command: tuple[str, ...]
    tool_binary_digest: str
    tool_version: str

    def to_dict(self) -> dict[str, object]:
        return {
            "schema": REMOTE_DEBIAN_TOOL_OBSERVATION_SCHEMA,
            "worker_identity": self.worker_identity,
            "platform_system": self.platform_system,
            "worker_architecture": self.worker_architecture,
            "tool_identity": self.tool_identity,
            "tool_command": list(self.tool_command),
            "tool_binary_digest": self.tool_binary_digest,
            "tool_version": self.tool_version,
        }

    @property
    def identity(self) -> ContentIdentity:
        return canonical_identity(self.to_dict())

    @classmethod
    def from_dict(cls, raw: object) -> RemoteDebianToolObservation:
        if (
            not isinstance(raw, Mapping)
            or raw.get("schema") != REMOTE_DEBIAN_TOOL_OBSERVATION_SCHEMA
        ):
            raise RemoteDebianPackagingError(
                "package.remote_evidence_incomplete",
                "remote Debian tool observation is missing or has an unknown schema",
            )
        command = raw.get("tool_command")
        if (
            not isinstance(command, list)
            or not command
            or any(not isinstance(item, str) or not item for item in command)
        ):
            raise RemoteDebianPackagingError(
                "package.remote_evidence_incomplete",
                "remote Debian tool observation command is invalid",
            )
        return cls(
            worker_identity=_require_str(
                raw.get("worker_identity"),
                label="worker_identity",
                code="package.remote_evidence_incomplete",
            ),
            platform_system=_require_str(
                raw.get("platform_system"),
                label="platform_system",
                code="package.remote_evidence_incomplete",
            ),
            worker_architecture=_require_str(
                raw.get("worker_architecture"),
                label="worker_architecture",
                code="package.remote_evidence_incomplete",
            ),
            tool_identity=_require_str(
                raw.get("tool_identity"),
                label="tool_identity",
                code="package.remote_evidence_incomplete",
            ),
            tool_command=tuple(command),
            tool_binary_digest=_require_str(
                raw.get("tool_binary_digest"),
                label="tool_binary_digest",
                code="package.remote_evidence_incomplete",
            ),
            tool_version=_require_str(
                raw.get("tool_version"),
                label="tool_version",
                code="package.remote_evidence_incomplete",
            ),
        )


@dataclass(frozen=True, slots=True)
class RemoteDebianPackageRequest:
    """Serializable remote Debian package construction request."""

    request_id: str
    worker_identity: str
    catalog_identity: str
    observation_identity: str
    expected_tool_identity: str
    package_plan: dict[str, object]
    debian_projection: dict[str, object]
    input_archive_sha256: str
    input_archive_size: int
    target_architecture: str

    def to_dict(self) -> dict[str, object]:
        return {
            "schema": REMOTE_DEBIAN_PACKAGE_REQUEST_SCHEMA,
            "request_id": self.request_id,
            "worker_identity": self.worker_identity,
            "catalog_identity": self.catalog_identity,
            "observation_identity": self.observation_identity,
            "expected_tool_identity": self.expected_tool_identity,
            "package_plan": self.package_plan,
            "debian_projection": self.debian_projection,
            "input_archive_sha256": self.input_archive_sha256,
            "input_archive_size": self.input_archive_size,
            "target_architecture": self.target_architecture,
        }

    @property
    def identity(self) -> ContentIdentity:
        return canonical_identity(self.to_dict())

    @classmethod
    def from_dict(cls, raw: object) -> RemoteDebianPackageRequest:
        if (
            not isinstance(raw, Mapping)
            or raw.get("schema") != REMOTE_DEBIAN_PACKAGE_REQUEST_SCHEMA
        ):
            raise RemoteDebianPackagingError(
                "package.remote_evidence_incomplete",
                "remote Debian package request is missing or has an unknown schema",
            )
        plan = raw.get("package_plan")
        projection = raw.get("debian_projection")
        if not isinstance(plan, Mapping) or not isinstance(projection, Mapping):
            raise RemoteDebianPackagingError(
                "package.remote_evidence_incomplete",
                "remote Debian package request plan or projection is invalid",
            )
        return cls(
            request_id=_require_str(
                raw.get("request_id"),
                label="request_id",
                code="package.remote_evidence_incomplete",
            ),
            worker_identity=_require_str(
                raw.get("worker_identity"),
                label="worker_identity",
                code="package.remote_evidence_incomplete",
            ),
            catalog_identity=_require_str(
                raw.get("catalog_identity"),
                label="catalog_identity",
                code="package.remote_evidence_incomplete",
            ),
            observation_identity=_require_str(
                raw.get("observation_identity"),
                label="observation_identity",
                code="package.remote_evidence_incomplete",
            ),
            expected_tool_identity=_require_str(
                raw.get("expected_tool_identity"),
                label="expected_tool_identity",
                code="package.remote_evidence_incomplete",
            ),
            package_plan=dict(plan),
            debian_projection=dict(projection),
            input_archive_sha256=_require_str(
                raw.get("input_archive_sha256"),
                label="input_archive_sha256",
                code="package.remote_evidence_incomplete",
            ),
            input_archive_size=_require_int(
                raw.get("input_archive_size"),
                label="input_archive_size",
                code="package.remote_evidence_incomplete",
            ),
            target_architecture=_require_str(
                raw.get("target_architecture"),
                label="target_architecture",
                code="package.remote_evidence_incomplete",
            ),
        )


@dataclass(frozen=True, slots=True)
class RemoteDebianInspectionEvidence:
    """Worker-side independent inspection evidence derived in a fresh staging root."""

    request_identity: str
    worker_identity: str
    tool_identity: str
    pre_tool_identity: str
    post_tool_identity: str
    constructed_under_obj_dir: bool
    inspected_in_fresh_root: bool
    deb_sha256: str
    deb_size: int
    package_name: str
    package_version: str
    architecture: str
    depends: tuple[str, ...]
    source_date_epoch: int
    control_sha256: str
    control_members: tuple[dict[str, object], ...]
    payload_members: tuple[dict[str, object], ...]
    dpkg_field_summary: dict[str, str]

    def to_dict(self) -> dict[str, object]:
        return {
            "schema": REMOTE_DEBIAN_INSPECTION_EVIDENCE_SCHEMA,
            "request_identity": self.request_identity,
            "worker_identity": self.worker_identity,
            "tool_identity": self.tool_identity,
            "pre_tool_identity": self.pre_tool_identity,
            "post_tool_identity": self.post_tool_identity,
            "constructed_under_obj_dir": self.constructed_under_obj_dir,
            "inspected_in_fresh_root": self.inspected_in_fresh_root,
            "deb_sha256": self.deb_sha256,
            "deb_size": self.deb_size,
            "package_name": self.package_name,
            "package_version": self.package_version,
            "architecture": self.architecture,
            "depends": list(self.depends),
            "source_date_epoch": self.source_date_epoch,
            "control_sha256": self.control_sha256,
            "control_members": list(self.control_members),
            "payload_members": list(self.payload_members),
            "dpkg_field_summary": dict(self.dpkg_field_summary),
        }

    @property
    def identity(self) -> ContentIdentity:
        return canonical_identity(self.to_dict())

    @classmethod
    def from_dict(cls, raw: object) -> RemoteDebianInspectionEvidence:
        if (
            not isinstance(raw, Mapping)
            or raw.get("schema") != REMOTE_DEBIAN_INSPECTION_EVIDENCE_SCHEMA
        ):
            raise RemoteDebianPackagingError(
                "package.remote_evidence_incomplete",
                "remote Debian inspection evidence is missing or has an unknown schema",
            )
        depends = raw.get("depends")
        control_members = raw.get("control_members")
        payload_members = raw.get("payload_members")
        fields = raw.get("dpkg_field_summary")
        if (
            not isinstance(depends, list)
            or any(not isinstance(item, str) for item in depends)
            or not isinstance(control_members, list)
            or any(not isinstance(item, Mapping) for item in control_members)
            or not isinstance(payload_members, list)
            or any(not isinstance(item, Mapping) for item in payload_members)
            or not isinstance(fields, Mapping)
            or any(
                not isinstance(k, str) or not isinstance(v, str)
                for k, v in fields.items()
            )
        ):
            raise RemoteDebianPackagingError(
                "package.remote_evidence_incomplete",
                "remote Debian inspection evidence fields are malformed",
            )
        return cls(
            request_identity=_require_str(
                raw.get("request_identity"),
                label="request_identity",
                code="package.remote_evidence_incomplete",
            ),
            worker_identity=_require_str(
                raw.get("worker_identity"),
                label="worker_identity",
                code="package.remote_evidence_incomplete",
            ),
            tool_identity=_require_str(
                raw.get("tool_identity"),
                label="tool_identity",
                code="package.remote_evidence_incomplete",
            ),
            pre_tool_identity=_require_str(
                raw.get("pre_tool_identity"),
                label="pre_tool_identity",
                code="package.remote_evidence_incomplete",
            ),
            post_tool_identity=_require_str(
                raw.get("post_tool_identity"),
                label="post_tool_identity",
                code="package.remote_evidence_incomplete",
            ),
            constructed_under_obj_dir=_require_bool(
                raw.get("constructed_under_obj_dir"),
                label="constructed_under_obj_dir",
                code="package.remote_evidence_incomplete",
            ),
            inspected_in_fresh_root=_require_bool(
                raw.get("inspected_in_fresh_root"),
                label="inspected_in_fresh_root",
                code="package.remote_evidence_incomplete",
            ),
            deb_sha256=_require_str(
                raw.get("deb_sha256"),
                label="deb_sha256",
                code="package.remote_evidence_incomplete",
            ),
            deb_size=_require_int(
                raw.get("deb_size"),
                label="deb_size",
                code="package.remote_evidence_incomplete",
            ),
            package_name=_require_str(
                raw.get("package_name"),
                label="package_name",
                code="package.remote_evidence_incomplete",
            ),
            package_version=_require_str(
                raw.get("package_version"),
                label="package_version",
                code="package.remote_evidence_incomplete",
            ),
            architecture=_require_str(
                raw.get("architecture"),
                label="architecture",
                code="package.remote_evidence_incomplete",
            ),
            depends=tuple(depends),
            source_date_epoch=_require_int(
                raw.get("source_date_epoch"),
                label="source_date_epoch",
                code="package.remote_evidence_incomplete",
            ),
            control_sha256=_require_str(
                raw.get("control_sha256"),
                label="control_sha256",
                code="package.remote_evidence_incomplete",
            ),
            control_members=tuple(dict(item) for item in control_members),
            payload_members=tuple(dict(item) for item in payload_members),
            dpkg_field_summary=dict(fields),
        )


@dataclass(frozen=True, slots=True)
class RemoteDebianPackageResponse:
    """Serializable remote Debian package construction and inspection response."""

    request_id: str
    request_identity: str
    worker_identity: str
    catalog_identity: str
    observation_identity: str
    pre_build_tool_identity: str
    post_build_tool_identity: str
    package_result: dict[str, object]
    deb_blob_ref: dict[str, object]
    inspection_evidence: RemoteDebianInspectionEvidence
    recovery_state: str = "clean"

    def to_dict(self) -> dict[str, object]:
        return {
            "schema": REMOTE_DEBIAN_PACKAGE_RESPONSE_SCHEMA,
            "request_id": self.request_id,
            "request_identity": self.request_identity,
            "worker_identity": self.worker_identity,
            "catalog_identity": self.catalog_identity,
            "observation_identity": self.observation_identity,
            "pre_build_tool_identity": self.pre_build_tool_identity,
            "post_build_tool_identity": self.post_build_tool_identity,
            "package_result": self.package_result,
            "deb_blob_ref": self.deb_blob_ref,
            "inspection_evidence": self.inspection_evidence.to_dict(),
            "recovery_state": self.recovery_state,
        }

    @property
    def identity(self) -> ContentIdentity:
        return canonical_identity(self.to_dict())

    @classmethod
    def from_dict(cls, raw: object) -> RemoteDebianPackageResponse:
        if (
            not isinstance(raw, Mapping)
            or raw.get("schema") != REMOTE_DEBIAN_PACKAGE_RESPONSE_SCHEMA
        ):
            raise RemoteDebianPackagingError(
                "package.remote_evidence_incomplete",
                "remote Debian package response is missing or has an unknown schema",
            )
        result = raw.get("package_result")
        blob_ref = raw.get("deb_blob_ref")
        if not isinstance(result, Mapping) or not isinstance(blob_ref, Mapping):
            raise RemoteDebianPackagingError(
                "package.remote_evidence_incomplete",
                "remote Debian package response result or blob_ref is invalid",
            )
        return cls(
            request_id=_require_str(
                raw.get("request_id"),
                label="request_id",
                code="package.remote_evidence_incomplete",
            ),
            request_identity=_require_str(
                raw.get("request_identity"),
                label="request_identity",
                code="package.remote_evidence_incomplete",
            ),
            worker_identity=_require_str(
                raw.get("worker_identity"),
                label="worker_identity",
                code="package.remote_evidence_incomplete",
            ),
            catalog_identity=_require_str(
                raw.get("catalog_identity"),
                label="catalog_identity",
                code="package.remote_evidence_incomplete",
            ),
            observation_identity=_require_str(
                raw.get("observation_identity"),
                label="observation_identity",
                code="package.remote_evidence_incomplete",
            ),
            pre_build_tool_identity=_require_str(
                raw.get("pre_build_tool_identity"),
                label="pre_build_tool_identity",
                code="package.remote_evidence_incomplete",
            ),
            post_build_tool_identity=_require_str(
                raw.get("post_build_tool_identity"),
                label="post_build_tool_identity",
                code="package.remote_evidence_incomplete",
            ),
            package_result=dict(result),
            deb_blob_ref=dict(blob_ref),
            inspection_evidence=RemoteDebianInspectionEvidence.from_dict(
                raw.get("inspection_evidence")
            ),
            recovery_state=_require_str(
                raw.get("recovery_state", "clean"),
                label="recovery_state",
                code="package.remote_evidence_incomplete",
            ),
        )


def _write_deterministic_input_archive(
    materialized_root: Path,
    destination: Path,
) -> tuple[str, int]:
    """Pack materialized package inputs into a deterministic ``.tar.gz``."""
    root = materialized_root.resolve(strict=True)
    temporary = destination.with_name(destination.name + ".partial")
    destination.parent.mkdir(parents=True, exist_ok=True)
    try:
        with (
            temporary.open("wb") as raw,
            gzip.GzipFile(fileobj=raw, mode="wb", mtime=0, filename="") as gz,
            tarfile.open(fileobj=gz, mode="w") as archive,
        ):
            for item in sorted(root.rglob("*")):
                if item.is_dir():
                    continue
                if item.is_symlink() or not item.is_file():
                    raise RemoteDebianPackagingError(
                        "package.remote_input_invalid",
                        f"unsupported package input entry: {item.relative_to(root)}",
                    )
                info = tarfile.TarInfo(item.relative_to(root).as_posix())
                info.size = item.stat().st_size
                info.mode = 0o755 if item.stat().st_mode & 0o111 else 0o644
                info.mtime = 0
                info.uid = 0
                info.gid = 0
                info.uname = ""
                info.gname = ""
                with item.open("rb") as stream:
                    archive.addfile(info, stream)
        content = temporary.read_bytes()
        os.replace(temporary, destination)
        return _sha256_uri(content), len(content)
    finally:
        temporary.unlink(missing_ok=True)


def _extract_input_archive_safely(archive_path: Path, destination: Path) -> None:
    destination.mkdir(parents=True, exist_ok=True)
    resolved_dest = destination.resolve(strict=True)
    with tarfile.open(archive_path, mode="r:gz") as archive:
        for member in archive.getmembers():
            if not member.isfile() or member.issym() or member.islnk():
                raise RemoteDebianPackagingError(
                    "package.remote_input_invalid",
                    f"input archive contains unsafe entry {member.name!r}",
                )
            rel = Path(member.name)
            if rel.is_absolute() or ".." in rel.parts:
                raise RemoteDebianPackagingError(
                    "package.remote_input_invalid",
                    f"remote package input archive path escapes root: {member.name!r}",
                )
            target = (resolved_dest / rel).resolve()
            if not target.is_relative_to(resolved_dest):
                raise RemoteDebianPackagingError(
                    "package.remote_input_invalid",
                    f"remote package input archive path escapes root: {member.name!r}",
                )
            target.parent.mkdir(parents=True, exist_ok=True)
            stream = archive.extractfile(member)
            if stream is None:
                raise RemoteDebianPackagingError(
                    "package.remote_input_invalid",
                    f"unable to extract {member.name!r}",
                )
            target.write_bytes(stream.read())
            target.chmod(0o755 if member.mode & 0o111 else 0o644)


def _write_remote_bundle(
    *,
    deb_path: Path,
    response_path: Path,
    bundle_path: Path,
) -> tuple[str, int]:
    """Pack ``package.deb`` and ``response.json`` into ``remote-evidence.tar.gz``."""
    temporary = bundle_path.with_name(bundle_path.name + ".partial")
    bundle_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with (
            temporary.open("wb") as raw,
            gzip.GzipFile(fileobj=raw, mode="wb", mtime=0, filename="") as gz,
            tarfile.open(fileobj=gz, mode="w") as archive,
        ):
            for name, source in (
                ("package.deb", deb_path),
                ("response.json", response_path),
            ):
                data = source.read_bytes()
                info = tarfile.TarInfo(name)
                info.size = len(data)
                info.mode = 0o644
                info.mtime = 0
                info.uid = 0
                info.gid = 0
                info.uname = ""
                info.gname = ""
                archive.addfile(info, io.BytesIO(data))
        body = temporary.read_bytes()
        os.replace(temporary, bundle_path)
        return _sha256_uri(body), len(body)
    finally:
        temporary.unlink(missing_ok=True)


def _extract_remote_bundle(
    bundle_path: Path,
) -> tuple[bytes, RemoteDebianPackageResponse]:
    try:
        with tarfile.open(bundle_path, mode="r:gz") as archive:
            names = {member.name for member in archive.getmembers()}
            if names != {"package.deb", "response.json"}:
                raise RemoteDebianPackagingError(
                    "package.remote_evidence_incomplete",
                    "remote Debian bundle must contain package.deb and response.json",
                )
            deb_stream = archive.extractfile("package.deb")
            resp_stream = archive.extractfile("response.json")
            if deb_stream is None or resp_stream is None:
                raise RemoteDebianPackagingError(
                    "package.remote_evidence_incomplete",
                    "remote Debian bundle members are unreadable",
                )
            deb_bytes = deb_stream.read()
            response_raw = json.loads(resp_stream.read().decode("utf-8"))
    except RemoteDebianPackagingError:
        raise
    except (OSError, tarfile.TarError, UnicodeError, json.JSONDecodeError) as exc:
        raise RemoteDebianPackagingError(
            "package.remote_transfer_corrupt",
            f"remote Debian evidence bundle is unreadable: {exc}",
        ) from exc
    return deb_bytes, RemoteDebianPackageResponse.from_dict(response_raw)


def observe_worker_debian_tool(
    worker_identity: str,
    *,
    command: tuple[str, ...] = ("dpkg-deb",),
) -> RemoteDebianToolObservation:
    """Observe the Linux platform and exact bound ``dpkg-deb`` on a worker."""
    current_system = platform.system().casefold()
    if current_system != "linux":
        raise RemoteDebianPackagingError(
            "package.no_compatible_debian_worker",
            f"Debian packaging requires a Linux worker; observed {platform.system()}",
        )
    try:
        tool = DpkgDebToolBinding.discover(command)
        machine = platform.machine()
        worker_arch = debian_architecture(machine, machine)
    except PackagingError as exc:
        raise RemoteDebianPackagingError(
            "package.no_compatible_debian_worker",
            str(exc),
        ) from exc
    return RemoteDebianToolObservation(
        worker_identity=worker_identity,
        platform_system=current_system,
        worker_architecture=worker_arch,
        tool_identity=tool.identity.uri,
        tool_command=tool.command,
        tool_binary_digest=tool.executable_identity,
        tool_version=tool.version,
    )


def _run_dpkg_deb(
    tool: DpkgDebToolBinding,
    args: tuple[str, ...],
    *,
    cwd: Path,
) -> bytes:
    completed = subprocess.run(
        [*tool.command, *args],
        cwd=cwd,
        capture_output=True,
        check=False,
    )
    if completed.returncode != 0:
        detail = completed.stderr.decode("utf-8", errors="replace").strip()
        raise RemoteDebianPackagingError(
            "package.remote_inspection_mismatch",
            f"dpkg-deb inspection failed ({completed.returncode}): {detail}",
        )
    return completed.stdout


def _normalize_tar_member_path(name: str) -> str:
    cleaned = name.strip()
    if cleaned in {".", "./", "/"}:
        return "/"
    if cleaned.startswith("./"):
        cleaned = cleaned[1:]
    if not cleaned.startswith("/"):
        cleaned = "/" + cleaned
    cleaned = cleaned.rstrip("/") or "/"
    return cleaned


def _inspect_tar_stream(
    raw_tar: bytes,
    *,
    expected_epoch: int,
) -> tuple[dict[str, object], ...]:
    facts: list[dict[str, object]] = []
    with tarfile.open(fileobj=io.BytesIO(raw_tar), mode="r:*") as archive:
        for member in archive.getmembers():
            member_path = _normalize_tar_member_path(member.name)
            if (
                member.issym()
                or member.islnk()
                or not (member.isfile() or member.isdir())
            ):
                raise RemoteDebianPackagingError(
                    "package.remote_inspection_mismatch",
                    f"inspected Debian archive contains unsafe entry {member.name!r}",
                )
            if member.mtime != expected_epoch or member.uid != 0 or member.gid != 0:
                raise RemoteDebianPackagingError(
                    "package.remote_inspection_mismatch",
                    f"inspected entry {member.name!r} has non-canonical metadata",
                )
            if member.isfile():
                stream = archive.extractfile(member)
                if stream is None:
                    raise RemoteDebianPackagingError(
                        "package.remote_inspection_mismatch",
                        f"unable to read inspected entry {member.name!r}",
                    )
                body = stream.read()
                facts.append(
                    {
                        "path": member_path,
                        "kind": "file",
                        "mode": stat.S_IMODE(member.mode),
                        "uid": member.uid,
                        "gid": member.gid,
                        "size": len(body),
                        "sha256": _sha256_uri(body),
                    }
                )
            else:
                facts.append(
                    {
                        "path": member_path,
                        "kind": "dir",
                        "mode": stat.S_IMODE(member.mode),
                        "uid": member.uid,
                        "gid": member.gid,
                        "size": 0,
                        "sha256": None,
                    }
                )
    facts.sort(key=lambda entry: (str(entry["path"]), str(entry["kind"])))
    return tuple(facts)


def inspect_deb_with_bound_tool(
    deb_path: Path,
    tool: DpkgDebToolBinding,
    *,
    projection: DebianPackageProjection,
    request_identity: str,
    worker_identity: str,
    obj_dir: Path,
) -> RemoteDebianInspectionEvidence:
    """Independently inspect a produced ``.deb`` in a fresh root beneath ``obj_dir``.

    Never installs the package or runs maintainer scripts. Revalidates the bound
    ``dpkg-deb`` tool before and after inspection.
    """
    obj_root = obj_dir.resolve()
    obj_root.mkdir(parents=True, exist_ok=True)
    inspect_root = Path(tempfile.mkdtemp(prefix="deb-inspect-", dir=obj_root))
    try:
        try:
            tool.require_unchanged()
        except PackagingError as exc:
            raise RemoteDebianPackagingError(
                "package.remote_tool_changed", str(exc)
            ) from exc
        pre_tool_identity = tool.identity.uri
        staged_deb = inspect_root / deb_path.name
        shutil.copyfile(deb_path, staged_deb)
        deb_bytes = staged_deb.read_bytes()

        fields: dict[str, str] = {}
        for field_name in ("Package", "Version", "Architecture", "Depends"):
            raw_field = _run_dpkg_deb(
                tool, ("--field", str(staged_deb), field_name), cwd=inspect_root
            )
            fields[field_name] = raw_field.decode("utf-8", errors="strict").strip()

        ctrl_tar = _run_dpkg_deb(
            tool, ("--ctrl-tarfile", str(staged_deb)), cwd=inspect_root
        )
        fsys_tar = _run_dpkg_deb(
            tool, ("--fsys-tarfile", str(staged_deb)), cwd=inspect_root
        )

        control_members = _inspect_tar_stream(
            ctrl_tar, expected_epoch=projection.source_date_epoch
        )
        payload_members = _inspect_tar_stream(
            fsys_tar, expected_epoch=projection.source_date_epoch
        )
        control_file = next(
            (
                entry
                for entry in control_members
                if entry["path"] == "/control" and entry["kind"] == "file"
            ),
            None,
        )
        if control_file is None or not isinstance(control_file["sha256"], str):
            raise RemoteDebianPackagingError(
                "package.remote_inspection_mismatch",
                "inspected Debian control archive is missing /control",
            )
        depends_raw = fields.get("Depends", "")
        depends = tuple(item.strip() for item in depends_raw.split(",") if item.strip())
        try:
            tool.require_unchanged()
        except PackagingError as exc:
            raise RemoteDebianPackagingError(
                "package.remote_tool_changed", str(exc)
            ) from exc
        post_tool_identity = tool.identity.uri
        return RemoteDebianInspectionEvidence(
            request_identity=request_identity,
            worker_identity=worker_identity,
            tool_identity=tool.identity.uri,
            pre_tool_identity=pre_tool_identity,
            post_tool_identity=post_tool_identity,
            constructed_under_obj_dir=True,
            inspected_in_fresh_root=True,
            deb_sha256=_sha256_uri(deb_bytes),
            deb_size=len(deb_bytes),
            package_name=fields["Package"],
            package_version=fields["Version"],
            architecture=fields["Architecture"],
            depends=depends,
            source_date_epoch=projection.source_date_epoch,
            control_sha256=control_file["sha256"],
            control_members=control_members,
            payload_members=payload_members,
            dpkg_field_summary=fields,
        )
    finally:
        shutil.rmtree(inspect_root, ignore_errors=True)


def execute_worker_debian_package(
    request: RemoteDebianPackageRequest,
    *,
    input_archive: Path,
    obj_dir: Path,
    output_deb: Path,
    output_response: Path,
    output_bundle: Path | None = None,
    dpkg_command: tuple[str, ...] = ("dpkg-deb",),
    cancel_event: threading.Event | None = None,
) -> RemoteDebianPackageResponse:
    """Execute one remote Debian package request strictly beneath worker ``obj_dir``."""
    if cancel_event is not None and cancel_event.is_set():
        raise RemoteDebianPackagingError(
            "package.remote_cancelled",
            "remote Debian package construction was cancelled before start",
        )
    if platform.system().casefold() != "linux":
        raise RemoteDebianPackagingError(
            "package.no_compatible_debian_worker",
            f"remote Debian worker must run Linux; observed {platform.system()}",
        )
    obj_root = obj_dir.resolve()
    obj_root.mkdir(parents=True, exist_ok=True)
    # Clean any stale staging directories left by an interrupted prior attempt.
    recovery_state = "clean"
    stale_marker = obj_root / ".deb-staging-in-progress"
    if stale_marker.exists():
        recovery_state = "cleaned_stale_staging"
        for child in obj_root.glob("deb-attempt-*"):
            if child.is_dir() and not child.is_symlink():
                shutil.rmtree(child, ignore_errors=True)
        stale_marker.unlink(missing_ok=True)

    archive_bytes = input_archive.read_bytes()
    if (
        len(archive_bytes) != request.input_archive_size
        or _sha256_uri(archive_bytes) != request.input_archive_sha256
    ):
        raise RemoteDebianPackagingError(
            "package.remote_transfer_corrupt",
            "received package input archive differs from request digest or size",
        )
    try:
        tool = DpkgDebToolBinding.discover(dpkg_command)
    except PackagingError as exc:
        raise RemoteDebianPackagingError(
            "package.no_compatible_debian_worker", str(exc)
        ) from exc
    if tool.identity.uri != request.expected_tool_identity:
        raise RemoteDebianPackagingError(
            "package.remote_tool_changed",
            "worker dpkg-deb tool identity changed between probe and package build",
        )
    projection = DebianPackageProjection.from_dict(
        request.debian_projection, path="remote_debian_request.debian_projection"
    )
    if projection.tool_identity != tool.identity:
        raise RemoteDebianPackagingError(
            "package.remote_tool_changed",
            "Debian projection binds a different dpkg-deb tool identity",
        )
    plan = PackagePlan.from_dict(request.package_plan)
    attempt_root = Path(tempfile.mkdtemp(prefix="deb-attempt-", dir=obj_root))
    stale_marker.write_text(attempt_root.name, encoding="utf-8")
    try:
        materialized = attempt_root / "inputs"
        _extract_input_archive_safely(input_archive, materialized)
        if cancel_event is not None and cancel_event.is_set():
            raise RemoteDebianPackagingError(
                "package.remote_cancelled",
                "remote Debian package construction was cancelled during staging",
            )
        try:
            tool.require_unchanged()
        except PackagingError as exc:
            raise RemoteDebianPackagingError(
                "package.remote_tool_changed", str(exc)
            ) from exc
        pre_build_tool_identity = tool.identity.uri

        adapter = DebianPackageAdapter(projection, tool)
        build_obj_root = attempt_root / "build-obj"
        build_obj_root.mkdir(parents=True, exist_ok=True)
        result = adapter.package(
            plan,
            materialized_root=materialized,
            object_root=build_obj_root,
        )
        try:
            tool.require_unchanged()
        except PackagingError as exc:
            raise RemoteDebianPackagingError(
                "package.remote_tool_changed", str(exc)
            ) from exc
        post_build_tool_identity = tool.identity.uri

        if cancel_event is not None and cancel_event.is_set():
            raise RemoteDebianPackagingError(
                "package.remote_cancelled",
                "remote Debian package construction was cancelled before inspection",
            )
        deb_blob = result.artifacts[0].blob
        deb_bytes = adapter.read_created_blob(deb_blob)
        staged_deb = attempt_root / result.artifacts[0].path
        staged_deb.write_bytes(deb_bytes)

        inspection = inspect_deb_with_bound_tool(
            staged_deb,
            tool,
            projection=projection,
            request_identity=request.identity.uri,
            worker_identity=request.worker_identity,
            obj_dir=obj_root,
        )
        response = RemoteDebianPackageResponse(
            request_id=request.request_id,
            request_identity=request.identity.uri,
            worker_identity=request.worker_identity,
            catalog_identity=request.catalog_identity,
            observation_identity=request.observation_identity,
            pre_build_tool_identity=pre_build_tool_identity,
            post_build_tool_identity=post_build_tool_identity,
            package_result=result.to_dict(),
            deb_blob_ref=deb_blob.to_dict(),
            inspection_evidence=inspection,
            recovery_state=recovery_state,
        )
        output_deb.parent.mkdir(parents=True, exist_ok=True)
        output_deb.write_bytes(deb_bytes)
        output_response.parent.mkdir(parents=True, exist_ok=True)
        output_response.write_bytes(canonical_json_bytes(response.to_dict()))
        if output_bundle is not None:
            _write_remote_bundle(
                deb_path=output_deb,
                response_path=output_response,
                bundle_path=output_bundle,
            )
        return response
    finally:
        shutil.rmtree(attempt_root, ignore_errors=True)
        stale_marker.unlink(missing_ok=True)


def verify_remote_debian_package_response(
    request: RemoteDebianPackageRequest,
    response: RemoteDebianPackageResponse,
    deb_bytes: bytes,
    *,
    expected_worker: ExecutionWorker,
    observed_tool: RemoteDebianToolObservation,
    catalog_identity: str,
    observation_identity: str,
    local_controller_identity: str | None = None,
    seen_request_ids: set[str] | None = None,
) -> PackageResult:
    """Verify custody, identity, transfer, and inspection invariants on controller."""
    # 1. Replay prevention
    if seen_request_ids is not None and request.request_id in seen_request_ids:
        raise RemoteDebianPackagingError(
            "package.remote_evidence_replayed",
            f"remote Debian request_id {request.request_id!r} was already consumed",
        )
    if (
        response.request_id != request.request_id
        or response.request_identity != request.identity.uri
        or response.inspection_evidence.request_identity != request.identity.uri
    ):
        raise RemoteDebianPackagingError(
            "package.remote_evidence_replayed",
            "remote Debian response does not match the current request identity",
        )

    # 2. Worker and route identity continuity
    expected_worker_id = expected_worker.identity.uri
    if (
        response.worker_identity != expected_worker_id
        or response.inspection_evidence.worker_identity != expected_worker_id
        or observed_tool.worker_identity != expected_worker_id
        or response.catalog_identity != catalog_identity
        or response.observation_identity != observation_identity
    ):
        raise RemoteDebianPackagingError(
            "package.remote_route_changed",
            "remote Debian worker identity or routing catalog/observation changed",
        )

    # 3. Refuse controller-constructed evidence
    inspection = response.inspection_evidence
    if (
        not inspection.constructed_under_obj_dir
        or not inspection.inspected_in_fresh_root
        or (
            local_controller_identity is not None
            and response.worker_identity == local_controller_identity
        )
    ):
        raise RemoteDebianPackagingError(
            "package.controller_evidence_refused",
            "Debian package evidence must be constructed and independently inspected "
            "beneath the remote worker OBJ_DIR, not synthesized by the controller",
        )

    # 4. Tool identity continuity across probe, build, and inspection
    expected_tool_id = observed_tool.tool_identity
    if (
        request.expected_tool_identity != expected_tool_id
        or response.pre_build_tool_identity != expected_tool_id
        or response.post_build_tool_identity != expected_tool_id
        or inspection.tool_identity != expected_tool_id
        or inspection.pre_tool_identity != expected_tool_id
        or inspection.post_tool_identity != expected_tool_id
    ):
        raise RemoteDebianPackagingError(
            "package.remote_tool_changed",
            "remote worker dpkg-deb tool identity drifted during package construction",
        )

    # 5. Transfer integrity check
    try:
        result = PackageResult.from_dict(response.package_result)
        deb_blob_ref = BlobRef.from_dict(response.deb_blob_ref)
        projection = DebianPackageProjection.from_dict(
            request.debian_projection, path="remote_debian_request.debian_projection"
        )
    except Exception as exc:
        raise RemoteDebianPackagingError(
            "package.remote_evidence_incomplete",
            f"remote Debian response contract is malformed: {exc}",
        ) from exc
    if len(result.artifacts) != 1 or result.artifacts[0].blob != deb_blob_ref:
        raise RemoteDebianPackagingError(
            "package.remote_transfer_corrupt",
            "remote Debian package result artifact blob differs from response blob_ref",
        )
    actual_sha256 = _sha256_uri(deb_bytes)
    if (
        len(deb_bytes) != deb_blob_ref.size
        or hashlib.sha256(deb_bytes).hexdigest() != deb_blob_ref.digest
        or len(deb_bytes) != inspection.deb_size
        or actual_sha256 != inspection.deb_sha256
    ):
        raise RemoteDebianPackagingError(
            "package.remote_transfer_corrupt",
            "downloaded .deb bytes differ from worker-declared digest or size",
        )

    # 6. Independent pure-Python .deb inspection vs worker inspection evidence
    try:
        controller_facts = verify_debian_package_bytes(projection, result, deb_bytes)
    except PackagingError as exc:
        raise RemoteDebianPackagingError(
            "package.remote_inspection_mismatch",
            f"controller verification rejected downloaded .deb bytes: {exc}",
        ) from exc

    if (
        inspection.package_name != controller_facts["package_name"]
        or inspection.package_version != controller_facts["package_version"]
        or inspection.architecture != controller_facts["architecture"]
        or list(inspection.depends) != controller_facts["depends"]
        or inspection.source_date_epoch != controller_facts["source_date_epoch"]
        or inspection.control_sha256 != controller_facts["control_sha256"]
        or list(inspection.control_members) != controller_facts["control_members"]
        or list(inspection.payload_members) != controller_facts["payload_members"]
    ):
        raise RemoteDebianPackagingError(
            "package.remote_inspection_mismatch",
            "remote worker inspection evidence disagrees with independent controller "
            "archive verification",
        )

    if seen_request_ids is not None:
        seen_request_ids.add(request.request_id)
    return result


def verify_remote_debian_custody_record(
    projection: DebianPackageProjection,
    result: PackageResult,
    deb_bytes: bytes,
    raw_custody: object,
) -> dict[str, object]:
    """Verify persisted ``remote_debian_custody`` evidence during ``package verify``."""
    controller_facts = verify_debian_package_bytes(projection, result, deb_bytes)
    if not isinstance(raw_custody, Mapping) or raw_custody.get("schema") != (
        REMOTE_DEBIAN_CUSTODY_RECORD_SCHEMA
    ):
        raise RemoteDebianPackagingError(
            "package.remote_evidence_incomplete",
            "persisted remote Debian custody record is missing or invalid",
        )
    request = RemoteDebianPackageRequest.from_dict(raw_custody.get("request"))
    response = RemoteDebianPackageResponse.from_dict(raw_custody.get("response"))
    observed_tool = RemoteDebianToolObservation.from_dict(
        raw_custody.get("observed_tool")
    )
    if (
        response.request_id != request.request_id
        or response.request_identity != request.identity.uri
        or response.inspection_evidence.request_identity != request.identity.uri
    ):
        raise RemoteDebianPackagingError(
            "package.remote_evidence_replayed",
            "persisted remote Debian custody request/response identities disagree",
        )
    if (
        response.worker_identity != observed_tool.worker_identity
        or response.inspection_evidence.worker_identity != observed_tool.worker_identity
        or response.pre_build_tool_identity != observed_tool.tool_identity
        or response.post_build_tool_identity != observed_tool.tool_identity
        or response.inspection_evidence.tool_identity != observed_tool.tool_identity
        or response.inspection_evidence.pre_tool_identity != observed_tool.tool_identity
        or (
            response.inspection_evidence.post_tool_identity
            != observed_tool.tool_identity
        )
        or projection.tool_identity.uri != observed_tool.tool_identity
    ):
        raise RemoteDebianPackagingError(
            "package.remote_tool_changed",
            "persisted remote Debian custody tool or worker identity is inconsistent",
        )
    inspection = response.inspection_evidence
    if (
        not inspection.constructed_under_obj_dir
        or not inspection.inspected_in_fresh_root
    ):
        raise RemoteDebianPackagingError(
            "package.controller_evidence_refused",
            "persisted Debian evidence was not constructed under worker OBJ_DIR",
        )
    if (
        inspection.deb_sha256 != _sha256_uri(deb_bytes)
        or inspection.deb_size != len(deb_bytes)
        or inspection.package_name != controller_facts["package_name"]
        or inspection.package_version != controller_facts["package_version"]
        or inspection.architecture != controller_facts["architecture"]
        or list(inspection.depends) != controller_facts["depends"]
        or inspection.source_date_epoch != controller_facts["source_date_epoch"]
        or inspection.control_sha256 != controller_facts["control_sha256"]
        or list(inspection.control_members) != controller_facts["control_members"]
        or list(inspection.payload_members) != controller_facts["payload_members"]
    ):
        raise RemoteDebianPackagingError(
            "package.remote_inspection_mismatch",
            "persisted remote inspection evidence disagrees with .deb bytes",
        )
    return controller_facts


def _extract_json_envelope(stdout: str) -> dict[str, Any]:
    text = stdout.strip()
    if not text:
        raise RemoteDebianPackagingError(
            "package.remote_evidence_incomplete",
            "remote Debian worker returned empty output",
        )
    for candidate in (text, text.splitlines()[-1]):
        try:
            parsed = json.loads(candidate)
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            continue
    raise RemoteDebianPackagingError(
        "package.remote_evidence_incomplete",
        "remote Debian worker output is not valid JSON",
    )


def _extract_error_details(
    completed: subprocess.CompletedProcess[str], default_code: str, default_message: str
) -> tuple[str, str]:
    for stream in (completed.stderr, completed.stdout):
        if not stream or not stream.strip():
            continue
        try:
            parsed = _extract_json_envelope(stream)
        except RemoteDebianPackagingError:
            continue
        err = parsed.get("error")
        if isinstance(err, Mapping):
            return (
                str(err.get("code") or default_code),
                str(err.get("message") or default_message),
            )
        if "code" in parsed:
            return (
                str(parsed.get("code") or default_code),
                str(parsed.get("message") or default_message),
            )
    return default_code, completed.stderr.strip() or default_message


def _command_worker_prefix(worker: ExecutionWorker) -> tuple[str, ...]:
    if worker.lifecycle_executable is not None:
        return (worker.lifecycle_executable,)
    if worker.command:
        return tuple(worker.command)
    raise RemoteDebianPackagingError(
        "package.no_compatible_debian_worker",
        "command worker does not declare an executable command",
    )


def _run_cancellable_process(
    argv: tuple[str, ...],
    *,
    cwd: Path,
    timeout_seconds: float,
    cancel_event: threading.Event | None = None,
    environment: Mapping[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    if cancel_event is not None and cancel_event.is_set():
        raise RemoteDebianPackagingError(
            "package.remote_cancelled",
            "remote Debian operation was cancelled",
        )
    env = dict(os.environ)
    if environment:
        env.update(environment)
    if cancel_event is None:
        try:
            return run_with_tree_kill(
                list(argv),
                cwd=cwd,
                env=env,
                timeout=timeout_seconds,
                text=True,
            )
        except subprocess.TimeoutExpired as exc:
            raise RemoteDebianPackagingError(
                "package.remote_timeout",
                f"remote Debian worker operation timed out after {timeout_seconds}s",
            ) from exc

    process = subprocess.Popen(
        list(argv),
        cwd=cwd,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        start_new_session=True,
    )
    deadline = time.monotonic() + timeout_seconds
    try:
        while True:
            if cancel_event.is_set():
                try:
                    os.killpg(process.pid, 9)
                except ProcessLookupError:
                    pass
                process.wait(timeout=5)
                raise RemoteDebianPackagingError(
                    "package.remote_cancelled",
                    "remote Debian worker operation was cancelled",
                )
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                try:
                    os.killpg(process.pid, 9)
                except ProcessLookupError:
                    pass
                process.wait(timeout=5)
                raise RemoteDebianPackagingError(
                    "package.remote_timeout",
                    f"remote Debian operation timed out after {timeout_seconds}s",
                )
            try:
                stdout, stderr = process.communicate(timeout=min(0.1, remaining))
                return subprocess.CompletedProcess(
                    args=list(argv),
                    returncode=process.returncode,
                    stdout=stdout,
                    stderr=stderr,
                )
            except subprocess.TimeoutExpired:
                continue
    finally:
        if process.poll() is None:
            try:
                os.killpg(process.pid, 9)
            except ProcessLookupError:
                pass
            process.wait(timeout=5)


def _check_worker_linux_compatible(worker: ExecutionWorker) -> None:
    os_family = worker.requirements.os_family
    if os_family is not None and os_family.casefold() != "linux":
        raise RemoteDebianPackagingError(
            "package.no_compatible_debian_worker",
            f"worker {worker.worker_id!r} targets {os_family!r}, not Linux",
        )


def _remote_worker_base_dir(worker: ExecutionWorker) -> str:
    if worker.workspace:
        return worker.workspace.rstrip("/") + "/deb-pkg"
    return "~/.cache/literate-ai/deb-pkg"


def probe_remote_debian_tool(
    worker: ExecutionWorker,
    *,
    cwd: Path,
    timeout_seconds: float = 30.0,
    cancel_event: threading.Event | None = None,
    environment: Mapping[str, str] | None = None,
) -> RemoteDebianToolObservation:
    """Probe a remote worker's Linux platform and exact ``dpkg-deb`` tool identity."""
    _check_worker_linux_compatible(worker)
    if worker.kind is ExecutionWorkerKind.LOCAL:
        raise RemoteDebianPackagingError(
            "package.no_compatible_debian_worker",
            "probe_remote_debian_tool requires a non-local worker",
        )
    if worker.kind is ExecutionWorkerKind.COMMAND:
        prefix = _command_worker_prefix(worker)
        argv = (
            *prefix,
            "worker",
            "probe-debian-tool",
            "--worker-identity",
            worker.identity.uri,
        )
        completed = _run_cancellable_process(
            argv,
            cwd=cwd,
            timeout_seconds=timeout_seconds,
            cancel_event=cancel_event,
            environment=environment,
        )
    else:
        try:
            transport = RemoteWorkerTransport(worker)
            launcher = _posix_launcher_selection(worker)
            path_setup = f'PATH="{POSIX_REMOTE_TOOL_PATH_PREFIX}:$PATH"; export PATH'
            remote_cmd = "; ".join(
                (
                    path_setup,
                    launcher,
                    '"$litai_command" worker probe-debian-tool '
                    f"--worker-identity {shlex.quote(worker.identity.uri)}",
                )
            )
            argv = transport.execute_arguments(remote_cmd, timeout_seconds)
        except SshTransportError as exc:
            raise RemoteDebianPackagingError(
                "package.no_compatible_debian_worker", exc.message
            ) from exc
        completed = _run_cancellable_process(
            argv,
            cwd=cwd,
            timeout_seconds=timeout_seconds,
            cancel_event=cancel_event,
            environment=environment,
        )

    if completed.returncode != 0:
        err_code, err_msg = _extract_error_details(
            completed,
            "package.no_compatible_debian_worker",
            f"remote Debian tool probe exited with status {completed.returncode}",
        )
        raise RemoteDebianPackagingError(err_code, err_msg)
    envelope = _extract_json_envelope(completed.stdout)
    inner = envelope.get("result", envelope)
    payload = inner.get("observation", inner) if isinstance(inner, Mapping) else inner
    observation = RemoteDebianToolObservation.from_dict(payload)
    if observation.platform_system.casefold() != "linux":
        raise RemoteDebianPackagingError(
            "package.no_compatible_debian_worker",
            f"remote worker reported non-Linux OS {observation.platform_system!r}",
        )
    if observation.worker_identity != worker.identity.uri:
        raise RemoteDebianPackagingError(
            "package.remote_route_changed",
            "remote worker tool probe reported a different worker identity",
        )
    return observation


@dataclass(frozen=True, slots=True)
class RemoteDebianDispatchResult:
    """Verified controller-side result from one remote Debian package dispatch."""

    projection: DebianPackageProjection
    plan: PackagePlan
    result: PackageResult
    deb_bytes: bytes
    observed_tool: RemoteDebianToolObservation
    request: RemoteDebianPackageRequest
    response: RemoteDebianPackageResponse

    def custody_record(self) -> dict[str, object]:
        return {
            "schema": REMOTE_DEBIAN_CUSTODY_RECORD_SCHEMA,
            "observed_tool": self.observed_tool.to_dict(),
            "request": self.request.to_dict(),
            "response": self.response.to_dict(),
        }


def dispatch_remote_debian_package(
    worker: ExecutionWorker,
    *,
    catalog_identity: str,
    observation_identity: str,
    source_plan: PackagePlan,
    materialized_root: Path,
    package: str,
    version: str,
    resolved_sbom: bytes,
    target_architecture: str | None,
    cwd: Path,
    obj_dir: Path,
    timeout_seconds: float = 180.0,
    cancel_event: threading.Event | None = None,
    local_controller_identity: str | None = None,
    seen_request_ids: set[str] | None = None,
    route_validator: Callable[[], None] | None = None,
    observed_tool: RemoteDebianToolObservation | None = None,
    request_id: str | None = None,
    environment: Mapping[str, str] | None = None,
) -> RemoteDebianDispatchResult:
    """Dispatch Debian package build and inspection to a compatible remote worker."""
    _check_worker_linux_compatible(worker)
    if cancel_event is not None and cancel_event.is_set():
        raise RemoteDebianPackagingError(
            "package.remote_cancelled",
            "remote Debian package dispatch was cancelled",
        )
    if route_validator is not None:
        route_validator()

    tool_obs = observed_tool or probe_remote_debian_tool(
        worker,
        cwd=cwd,
        timeout_seconds=min(30.0, timeout_seconds),
        cancel_event=cancel_event,
        environment=environment,
    )
    resolved_arch = target_architecture or tool_obs.worker_architecture
    projection = project_debian_package(
        source_plan,
        package=package,
        version=version,
        target_architecture=resolved_arch,
        worker_architecture=tool_obs.worker_architecture,
        resolved_sbom=resolved_sbom,
        tool_identity=ContentIdentity.parse_uri(tool_obs.tool_identity),
    )
    plan = replace(source_plan, packager_identity=debian_packager_identity(projection))

    controller_obj = obj_dir.resolve()
    controller_obj.mkdir(parents=True, exist_ok=True)
    local_stage = Path(tempfile.mkdtemp(prefix="remote-deb-ctrl-", dir=controller_obj))
    try:
        input_archive = local_stage / "inputs.tar.gz"
        archive_sha256, archive_size = _write_deterministic_input_archive(
            materialized_root, input_archive
        )
        req_id = request_id or f"deb-{uuid.uuid4().hex}"
        request = RemoteDebianPackageRequest(
            request_id=req_id,
            worker_identity=worker.identity.uri,
            catalog_identity=catalog_identity,
            observation_identity=observation_identity,
            expected_tool_identity=tool_obs.tool_identity,
            package_plan=plan.to_dict(),
            debian_projection=projection.to_dict(),
            input_archive_sha256=archive_sha256,
            input_archive_size=archive_size,
            target_architecture=projection.architecture,
        )
        request_file = local_stage / "request.json"
        request_file.write_bytes(canonical_json_bytes(request.to_dict()))

        if worker.kind is ExecutionWorkerKind.COMMAND:
            worker_obj = local_stage / "worker-obj"
            worker_obj.mkdir(parents=True, exist_ok=True)
            out_deb = local_stage / "out.deb"
            out_response = local_stage / "response.json"
            prefix = _command_worker_prefix(worker)
            argv = (
                *prefix,
                "worker",
                "package-debian",
                "--request",
                str(request_file),
                "--input-archive",
                str(input_archive),
                "--obj-dir",
                str(worker_obj),
                "--output-deb",
                str(out_deb),
                "--output-response",
                str(out_response),
            )
            completed = _run_cancellable_process(
                argv,
                cwd=cwd,
                timeout_seconds=timeout_seconds,
                cancel_event=cancel_event,
                environment=environment,
            )
            if completed.returncode != 0:
                err_code, err_msg = _extract_error_details(
                    completed,
                    "package.remote_execution_failed",
                    f"remote Debian package command exited with {completed.returncode}",
                )
                raise RemoteDebianPackagingError(err_code, err_msg)
            if not out_deb.is_file() or not out_response.is_file():
                raise RemoteDebianPackagingError(
                    "package.remote_evidence_incomplete",
                    "command worker did not produce .deb artifact and response JSON",
                )
            deb_bytes = out_deb.read_bytes()
            response = RemoteDebianPackageResponse.from_dict(
                json.loads(out_response.read_text(encoding="utf-8"))
            )
        else:
            transport = RemoteWorkerTransport(worker)
            runner = BoundedRemoteProcessRunner()
            base = _remote_worker_base_dir(worker)
            attempt_name = f"attempt-{req_id}"
            remote_attempt = f"{base}/{attempt_name}"
            remote_request = f"{remote_attempt}/request.json"
            remote_inputs = f"{remote_attempt}/inputs.tar.gz"
            remote_obj = f"{remote_attempt}/obj"
            remote_deb = f"{remote_attempt}/package.deb"
            remote_response = f"{remote_attempt}/response.json"
            remote_bundle = f"{remote_attempt}/remote-evidence.tar.gz"
            try:
                mkdir_cmd = (
                    f"mkdir -p {_posix_path(remote_attempt)} {_posix_path(remote_obj)}"
                )
                mk_res = _run_cancellable_process(
                    transport.execute_arguments(mkdir_cmd, min(30.0, timeout_seconds)),
                    cwd=cwd,
                    timeout_seconds=min(30.0, timeout_seconds),
                    cancel_event=cancel_event,
                    environment=environment,
                )
                if mk_res.returncode != 0:
                    raise RemoteDebianPackagingError(
                        "package.remote_execution_failed",
                        mk_res.stderr.strip() or "unable to create remote attempt dir",
                    )
                for local_src, remote_dst in (
                    (request_file, remote_request),
                    (input_archive, remote_inputs),
                ):
                    if cancel_event is not None and cancel_event.is_set():
                        raise RemoteDebianPackagingError(
                            "package.remote_cancelled",
                            "remote Debian package upload was cancelled",
                        )
                    up_res = transport.upload(
                        local_src,
                        remote_dst,
                        cwd=cwd,
                        timeout_seconds=timeout_seconds,
                        runner=runner,
                    )
                    if up_res.returncode != 0:
                        raise RemoteDebianPackagingError(
                            "package.remote_transfer_corrupt",
                            up_res.stderr.strip() or f"upload failed: {local_src.name}",
                        )
                launcher = _posix_launcher_selection(worker)
                path_setup = (
                    f'PATH="{POSIX_REMOTE_TOOL_PATH_PREFIX}:$PATH"; export PATH'
                )
                exec_cmd = "; ".join(
                    (
                        path_setup,
                        launcher,
                        '"$litai_command" worker package-debian '
                        f"--request {_posix_path(remote_request)} "
                        f"--input-archive {_posix_path(remote_inputs)} "
                        f"--obj-dir {_posix_path(remote_obj)} "
                        f"--output-deb {_posix_path(remote_deb)} "
                        f"--output-response {_posix_path(remote_response)} "
                        f"--output-bundle {_posix_path(remote_bundle)}",
                    )
                )
                run_res = _run_cancellable_process(
                    transport.execute_arguments(exec_cmd, timeout_seconds),
                    cwd=cwd,
                    timeout_seconds=timeout_seconds,
                    cancel_event=cancel_event,
                    environment=environment,
                )
                if run_res.returncode != 0:
                    err_code, err_msg = _extract_error_details(
                        run_res,
                        "package.remote_execution_failed",
                        f"remote Debian worker exited with {run_res.returncode}",
                    )
                    raise RemoteDebianPackagingError(err_code, err_msg)
                if cancel_event is not None and cancel_event.is_set():
                    raise RemoteDebianPackagingError(
                        "package.remote_cancelled",
                        "remote Debian package download was cancelled",
                    )
                downloaded_bundle = local_stage / "remote-evidence.tar.gz"
                dl_res = transport.download(
                    remote_bundle,
                    downloaded_bundle,
                    cwd=cwd,
                    timeout_seconds=timeout_seconds,
                    runner=runner,
                )
                if dl_res.returncode != 0:
                    raise RemoteDebianPackagingError(
                        "package.remote_transfer_corrupt",
                        dl_res.stderr.strip()
                        or "unable to download remote Debian bundle",
                    )
                deb_bytes, response = _extract_remote_bundle(downloaded_bundle)
            except SshTransportError as exc:
                code = (
                    "package.remote_timeout"
                    if "timed_out" in exc.code
                    else "package.remote_transfer_corrupt"
                )
                raise RemoteDebianPackagingError(code, exc.message) from exc
            finally:
                # Best-effort cleanup of remote attempt root beneath worker workspace.
                try:
                    cleanup_cmd = f"rm -rf {_posix_path(remote_attempt)}"
                    run_with_tree_kill(
                        list(transport.execute_arguments(cleanup_cmd, 15.0)),
                        cwd=cwd,
                        timeout=15.0,
                        text=True,
                    )
                except Exception:
                    pass

        if route_validator is not None:
            route_validator()
        verified_result = verify_remote_debian_package_response(
            request,
            response,
            deb_bytes,
            expected_worker=worker,
            observed_tool=tool_obs,
            catalog_identity=catalog_identity,
            observation_identity=observation_identity,
            local_controller_identity=local_controller_identity,
            seen_request_ids=seen_request_ids,
        )
        return RemoteDebianDispatchResult(
            projection=projection,
            plan=plan,
            result=verified_result,
            deb_bytes=deb_bytes,
            observed_tool=tool_obs,
            request=request,
            response=response,
        )
    finally:
        shutil.rmtree(local_stage, ignore_errors=True)


class RemoteDebianPackageAdapter:
    """Adapter compatible with ``package.py`` building ``.deb`` on a remote worker."""

    def __init__(
        self,
        *,
        worker: ExecutionWorker,
        catalog_identity: str,
        observation_identity: str,
        source_plan: PackagePlan,
        package: str,
        version: str,
        resolved_sbom: bytes,
        target_architecture: str | None,
        cwd: Path,
        timeout_seconds: float = 180.0,
        observed_tool: RemoteDebianToolObservation | None = None,
        local_controller_identity: str | None = None,
        seen_request_ids: set[str] | None = None,
        route_validator: Callable[[], None] | None = None,
    ) -> None:
        self.worker = worker
        self.catalog_identity = catalog_identity
        self.observation_identity = observation_identity
        self.source_plan = source_plan
        self.package_name = package
        self.version = version
        self.resolved_sbom = resolved_sbom
        self.target_architecture = target_architecture
        self.cwd = cwd
        self.timeout_seconds = timeout_seconds
        self.local_controller_identity = local_controller_identity
        self.seen_request_ids = seen_request_ids
        self.route_validator = route_validator
        self.observed_tool = observed_tool or probe_remote_debian_tool(
            worker, cwd=cwd, timeout_seconds=min(30.0, timeout_seconds)
        )
        resolved_arch = target_architecture or self.observed_tool.worker_architecture
        self.projection = project_debian_package(
            source_plan,
            package=package,
            version=version,
            target_architecture=resolved_arch,
            worker_architecture=self.observed_tool.worker_architecture,
            resolved_sbom=resolved_sbom,
            tool_identity=ContentIdentity.parse_uri(self.observed_tool.tool_identity),
        )
        self._created: dict[str, bytes] = {}
        self.last_dispatch: RemoteDebianDispatchResult | None = None

    @property
    def packager_identity(self) -> ContentIdentity:
        return debian_packager_identity(self.projection)

    def package(
        self,
        plan: PackagePlan,
        *,
        materialized_root: Path,
        object_root: Path,
    ) -> PackageResult:
        if plan.packager_identity != self.packager_identity:
            raise RemoteDebianPackagingError(
                "package.remote_evidence_incomplete",
                "remote Debian package plan differs from projected packager identity",
            )
        dispatched = dispatch_remote_debian_package(
            self.worker,
            catalog_identity=self.catalog_identity,
            observation_identity=self.observation_identity,
            source_plan=self.source_plan,
            materialized_root=materialized_root,
            package=self.package_name,
            version=self.version,
            resolved_sbom=self.resolved_sbom,
            target_architecture=self.target_architecture,
            cwd=self.cwd,
            obj_dir=object_root,
            timeout_seconds=self.timeout_seconds,
            observed_tool=self.observed_tool,
            local_controller_identity=self.local_controller_identity,
            seen_request_ids=self.seen_request_ids,
            route_validator=self.route_validator,
        )
        self.last_dispatch = dispatched
        self._created[dispatched.result.artifacts[0].blob.identity] = (
            dispatched.deb_bytes
        )
        return dispatched.result

    def read_created_blob(self, reference: BlobRef) -> bytes:
        try:
            return self._created[reference.identity]
        except KeyError as exc:
            raise RemoteDebianPackagingError(
                "package.remote_evidence_incomplete",
                "Debian blob was not produced by this remote adapter",
            ) from exc


__all__ = [
    "REMOTE_DEBIAN_CUSTODY_RECORD_SCHEMA",
    "REMOTE_DEBIAN_INSPECTION_EVIDENCE_SCHEMA",
    "REMOTE_DEBIAN_PACKAGE_REQUEST_SCHEMA",
    "REMOTE_DEBIAN_PACKAGE_RESPONSE_SCHEMA",
    "REMOTE_DEBIAN_TOOL_OBSERVATION_SCHEMA",
    "RemoteDebianDispatchResult",
    "RemoteDebianInspectionEvidence",
    "RemoteDebianPackageAdapter",
    "RemoteDebianPackageRequest",
    "RemoteDebianPackageResponse",
    "RemoteDebianPackagingError",
    "RemoteDebianToolObservation",
    "dispatch_remote_debian_package",
    "execute_worker_debian_package",
    "inspect_deb_with_bound_tool",
    "observe_worker_debian_tool",
    "probe_remote_debian_tool",
    "verify_remote_debian_custody_record",
    "verify_remote_debian_package_response",
]
