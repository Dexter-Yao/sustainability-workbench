# ABOUTME(en): POSIX workspace file access, source fingerprints and single-file publication.
# ABOUTME(en): Source paths are relative to the selected root and never follow symlinks.
from __future__ import annotations

import hashlib
import os
import stat
from contextlib import ExitStack, contextmanager, suppress
from pathlib import Path, PurePosixPath
from typing import BinaryIO, Callable, Iterator
from uuid import uuid4

WORKSPACE_DATA_DIR = ".sustainability-workbench"


def source_parts(relative_path: str) -> tuple[str, ...]:
    """Parse a canonical workspace-relative path outside the report store."""
    path = PurePosixPath(relative_path)
    if (
        path.is_absolute()
        or not path.parts
        or path.as_posix() != relative_path
        or ".." in path.parts
        or "\\" in relative_path
        or "\x00" in relative_path
        or path.parts[0].casefold() == WORKSPACE_DATA_DIR
    ):
        raise ValueError("Invalid workspace source path")
    return path.parts


@contextmanager
def directory_fd(path: str | Path, *, parent: int | None = None) -> Iterator[int]:
    """Open a directory without following its final component."""
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
    try:
        yield fd
    finally:
        os.close(fd)


@contextmanager
def regular_file(name: str, *, parent: int) -> Iterator[BinaryIO]:
    """Open a regular file without following a link or blocking on special files."""
    fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ValueError("Expected a regular file")
        with os.fdopen(fd, "rb", closefd=False) as stream:
            yield stream
    finally:
        os.close(fd)


def _file_version(info: os.stat_result) -> tuple[int, int, int, int, int]:
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def read_source_file(
    root: int, relative_path: str, *, include_bytes: bool = False
) -> tuple[str, bytes | None]:
    """Hash the selected file and optionally return the same bytes that were hashed."""
    *directories, name = source_parts(relative_path)
    parent = root
    with ExitStack() as stack:
        for directory in directories:
            parent = stack.enter_context(directory_fd(directory, parent=parent))
        with regular_file(name, parent=parent) as stream:
            before = _file_version(os.fstat(stream.fileno()))
            data = stream.read() if include_bytes else None
            digest = (
                hashlib.sha256(data)
                if data is not None
                else hashlib.file_digest(stream, "sha256")
            )
            named_file = os.stat(name, dir_fd=parent, follow_symlinks=False)
            after = _file_version(os.fstat(stream.fileno()))
            if before != after or after != _file_version(named_file):
                raise ValueError("Workspace source changed while reading")
    return digest.hexdigest(), data


def publish_file(
    directory: int,
    name: str,
    data: bytes,
    *,
    before_replace: Callable[[], None],
    replace: bool = True,
) -> None:
    """Stage and sync a sibling file, then atomically publish it."""
    temporary = f".{name}.{uuid4().hex}.tmp"
    fd = os.open(
        temporary, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600, dir_fd=directory
    )
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        before_replace()
        if replace:
            os.replace(temporary, name, src_dir_fd=directory, dst_dir_fd=directory)
        else:
            os.link(temporary, name, src_dir_fd=directory, dst_dir_fd=directory)
            os.unlink(temporary, dir_fd=directory)
    except BaseException:
        with suppress(OSError):
            os.unlink(temporary, dir_fd=directory)
        raise
