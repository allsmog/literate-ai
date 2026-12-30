"""Bounded private directory groups for initial metadata publication.

These helpers neither acquire write authority nor admit a completed layout.
The live action owns acknowledgement, source custody, publication and recovery.
"""

from __future__ import annotations

import hashlib
import os
from pathlib import Path

from literate_ai._filesystem import decode_stat_stamp, encode_stat_stamp

from .exclusive_directory import directory_node
from .retained_layout_recovery import _file_stamp, _names, _open_directory, _read_file
from .retained_project_inputs import _directory_access, _root


def prepare_group_directories(root, files_path, directories, metadata):
    """Create only private stages; their project destinations remain absent."""
    planned = {item["path"]: item["mode"] for item in directories}
    roots = sorted(name for name in planned if name.rpartition("/")[0] not in planned)
    groups = []
    with _directory_access(files_path) as access:
        descriptor = access.directory(())[0]
        for index, name in enumerate(roots):
            payload = f"d{index:06d}"
            parent = _root((root / name).parent)
            group = {
                "path": name,
                "payload": payload,
                "parent_node": encode_stat_stamp(directory_node(parent)),
                "directories": [],
            }
            os.mkdir(payload, mode=0o700, dir_fd=descriptor)
            group_descriptor = _open_directory(descriptor, payload)
            try:
                os.fchmod(group_descriptor, planned[name])
            finally:
                os.close(group_descriptor)
            with _directory_access(files_path / payload) as staging:
                descendants = sorted(
                    (path for path in planned if path.startswith(name + "/")),
                    key=lambda path: (path.count("/"), path),
                )
                group["directories"].append({"path": ".", "mode": planned[name]})
                for path in descendants:
                    relative = path[len(name) + 1 :]
                    parts = relative.split("/")
                    parent_descriptor = staging.directory(tuple(parts[:-1]))[0]
                    os.mkdir(parts[-1], mode=0o700, dir_fd=parent_descriptor)
                    child = _open_directory(parent_descriptor, parts[-1])
                    try:
                        os.fchmod(child, planned[path])
                    finally:
                        os.close(child)
                    group["directories"].append(
                        {"path": relative, "mode": planned[path]}
                    )
            groups.append(group)
    for entry in metadata:
        group = next(
            (item for item in groups if entry["path"].startswith(item["path"] + "/")),
            None,
        )
        entry["group"] = None if group is None else group["payload"]
        entry["relative"] = (
            entry["payload"]
            if group is None
            else entry["path"][len(group["path"]) + 1 :]
        )
    return groups


def seal_group_directories(files_path, groups):
    """Synchronize children before recording final pre-effect directory stamps."""
    for group in groups:
        with _directory_access(files_path / group["payload"]) as access:
            for row in reversed(group["directories"]):
                parts = () if row["path"] == "." else tuple(row["path"].split("/"))
                descriptor = access.directory(parts)[0]
                os.fsync(descriptor)
                row["physical"] = encode_stat_stamp(_file_stamp(os.fstat(descriptor)))
            access.directory(())


def observe_directory_group(path, group, metadata, *, moved=False):
    """Verify every bounded member, byte and node, including closing observations."""
    entries = [entry for entry in metadata if entry["group"] == group["payload"]]
    directories = {row["path"]: row for row in group["directories"]}
    children = {name: set() for name in directories}
    for name in directories:
        if name != ".":
            parent, _, leaf = name.rpartition("/")
            children[parent or "."].add(leaf)
    for entry in entries:
        parent, _, leaf = entry["relative"].rpartition("/")
        children[parent or "."].add(leaf)
    files, observed_directories = {}, {}
    with _directory_access(Path(path)) as access:

        def current_directories():
            result = {}
            for name, row in directories.items():
                parts = () if name == "." else tuple(name.split("/"))
                descriptor = access.directory(parts)[0]
                actual = _file_stamp(os.fstat(descriptor))
                expected = decode_stat_stamp(row["physical"])
                if actual != expected:
                    raise ValueError("Metadata directory group custody changed")
                if _names(descriptor, len(children[name])) != children[name]:
                    raise ValueError("Metadata directory group membership changed")
                result[name] = actual
            return result

        observed_directories = current_directories()
        for entry in entries:
            parts = entry["relative"].split("/")
            descriptor = access.directory(tuple(parts[:-1]))[0]
            raw, physical = _read_file(descriptor, parts[-1], entry["size"])
            if (
                physical != decode_stat_stamp(entry["physical"])
                or hashlib.sha256(raw).hexdigest() != entry["sha256"]
            ):
                raise ValueError("Metadata directory group file changed")
            files[entry["path"]] = physical
        if current_directories() != observed_directories:
            raise ValueError("Metadata directory group changed during observation")
        for entry in entries:
            parts = entry["relative"].split("/")
            descriptor = access.directory(tuple(parts[:-1]))[0]
            raw, physical = _read_file(descriptor, parts[-1], entry["size"])
            if (
                physical != files[entry["path"]]
                or hashlib.sha256(raw).hexdigest() != entry["sha256"]
            ):
                raise ValueError("Metadata group file changed during observation")
        access.directory(())
    return files, {
        group["path"] if name == "." else group["path"] + "/" + name: physical
        for name, physical in observed_directories.items()
    }
