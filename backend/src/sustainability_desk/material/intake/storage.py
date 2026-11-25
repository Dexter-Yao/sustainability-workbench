# ABOUTME(en): Stores original material files using app-owned identifiers in private local storage.
from __future__ import annotations

from uuid import UUID

from sustainability_desk.material.intake.models import MaterialKind
from sustainability_desk.persistence.local_storage_transport import (
    LocalStorageTransport,
    PrivateStorageTransportError,
)
from sustainability_desk.persistence.settings import PersistenceSettings

MATERIALS_BUCKET = "materials"


class MaterialStorageError(RuntimeError):
    """私有资料对象操作失败。"""


class MaterialObjectExistsError(MaterialStorageError):
    """A previous attempt already published this private original."""


class MaterialStorageClient:
    """Own the object naming and read/write interface for report originals."""

    def __init__(self, settings: PersistenceSettings) -> None:
        self._transport = LocalStorageTransport(settings)

    @staticmethod
    def object_path(
        account_id: UUID,
        workspace_id: UUID,
        source_id: UUID,
        kind: MaterialKind,
    ) -> str:
        """从内部 ID 生成不可由用户文件名操纵的对象路径。"""
        suffix = "jpg" if kind == "jpeg" else kind
        return f"{account_id}/{workspace_id}/{source_id}.{suffix}"

    async def upload(self, object_path: str, data: bytes, media_type: str) -> None:
        """创建新对象，禁止 upsert 遮盖去重或所有权错误。"""
        try:
            await self._transport.create(
                MATERIALS_BUCKET, object_path, data, media_type=media_type
            )
        except PrivateStorageTransportError as error:
            if error.status_code == 409:
                raise MaterialObjectExistsError(str(error)) from error
            raise MaterialStorageError(str(error)) from error

    async def download(
        self,
        object_path: str,
        *,
        max_bytes: int | None = None,
    ) -> bytes:
        try:
            return await self._transport.read(
                MATERIALS_BUCKET,
                object_path,
                max_bytes=max_bytes,
            )
        except PrivateStorageTransportError as error:
            raise MaterialStorageError(str(error)) from error

    async def delete(self, object_path: str) -> None:
        try:
            await self._transport.delete(MATERIALS_BUCKET, object_path)
        except PrivateStorageTransportError as error:
            raise MaterialStorageError(str(error)) from error
