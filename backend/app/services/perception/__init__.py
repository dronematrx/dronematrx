"""Sprint 8.1 perception runtime (ONNX Runtime).

This package deliberately imports nothing from `app.*`: the same code runs in
the backend (simulation validation, benchmarks) and on a companion computer
(Jetson Nano / Raspberry Pi 4) via companion/run_inference.py.

    providers   choose execution providers, fall back to CPU, report why
    contract    inspect + validate an ONNX file (no external data, I/O shapes)
    preprocess  letterbox resize to the model input (PIL + numpy)
    postprocess YOLOv8 decode + NMS; classifier softmax
    pipeline    load (timed) → preprocess → run → postprocess (timed)
    crop_stress interface only; no model exists yet (BLOCKED)
"""
