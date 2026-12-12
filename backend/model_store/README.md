# model_store

Server-side model files (never served directly; paths are never derived from client filenames).

| Path | What | In git |
|---|---|---|
| `bundled/yolov8n.onnx` | Ultralytics YOLOv8n (COCO), official ONNX export, AGPL-3.0 | no — run `fetch_bundled.py` (sha256-pinned) |
| `<organization-id>/<random>.onnx` | models uploaded through Settings → Plugins → Model Management | no |
| `samples/` | local sanity-check images (e.g. Ultralytics `bus.jpg`) | no |

The bundled model is registered automatically per organization (status `uploaded`); it must pass
simulation validation and admin approval like any uploaded model before deployment.
