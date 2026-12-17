"""Write the public API's OpenAPI document to docs-site/openapi.json.

    python scripts/export_openapi.py            # refresh
    python scripts/export_openapi.py --check    # exit 1 if the file is out of date
"""
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))
os.environ.setdefault("TELEMETRY_SIMULATOR_ENABLED", "false")

from app.main import public_api  # noqa: E402

TARGET = ROOT / "docs-site" / "openapi.json"


def main() -> int:
    text = json.dumps(public_api.openapi(), indent=2, ensure_ascii=False) + "\n"
    if "--check" in sys.argv:
        ok = TARGET.exists() and TARGET.read_text(encoding="utf-8") == text
        print("openapi.json is up to date" if ok else "docs-site/openapi.json is out of date: run python scripts/export_openapi.py")
        return 0 if ok else 1
    TARGET.parent.mkdir(exist_ok=True)
    TARGET.write_text(text, encoding="utf-8", newline="\n")
    print(f"wrote {TARGET.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
