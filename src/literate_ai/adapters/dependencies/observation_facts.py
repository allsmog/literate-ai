"""Process-wide and persistent native inspector fact memoization."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

# Process-wide memo of native inspector facts. A fact is reused only for identical
# inspector bytes, arguments and image identity. A macOS on-disk image is bound by
# its materialized binding (content digest and symlink chain), and a
# shared-cache-only image by the boot session, because the dyld shared cache cannot
# change without a reboot. ELF and PE images are inspected at their resolved path
# and bound by that path and their content digest.
_INSPECTION_FACTS: dict[tuple[object, ...], object] = {}
_INSPECTION_FACTS_LIMIT = 65536
# Legacy PE captures could persist facts after a failed mutable-inspector capture.
_PE_IMPORT_FACT_KIND = "pe-imports-v2"
# These validated FreeBSD loader tags are intentionally process-local. The
# operator-private persisted fact protocol remains unchanged.
_FREEBSD_LOADER_FACT_KIND = "freebsd-loader-tags-v1"
# Concurrent independent native inspections within one closure frontier.
_INSPECTION_WORKERS = min(8, os.cpu_count() or 1)
_BOOT_SESSION: list[str | None] = []

_BOOT_SESSION_UUID = re.compile(r"^[0-9A-F]{8}(?:-[0-9A-F]{4}){3}-[0-9A-F]{12}$")

# Optional operator-private file that carries the memo across worker processes.
# Each receiver action or observation is a new process, so without it every
# dependency observation re-inspects the whole closure. The file is trusted like
# the worker's own configuration: it must live outside anything an action can
# write. A missing, unreadable or malformed file is ignored and rewritten.
DEPENDENCY_FACTS_SCHEMA = "literate-ai/dependency-facts@1"
_MAX_DEPENDENCY_FACTS_BYTES = 64 * 1024 * 1024
_PERSISTED: dict[str, object] = {}


@dataclass(frozen=True, slots=True)
class _MachOMaterializedFile:
    resolved_path: str
    content_identity: str
    symlink_chain: tuple[tuple[str, str, tuple[int, int, int, int, int]], ...] = ()


def _remember_inspection_fact(key: tuple[object, ...], fact: object) -> None:
    if len(_INSPECTION_FACTS) >= _INSPECTION_FACTS_LIMIT:
        _INSPECTION_FACTS.clear()
    _INSPECTION_FACTS[key] = fact


def _forget_inspection_facts(inspector_digest: str) -> None:
    """Drop facts recorded for an inspector that changed during observation."""

    for key in [key for key in _INSPECTION_FACTS if key[1] == inspector_digest]:
        _INSPECTION_FACTS.pop(key, None)


def _content_fact_key(
    kind: str, inspector_digest: str | None, path: Path, content_digest: str
) -> tuple[object, ...] | None:
    """Key one ELF or PE fact for an exact resolved image, when the tool is pinned."""

    if not isinstance(inspector_digest, str):
        return None
    return (kind, inspector_digest, str(path), ("content", content_digest))


def use_persistent_dependency_facts(path: Path) -> None:
    """Load and later save this process's inspector facts at one private path."""

    path = Path(path)
    if not path.is_absolute():
        raise ValueError("dependency fact cache path must be absolute")
    _PERSISTED.clear()
    _PERSISTED["path"] = path
    try:
        if path.stat().st_size > _MAX_DEPENDENCY_FACTS_BYTES:
            raise ValueError("dependency fact cache is oversized")
        document = json.loads(path.read_bytes())
        if (
            not isinstance(document, dict)
            or set(document) != {"schema", "platform", "entries"}
            or document["schema"] != DEPENDENCY_FACTS_SCHEMA
            or document["platform"] != sys.platform
            or not isinstance(document["entries"], list)
            or len(document["entries"]) > _INSPECTION_FACTS_LIMIT
        ):
            raise ValueError("dependency fact cache is malformed")
        loaded = {}
        for entry in document["entries"]:
            key, fact = _decoded_inspection_entry(entry)
            if key[3][0] == "shared-cache" and (
                sys.platform != "darwin" or key[3][1] != _macos_boot_session()
            ):
                continue
            loaded[key] = fact
    except (OSError, ValueError, TypeError, KeyError, IndexError, RecursionError):
        return
    _INSPECTION_FACTS.update(loaded)
    _PERSISTED["saved"] = len(_INSPECTION_FACTS)


def _strings(value) -> tuple[str, ...]:
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise ValueError("invalid string list")
    return tuple(value)


