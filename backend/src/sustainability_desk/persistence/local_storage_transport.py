# ABOUTME(en): Stores private originals and export archives beneath the local workbench root.
# ABOUTME(en): Publishes complete, immutable files and validates the internal reference before access.
from __future__ import annotations

import asyncio
import os
import tempfile
from pathlib import Path

from sustainability_desk.persistence.settings import PersistenceSettings


class PrivateStorageTransportError(RuntimeError):
    """A private local object could not be stored or read."""

    def __init__(self, message: str, *, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


class LocalStorageTransport:
    """File-backed storage for app-owned object references."""

    def __init__(self, settings: PersistenceSettings) -> None:
        self._root = settings.local_storage_root

    def _object_file(self, bucket: str, object_path: str) -> Path:
        segments = [bucket, *object_path.split("/")]
        if any(
            part in {"", ".", ".."} or part.strip() != part or "\\" in part or "\0" in part
            for part in segments
        ) or "/" in bucket:
            raise PrivateStorageTransportError("非法的对象路径")
        root = self._root.resolve()
        resolved = root.joinpath(*segments).resolve()
        if resolved == root or not resolved.is_relative_to(root):
            raise PrivateStorageTransportError("对象路径越出存储根目录")
        return resolved

    async def create(
        self, bucket: str, object_path: str, data: bytes, *, media_type: str
    ) -> None:
        """Publish complete bytes only if no file occupies this reference."""
        del media_type
        target = self._object_file(bucket, object_path)

        def write() -> None:
            target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(dir=target.parent, prefix=".upload-") as staged:
                staged.write(data)
                staged.flush()
                os.fsync(staged.fileno())
                os.link(staged.name, target)

        try:
            await asyncio.to_thread(write)
        except FileExistsError as error:
            raise PrivateStorageTransportError("对象已存在", status_code=409) from error
        except OSError as error:
            raise PrivateStorageTransportError("无法保存本机文件") from error

    async def read(self, bucket: str, object_path: str, *, max_bytes: int | None = None) -> bytes:
        """Read a private file, applying the caller's byte limit when present."""
        if max_bytes is not None and max_bytes < 1:
            raise ValueError("Storage read limit must be positive")
        target = self._object_file(bucket, object_path)

        def read() -> bytes:
            with target.open("rb") as handle:
                return handle.read() if max_bytes is None else handle.read(max_bytes)

        try:
            return await asyncio.to_thread(read)
        except FileNotFoundError as error:
            raise PrivateStorageTransportError("对象不存在", status_code=404) from error
        except OSError as error:
            raise PrivateStorageTransportError("无法读取本机文件") from error

    async def delete(self, bucket: str, object_path: str) -> None:
        """Remove this object if present."""
        target = self._object_file(bucket, object_path)
        try:
            await asyncio.to_thread(target.unlink, missing_ok=True)
        except OSError as error:
            raise PrivateStorageTransportError("无法删除本机文件") from error
