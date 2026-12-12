"""Download the bundled YOLOv8n ONNX model (not committed: 12.8 MB, AGPL-3.0).

    backend/venv/Scripts/python.exe backend/model_store/fetch_bundled.py

Source: Ultralytics assets release v8.4.0 (official export). The sha256 is
pinned; a mismatching download is deleted and the script fails.
"""
from __future__ import annotations

import hashlib
import sys
import urllib.request
from pathlib import Path

URL = "https://github.com/ultralytics/assets/releases/download/v8.4.0/yolov8n.onnx"
SHA256 = "b2bc52f40e8e1c532427d5bde3575a5d5b571b739fab2c6df443733ed1589cbd"
DEST = Path(__file__).resolve().parent / "bundled" / "yolov8n.onnx"


def sha(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def main() -> int:
    if DEST.exists() and sha(DEST) == SHA256:
        print(f"already present and verified: {DEST}")
        return 0
    DEST.parent.mkdir(parents=True, exist_ok=True)
    tmp = DEST.with_suffix(".part")
    print(f"downloading {URL}")
    urllib.request.urlretrieve(URL, tmp)
    got = sha(tmp)
    if got != SHA256:
        tmp.unlink(missing_ok=True)
        print(f"sha256 mismatch: expected {SHA256}, got {got}", file=sys.stderr)
        return 1
    tmp.replace(DEST)
    print(f"ok: {DEST} ({DEST.stat().st_size} bytes, sha256 verified)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
