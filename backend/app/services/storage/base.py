from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator, Protocol


class StorageError(Exception):
    pass


@dataclass
class StoredObject:
    key: str
    size: int
    sha256: str
    content_type: str


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


class ObjectStorage(Protocol):
    name: str

    def put_file(self, key: str, path: Path, content_type: str) -> StoredObject: ...

    def put_bytes(self, key: str, data: bytes, content_type: str) -> StoredObject: ...

    def stat(self, key: str) -> int:
        """Size in bytes; raises StorageError when missing."""
        ...

    def stream(self, key: str, chunk: int = 1 << 16) -> Iterator[bytes]: ...

    def delete(self, key: str) -> None: ...

    def health(self) -> dict: ...
