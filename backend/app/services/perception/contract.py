"""ONNX model contract: inspect and validate an uploaded file.

Accepted:
    detection       YOLOv8-style: input [1,3,H,W] float32 (0..1, RGB, NCHW),
                    output [1, 4+nc, N] (cx, cy, w, h, class scores)
    classification  input [1,3,H,W]; output [1, nc] (logits or probabilities)

Rejected (each with a reason): not an ONNX protobuf, onnx.checker failure,
external tensor data (weights outside the file — could read arbitrary paths),
custom-domain operators, opset outside 7..21, more than one input, dynamic
spatial input size, output shape that does not match the task, label count
that does not match the output.
"""
from __future__ import annotations

import ast
import hashlib
import os
from dataclasses import asdict, dataclass, field
from pathlib import Path

MIN_OPSET, MAX_OPSET = 7, 21
STANDARD_DOMAINS = {"", "ai.onnx", "ai.onnx.ml"}


class ContractError(Exception):
    def __init__(self, reason: str, detail: str):
        super().__init__(detail)
        self.reason, self.detail = reason, detail


@dataclass
class ModelContract:
    task: str  # detection | classification
    output_format: str  # yolov8 | classifier
    input_name: str
    input_shape: list[int]  # [1, 3, H, W]
    input_dtype: str
    output_name: str
    output_shape: list
    num_classes: int
    labels: list[str]
    opset: int
    ir_version: int
    producer: str
    size_bytes: int
    sha256: str
    notes: list[str] = field(default_factory=list)

    @property
    def input_hw(self) -> tuple[int, int]:
        return self.input_shape[2], self.input_shape[3]

    def to_dict(self) -> dict:
        return asdict(self)


def sha256_file(path: str | os.PathLike) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def _dims(vi) -> list:
    out = []
    for d in vi.type.tensor_type.shape.dim:
        out.append(d.dim_value if d.HasField("dim_value") else (d.dim_param or "?"))
    return out


def _labels_from_metadata(model) -> list[str]:
    meta = {p.key: p.value for p in model.metadata_props}
    raw = meta.get("names")
    if not raw:
        return []
    try:
        names = ast.literal_eval(raw)  # Ultralytics writes a Python dict literal; literal_eval never executes code
    except (ValueError, SyntaxError):
        return []
    if isinstance(names, dict):
        return [str(names[k]) for k in sorted(names)]
    if isinstance(names, (list, tuple)):
        return [str(x) for x in names]
    return []


def inspect(path: str | os.PathLike, task: str | None = None, labels: list[str] | None = None) -> ModelContract:
    import onnx
    from onnx import external_data_helper

    p = Path(path)
    size = p.stat().st_size
    try:
        model = onnx.load(str(p), load_external_data=False)
    except Exception as exc:  # protobuf decode error
        raise ContractError("not_onnx", f"Not a valid ONNX file: {type(exc).__name__}") from exc
    ext = [t.name for t in external_data_helper._get_all_tensors(model) if external_data_helper.uses_external_data(t)]
    if ext:
        raise ContractError("external_data", f"Model references external weight files ({len(ext)} tensors); upload a single self-contained .onnx")
    try:
        onnx.checker.check_model(model, full_check=False)
    except Exception as exc:
        raise ContractError("checker_failed", f"ONNX checker rejected the model: {str(exc)[:300]}") from exc
    custom = sorted({n.domain for n in model.graph.node if n.domain not in STANDARD_DOMAINS})
    if custom:
        raise ContractError("custom_ops", f"Custom operator domains are not allowed: {', '.join(custom)}")
    opset = max((o.version for o in model.opset_import if o.domain in ("", "ai.onnx")), default=0)
    if not MIN_OPSET <= opset <= MAX_OPSET:
        raise ContractError("opset", f"Opset {opset} is outside the supported range {MIN_OPSET}–{MAX_OPSET}")
    inits = {i.name for i in model.graph.initializer}
    inputs = [i for i in model.graph.input if i.name not in inits]
    if len(inputs) != 1:
        raise ContractError("inputs", f"Expected exactly one image input, found {len(inputs)}")
    inp = inputs[0]
    ishape = _dims(inp)
    if len(ishape) != 4 or ishape[1] != 3:
        raise ContractError("input_shape", f"Input must be [N,3,H,W] (NCHW RGB), got {ishape}")
    if not all(isinstance(x, int) and x > 0 for x in ishape[2:]):
        raise ContractError("input_shape", f"Input height/width must be fixed, got {ishape}")
    elem = inp.type.tensor_type.elem_type
    if elem != onnx.TensorProto.FLOAT:
        raise ContractError("input_dtype", f"Input must be float32, got {onnx.TensorProto.DataType.Name(elem)}")
    if len(model.graph.output) < 1:
        raise ContractError("outputs", "Model has no outputs")
    out = model.graph.output[0]
    oshape = _dims(out)
    names = labels or _labels_from_metadata(model)
    notes: list[str] = []
    if len(model.graph.output) > 1:
        notes.append(f"{len(model.graph.output)} outputs; only '{out.name}' is used")
    if task is None:
        task = "detection" if len(oshape) == 3 else "classification" if len(oshape) == 2 else "unknown"
    if task == "detection":
        if len(oshape) != 3 or not isinstance(oshape[1], int) or oshape[1] < 5:
            raise ContractError("output_shape", f"Detection output must be [1, 4+classes, N] (YOLOv8), got {oshape}")
        nc, fmt = oshape[1] - 4, "yolov8"
    elif task == "classification":
        if len(oshape) != 2 or not isinstance(oshape[1], int) or oshape[1] < 2:
            raise ContractError("output_shape", f"Classification output must be [1, classes], got {oshape}")
        nc, fmt = oshape[1], "classifier"
    else:
        raise ContractError("task", f"Cannot tell the task from output shape {oshape}; choose detection or classification")
    if names and len(names) != nc:
        raise ContractError("labels", f"{len(names)} labels supplied but the model outputs {nc} classes")
    if not names:
        names = [f"class_{i}" for i in range(nc)]
        notes.append("no class names in the model metadata; generic names used")
    ishape = [1 if not isinstance(ishape[0], int) else ishape[0], *ishape[1:]]
    return ModelContract(task, fmt, inp.name, ishape, "float32", out.name, oshape, nc, names, opset, model.ir_version,
                         f"{model.producer_name} {model.producer_version}".strip(), size, sha256_file(p), notes)
