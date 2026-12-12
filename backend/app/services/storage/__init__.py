"""Object storage for generated reports and exports.

Only the backend holds storage credentials. Browsers receive backend-signed,
organization-scoped, time-limited links (see signing.py) and the backend
streams the object after verifying the link.

Key layout: {organization_id}/{mission_id}/{report_or_export_id}/{filename}
"""
from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path

from app.core.config import get_settings
from app.services.storage.base import ObjectStorage, StorageError, StoredObject

_SAFE = re.compile(r"^[A-Za-z0-9._-]+$")


def object_key(organization_id, mission_id, item_id, filename: str) -> str:
    """Build a storage key; every part is validated so no key can escape its prefix."""
    parts = [str(organization_id), str(mission_id), str(item_id), filename]
    for p in parts:
        if not _SAFE.match(p) or p in (".", ".."):
            raise StorageError(f"unsafe key component: {p!r}")
    return "/".join(parts)


def _backend_root() -> Path:
    return Path(__file__).resolve().parents[3]


@lru_cache
def get_storage() -> ObjectStorage:
    s = get_settings()
    if s.STORAGE_BACKEND == "local":
        from app.services.storage.local_store import LocalStorage

        root = Path(s.LOCAL_STORAGE_DIR)
        return LocalStorage(root if root.is_absolute() else _backend_root() / root)
    from app.services.storage.minio_store import MinioStorage

    return MinioStorage(s.MINIO_ENDPOINT, s.MINIO_ACCESS_KEY, s.MINIO_SECRET_KEY, s.MINIO_BUCKET, s.MINIO_SECURE)


def reset_storage() -> None:
    get_storage.cache_clear()


__all__ = ["ObjectStorage", "StorageError", "StoredObject", "get_storage", "object_key", "reset_storage"]
