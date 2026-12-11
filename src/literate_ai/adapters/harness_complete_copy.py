"""Exclusive disposable copies of current complete harness input trees."""

from __future__ import annotations

import os
from pathlib import Path

from .harness_complete_tree import (
    CompleteHarnessTree,
    observe_complete_namespace,
    tree_from_scope,
)
from .retained_project_inputs import _directory_access, _root, _stream


def copy_complete_harness_tree(
    source_root, destination_root, scope, *, source_context=None
):
    """Copy exact modes and native link groups without linking runnable source.

    The destination is a fresh tree outside the project. Failures preserve the
    partial tree and never overwrite foreign nodes or clean up source. A saved
    scope supplies expected bytes only; actual source is reobserved at both ends.
    """
    source = _root(Path(source_root))
    tree = tree_from_scope(scope)
    if source_context is not None:
        from .selected_harness_source import SelectedHarnessSource

        if type(source_context) is not SelectedHarnessSource:
            raise TypeError("Typed current selected harness source required")
        if source_context.implementation_root != source or source_context.tree != tree:
            raise ValueError(
                "Selected source context differs from complete harness scope"
            )
        project_root = source_context.project_root
        source_context.require_current()
        require_source_current = source_context.require_current
    else:
        project_root = source
        opening = observe_complete_namespace(source, tree.limits)
        if CompleteHarnessTree.from_namespace(opening) != tree:
            raise ValueError("Complete harness source differs from recorded scope")

        def require_source_current():
            current = observe_complete_namespace(source, tree.limits)
            if current.identity != opening.identity:
                raise ValueError("Complete harness source changed during copying")

    destination = Path(destination_root).absolute()
    if destination == project_root or project_root in destination.parents:
        raise ValueError("Complete harness copy must be outside the project source")
    parent = _root(destination.parent)
    if os.path.lexists(destination):
        raise FileExistsError("Complete harness destination already exists")
    modes = dict(tree.modes)
    with _directory_access(parent) as parent_access:
        if parent_access is None:
            raise ValueError("Complete harness copy requires native descriptor access")
        parent_fd = parent_access.directory(())[0]
        os.mkdir(destination.name, mode=0o700, dir_fd=parent_fd)
        created = os.stat(destination.name, dir_fd=parent_fd, follow_symlinks=False)
        with (
            _directory_access(source) as source_access,
            _directory_access(destination) as output,
        ):
            if source_access is None or output is None:
                raise ValueError(
                    "Complete harness copy requires native descriptor access"
                )
            opened = os.fstat(output.directory(())[0])
            if (opened.st_dev, opened.st_ino) != (created.st_dev, created.st_ino):
                raise ValueError(
                    "Complete harness copy root was replaced before copying"
                )
            for path in sorted(
                tree.directories, key=lambda value: (value.count("/"), value)
            ):
                parts = path.split("/")
                os.mkdir(
                    parts[-1], mode=0o700, dir_fd=output.directory(tuple(parts[:-1]))[0]
                )
            for member in tree.members:
                if (
                    member.symlink_target is not None
                    or member.hardlink_target is not None
                ):
                    continue
                parts = member.path.split("/")
                target_fd = os.open(
                    parts[-1],
                    os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                    0o600,
                    dir_fd=output.directory(tuple(parts[:-1]))[0],
                )
                with os.fdopen(target_fd, "wb") as stream:
                    observed = _stream(
                        source, member.path, member.size, stream, access=source_access
                    )
                    if observed != (member.size, member.mode, member.sha256):
                        raise ValueError(
                            "Complete harness source file changed during copying"
                        )
                    stream.flush()
                    os.fchmod(stream.fileno(), modes[member.path])
            for member in tree.members:
                parts = member.path.split("/")
                parent_fd_out = output.directory(tuple(parts[:-1]))[0]
                if member.hardlink_target is not None:
                    target_parts = member.hardlink_target.split("/")
                    destination_parent = os.dup(parent_fd_out)
                    try:
                        os.link(
                            target_parts[-1],
                            parts[-1],
                            src_dir_fd=output.directory(tuple(target_parts[:-1]))[0],
                            dst_dir_fd=destination_parent,
                            follow_symlinks=False,
                        )
                    finally:
                        os.close(destination_parent)
                elif member.symlink_target is not None:
                    os.symlink(member.symlink_target, parts[-1], dir_fd=parent_fd_out)
            output.require_current()
            source_access.require_current()
        # Set directory modes deepest first, after closing each access context.
        # Duplicate only the one descriptor being changed; the bounded access
        # cache can evict other directories and never reuses an old mode frame.
        directory_modes = [
            (tuple(path.split("/")), modes[path])
            for path in sorted(
                tree.directories, key=lambda value: (-value.count("/"), value)
            )
        ] + [((), tree.root_mode)]
        for parts, mode in directory_modes:
            descriptor = -1
            try:
                with _directory_access(destination) as access:
                    if access is None:
                        raise ValueError(
                            "Complete harness copy requires native descriptor access"
                        )
                    descriptor = os.dup(access.directory(parts)[0])
                os.fchmod(descriptor, mode)
            finally:
                if descriptor >= 0:
                    os.close(descriptor)
        copied = observe_complete_namespace(destination, tree.limits)
        if CompleteHarnessTree.from_namespace(copied) != tree:
            raise ValueError("Complete harness copy failed exact read-back")
        current = os.stat(destination.name, dir_fd=parent_fd, follow_symlinks=False)
        if (current.st_dev, current.st_ino) != (created.st_dev, created.st_ino):
            raise ValueError("Complete harness copy root was replaced")
        require_source_current()
        closing = observe_complete_namespace(destination, tree.limits)
        if closing.identity != copied.identity:
            raise ValueError(
                "Complete harness copy changed during closing source checks"
            )
        current = os.stat(destination.name, dir_fd=parent_fd, follow_symlinks=False)
        if (current.st_dev, current.st_ino) != (created.st_dev, created.st_ino):
            raise ValueError("Complete harness copy root was replaced at closing")
        parent_access.require_current()
    return destination