def _decoded_inspection_entry(entry):
    kind, digest, path, identity = entry["key"]
    fact = entry["fact"]
    if not isinstance(digest, str) or not isinstance(path, str):
        raise ValueError("invalid dependency fact key")
    if kind in {"elf-image", "elf-header", _PE_IMPORT_FACT_KIND}:
        if identity[0] != "content" or len(identity) != 2:
            raise ValueError("invalid image identity")
        if not isinstance(identity[1], str):
            raise ValueError("invalid image digest")
        bound = ("content", identity[1])
        if kind == "elf-header":
            fact = None if fact is None else _strings(fact)
            if fact is not None and len(fact) != 2:
                raise ValueError("invalid ELF architecture")
        elif kind == "elf-image":
            build_id, architecture, needed, search_paths, runpath, interpreter = fact
            if (
                not isinstance(build_id, str | None)
                or not isinstance(runpath, bool)
                or not isinstance(interpreter, str | None)
                or len(_strings(architecture)) != 2
            ):
                raise ValueError("invalid ELF fact")
            fact = (
                build_id,
                _strings(architecture),
                _strings(needed),
                _strings(search_paths),
                runpath,
                interpreter,
            )
        else:
            if not isinstance(fact, list):
                raise ValueError("invalid PE fact")
            fact = tuple((str(name), bool(delayed)) for name, delayed in fact)
        return (kind, digest, path, bound), fact
    if kind not in {"inspect", "validate"}:
        raise ValueError("invalid dependency fact kind")
    if identity[0] == "shared-cache" and len(identity) == 2:
        if not isinstance(identity[1], str):
            raise ValueError("invalid boot session")
        bound = ("shared-cache", identity[1])
    elif identity[0] == "file" and len(identity) == 2:
        resolved, content, chain = identity[1]
        if not isinstance(resolved, str) or not isinstance(content, str):
            raise ValueError("invalid image binding")
        bound = (
            "file",
            _MachOMaterializedFile(
                resolved,
                content,
                tuple(
                    (str(link), str(target), tuple(int(item) for item in status))
                    for link, target, status in chain
                ),
            ),
        )
    else:
        raise ValueError("invalid image identity")
    if kind == "validate":
        if not isinstance(fact, bool):
            raise ValueError("invalid validation fact")
    else:
        uuids, linked, rpaths = fact
        fact = (
            tuple((str(arch), str(uuid)) for arch, uuid in uuids),
            tuple((str(load), bool(weak)) for load, weak in linked),
            tuple(str(item) for item in rpaths),
        )
    return (kind, digest, path, bound), fact


def _save_persistent_dependency_facts() -> None:
    path = _PERSISTED.get("path")
    if not isinstance(path, Path) or _PERSISTED.get("saved") == len(_INSPECTION_FACTS):
        return
    entries = []
    for (kind, digest, image, identity), fact in list(_INSPECTION_FACTS.items()):
        if kind == _FREEBSD_LOADER_FACT_KIND:
            continue
        if identity[0] == "file":
            binding = identity[1]
            identity = (
                "file",
                (
                    binding.resolved_path,
                    binding.content_identity,
                    binding.symlink_chain,
                ),
            )
        entries.append({"key": [kind, digest, image, identity], "fact": fact})
    document = {
        "schema": DEPENDENCY_FACTS_SCHEMA,
        "platform": sys.platform,
        "entries": entries,
    }
    try:
        descriptor, temporary = tempfile.mkstemp(
            prefix=".dependency-facts-", dir=path.parent
        )
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
                json.dump(document, stream, separators=(",", ":"))
            os.replace(temporary, path)
        except BaseException:
            Path(temporary).unlink(missing_ok=True)
            raise
    except OSError:
        # The cache only saves work; failing to write it never fails observation.
        return
    _PERSISTED["saved"] = len(_INSPECTION_FACTS)


def _macos_boot_session() -> str | None:
    """Return this boot's session UUID, or ``None`` when it cannot be proven."""

    if not _BOOT_SESSION:
        try:
            completed = subprocess.run(
                ("/usr/sbin/sysctl", "-n", "kern.bootsessionuuid"),
                stdin=subprocess.DEVNULL,
                capture_output=True,
                timeout=10,
                check=False,
            )
            value = completed.stdout.decode("ascii").strip().upper()
        except (OSError, subprocess.TimeoutExpired, UnicodeError):
            value = ""
        _BOOT_SESSION.append(value if _BOOT_SESSION_UUID.fullmatch(value) else None)
    return _BOOT_SESSION[0]
