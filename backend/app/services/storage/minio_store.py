from __future__ import annotations

import hashlib
import io
from pathlib import Path
from typing import Iterator

from minio import Minio
from minio.error import S3Error
from urllib3.exceptions import HTTPError as Urllib3Error

from app.services.storage.base import StorageError, StoredObject, sha256_file


class MinioStorage:
    name = "minio"

    def __init__(self, endpoint: str, access_key: str, secret_key: str, bucket: str, secure: bool = False):
        self.client = Minio(endpoint, access_key=access_key, secret_key=secret_key, secure=secure)
        self.bucket = bucket
        self._bucket_ready = False

    def _ensure_bucket(self) -> None:
        if self._bucket_ready:
            return
        try:
            if not self.client.bucket_exists(self.bucket):
                self.client.make_bucket(self.bucket)  # private by default: no bucket policy is ever set
        except (S3Error, Urllib3Error, OSError) as exc:
            raise StorageError(f"object storage unavailable: {type(exc).__name__}") from exc
        self._bucket_ready = True

    def put_file(self, key: str, path: Path, content_type: str) -> StoredObject:
        self._ensure_bucket()
        size = path.stat().st_size
        digest = sha256_file(path)
        try:
            self.client.fput_object(self.bucket, key, str(path), content_type=content_type, metadata={"sha256": digest})
        except (S3Error, Urllib3Error, OSError) as exc:
            raise StorageError(f"upload failed: {type(exc).__name__}") from exc
        return StoredObject(key, size, digest, content_type)

    def put_bytes(self, key: str, data: bytes, content_type: str) -> StoredObject:
        self._ensure_bucket()
        digest = hashlib.sha256(data).hexdigest()
        try:
            self.client.put_object(self.bucket, key, io.BytesIO(data), len(data), content_type=content_type, metadata={"sha256": digest})
        except (S3Error, Urllib3Error, OSError) as exc:
            raise StorageError(f"upload failed: {type(exc).__name__}") from exc
        return StoredObject(key, len(data), digest, content_type)

    def stat(self, key: str) -> int:
        self._ensure_bucket()
        try:
            return int(self.client.stat_object(self.bucket, key).size)
        except S3Error as exc:
            raise StorageError("object not found") from exc
        except (Urllib3Error, OSError) as exc:
            raise StorageError(f"object storage unavailable: {type(exc).__name__}") from exc

    def stream(self, key: str, chunk: int = 1 << 16) -> Iterator[bytes]:
        self._ensure_bucket()
        try:
            resp = self.client.get_object(self.bucket, key)
        except S3Error as exc:
            raise StorageError("object not found") from exc
        except (Urllib3Error, OSError) as exc:
            raise StorageError(f"object storage unavailable: {type(exc).__name__}") from exc

        def gen() -> Iterator[bytes]:
            try:
                yield from resp.stream(chunk)
            finally:
                resp.close()
                resp.release_conn()

        return gen()

    def delete(self, key: str) -> None:
        self._ensure_bucket()
        try:
            self.client.remove_object(self.bucket, key)
        except (S3Error, Urllib3Error, OSError) as exc:
            raise StorageError(f"delete failed: {type(exc).__name__}") from exc

    def health(self) -> dict:
        try:
            self._ensure_bucket()
            return {"backend": self.name, "ok": True, "bucket": self.bucket}
        except StorageError as exc:
            return {"backend": self.name, "ok": False, "error": str(exc)}
