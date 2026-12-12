"""YOLOv8 output decoding, class mapping and NMS (numpy only)."""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from app.services.perception.preprocess import Letterbox

# COCO → mission classes. Only these are reported; everything else is dropped.
COCO_MISSION_MAP = {"person": "person", "car": "vehicle", "motorcycle": "vehicle", "bus": "vehicle", "truck": "vehicle"}


@dataclass
class Box:
    label: str  # mission label (person / vehicle) or the model's own label
    source_label: str  # the model's class name
    class_id: int
    confidence: float
    x1: float
    y1: float
    x2: float
    y2: float

    def bbox_norm(self, w: int, h: int) -> dict:
        return {"x": round(self.x1 / w, 5), "y": round(self.y1 / h, 5), "w": round((self.x2 - self.x1) / w, 5), "h": round((self.y2 - self.y1) / h, 5)}


def iou(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """IoU of one box a (4,) against boxes b (N,4), xyxy."""
    x1, y1 = np.maximum(a[0], b[:, 0]), np.maximum(a[1], b[:, 1])
    x2, y2 = np.minimum(a[2], b[:, 2]), np.minimum(a[3], b[:, 3])
    inter = np.clip(x2 - x1, 0, None) * np.clip(y2 - y1, 0, None)
    area = lambda r: (r[..., 2] - r[..., 0]) * (r[..., 3] - r[..., 1])  # noqa: E731
    return inter / np.maximum(area(a) + area(b) - inter, 1e-9)


def nms(boxes: np.ndarray, scores: np.ndarray, iou_thr: float) -> list[int]:
    order = scores.argsort()[::-1]
    keep: list[int] = []
    while order.size:
        i = int(order[0])
        keep.append(i)
        if order.size == 1:
            break
        rest = order[1:]
        order = rest[iou(boxes[i], boxes[rest]) <= iou_thr]
    return keep


def decode_yolov8(out: np.ndarray, labels: list[str], lb: Letterbox, conf_thr: float, iou_thr: float = 0.45,
                  class_map: dict[str, str] | None = COCO_MISSION_MAP, max_det: int = 100) -> list[Box]:
    """out: [1, 4+nc, N]. Boxes are cx,cy,w,h in model-input pixels. Class-aware NMS
    on mission labels (a car and a truck on the same object merge as one vehicle)."""
    p = out[0].T  # [N, 4+nc]
    scores_all = p[:, 4:]
    cls = scores_all.argmax(1)
    conf = scores_all[np.arange(len(cls)), cls]
    m = conf >= conf_thr
    if class_map is not None:
        allowed = np.array([labels[c] in class_map for c in range(len(labels))])
        m &= allowed[cls]
    if not m.any():
        return []
    p, cls, conf = p[m], cls[m], conf[m]
    xyxy = np.stack([p[:, 0] - p[:, 2] / 2, p[:, 1] - p[:, 3] / 2, p[:, 0] + p[:, 2] / 2, p[:, 1] + p[:, 3] / 2], 1)
    xyxy = lb.to_source(xyxy)
    mission = np.array([class_map.get(labels[c], labels[c]) if class_map is not None else labels[c] for c in cls])
    out_boxes: list[Box] = []
    for lab in np.unique(mission):
        idx = np.where(mission == lab)[0]
        for k in nms(xyxy[idx], conf[idx], iou_thr):
            i = idx[k]
            x1, y1, x2, y2 = (float(v) for v in xyxy[i])
            if x2 - x1 < 1 or y2 - y1 < 1:
                continue
            out_boxes.append(Box(str(lab), labels[int(cls[i])], int(cls[i]), float(conf[i]), x1, y1, x2, y2))
    out_boxes.sort(key=lambda b: -b.confidence)
    return out_boxes[:max_det]


def softmax(x: np.ndarray) -> np.ndarray:
    e = np.exp(x - x.max())
    return e / e.sum()


def classify(out: np.ndarray, labels: list[str], top_k: int = 3) -> list[tuple[str, float]]:
    v = out.reshape(-1).astype(np.float64)
    probs = v if (v.min() >= 0 and abs(v.sum() - 1) < 1e-3) else softmax(v)
    idx = probs.argsort()[::-1][:top_k]
    return [(labels[i], float(probs[i])) for i in idx]
