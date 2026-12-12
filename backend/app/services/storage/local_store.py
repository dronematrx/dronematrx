"""Filesystem object store for tests and fully offline setups. Objects live
under a private root directory that is never served by the web app."""
from __future__ import annotations

import hashlib
import shutil
from pathlib import Path
from typing import Iterator

from app.services.storage.base import StorageError, StoredObject, sha256_file


class LocalStorage:
    name = "local"

    def __init__(self, root: Path):
        self.root = root.resolve()
        self.root.mkdir(parents=True, exist_ok=True)

    def _path(self, key: str) -> Path:
        p = (self.root / key).resolve()
        if self.root not in p.parents:
            raise StorageError("key escapes the storage root")
        return p

    def put_file(self, key: str, path: Path, content_type: str) -> StoredObject:
        dst = self._path(key)
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, dst)
        return StoredObject(key, dst.stat().st_size, sha256_file(dst), content_type)

    def put_bytes(self, key: str, data: bytes, content_type: str) -> StoredObject:
        dst = self._path(key)
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes(data)
        return StoredObject(key, len(data), hashlib.sha256(data).hexdigest(), content_type)

    def stat(self, key: str) -> int:
        p = self._path(key)
        if not p.is_file():
            raise StorageError("object not found")
        return p.stat().st_size

    def stream(self, key: str, chunk: int = 1 << 16) -> Iterator[bytes]:
        p = self._path(key)
        if not p.is_file():
            raise StorageError("object not found")

        def gen() -> Iterator[bytes]:
            with open(p, "rb") as f:
                yield from iter(lambda: f.read(chunk), b"")

        return gen()

    def delete(self, key: str) -> None:
        p = self._path(key)
        if p.is_file():
            p.unlink()

    def health(self) -> dict:
        return {"backend": self.name, "ok": self.root.is_dir(), "root": "private"}
