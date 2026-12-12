"""Inference pipeline: timed load, then preprocess → run → postprocess (each timed)."""
from __future__ import annotations

import statistics
import time
from dataclasses import dataclass, field

import numpy as np

from app.services.perception import postprocess, preprocess, providers
from app.services.perception.contract import ModelContract


@dataclass
class Timings:
    preprocess_ms: float
    inference_ms: float
    postprocess_ms: float

    @property
    def total_ms(self) -> float:
        return self.preprocess_ms + self.inference_ms + self.postprocess_ms


@dataclass
class Result:
    boxes: list[postprocess.Box] = field(default_factory=list)
    classes: list[tuple[str, float]] = field(default_factory=list)
    timings: Timings | None = None
    frame_w: int = 0
    frame_h: int = 0


class Pipeline:
    def __init__(self, model_path: str, contract: ModelContract, confidence: float = 0.25, iou: float = 0.45,
                 target: str | None = None, class_map: dict[str, str] | None = postprocess.COCO_MISSION_MAP, threads: int | None = None):
        import onnxruntime as ort

        self.contract, self.confidence, self.iou, self.class_map = contract, confidence, iou, class_map
        self.choice = providers.choose(target)
        so = ort.SessionOptions()
        so.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
        if threads:
            so.intra_op_num_threads = threads
        t = time.perf_counter()
        self.session = ort.InferenceSession(model_path, sess_options=so, providers=self.choice.providers)
        self.load_ms = (time.perf_counter() - t) * 1000
        self.active_providers = self.session.get_providers()

    def run(self, frame) -> Result:
        t0 = time.perf_counter()
        if self.contract.task == "detection":
            x, lb = preprocess.letterbox(frame, self.contract.input_hw)
        else:
            x, lb = preprocess.resize_center(frame, self.contract.input_hw), None
        t1 = time.perf_counter()
        out = self.session.run([self.contract.output_name], {self.contract.input_name: x})[0]
        t2 = time.perf_counter()
        res = Result()
        if self.contract.task == "detection":
            res.boxes = postprocess.decode_yolov8(out, self.contract.labels, lb, self.confidence, self.iou, self.class_map)
            res.frame_w, res.frame_h = lb.src_w, lb.src_h
        else:
            res.classes = postprocess.classify(out, self.contract.labels)
        t3 = time.perf_counter()
        res.timings = Timings((t1 - t0) * 1000, (t2 - t1) * 1000, (t3 - t2) * 1000)
        return res


def benchmark(pipe: Pipeline, frames: list, warmup: int = 3, runs: int = 30) -> dict:
    """Measured, never estimated: per-stage percentiles and end-to-end FPS on this host."""
    for i in range(warmup):
        pipe.run(frames[i % len(frames)])
    tt: list[Timings] = []
    t = time.perf_counter()
    for i in range(runs):
        tt.append(pipe.run(frames[i % len(frames)]).timings)
    wall = time.perf_counter() - t

    def pct(xs: list[float], q: float) -> float:
        s = sorted(xs)
        return round(s[min(len(s) - 1, int(round(q * (len(s) - 1))))], 2)

    tot = [x.total_ms for x in tt]
    return {"runs": runs, "fps": round(runs / wall, 2), "load_ms": round(pipe.load_ms, 1), "providers": pipe.active_providers,
            "target": pipe.choice.target, "skipped_providers": pipe.choice.skipped,
            "total_ms": {"p50": pct(tot, 0.5), "p95": pct(tot, 0.95), "mean": round(statistics.fmean(tot), 2)},
            "preprocess_ms_p50": pct([x.preprocess_ms for x in tt], 0.5), "inference_ms_p50": pct([x.inference_ms for x in tt], 0.5),
            "postprocess_ms_p50": pct([x.postprocess_ms for x in tt], 0.5), "input": pipe.contract.input_shape}


def synthetic_frames(n: int = 4, w: int = 1280, h: int = 720, seed: int = 0) -> list[np.ndarray]:
    rng = np.random.default_rng(seed)
    return [rng.integers(0, 255, (h, w, 3), dtype=np.uint8) for _ in range(n)]
