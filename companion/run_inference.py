#!/usr/bin/env python3
"""Drone MatrX companion-computer inference (Jetson Nano / Raspberry Pi 4).

Reuses the backend's perception core (backend/app/services/perception —
pure numpy/PIL/onnxruntime, no server imports). Frames come from any source
ffmpeg can open (V4L2 camera, RTSP, file), decoded to raw RGB through a pipe,
so OpenCV is not required on the vehicle.

    # live: print detection events (JSON lines) and optionally publish to NATS
    python run_inference.py --model yolov8n.onnx --sha256 <hex> --source /dev/video0 \
        --uin DMX-0001 --drone-id <uuid> --nats nats://gcs:4222

    # measured benchmark on THIS device → JSON report for the benchmark doc
    python run_inference.py --model yolov8n.onnx --benchmark 100 --report bench_rpi4.json

Status: written and exercised on a Windows/x86 laptop only. Running it on a
Jetson Nano or Raspberry Pi 4 is NOT TESTED in Sprint 8 (no hardware).
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import platform
import shutil
import subprocess
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.services.perception import contract, pipeline, providers  # noqa: E402

PROVIDER = "onnx"


def frames_from_ffmpeg(source: str, width: int, height: int, fps: float):
    import numpy as np

    exe = os.environ.get("FFMPEG_PATH") or shutil.which("ffmpeg")
    if not exe:
        raise SystemExit("ffmpeg not found (install it or set FFMPEG_PATH)")
    cmd = [exe, "-hide_banner", "-loglevel", "error", "-i", source, "-vf", f"fps={fps},scale={width}:{height}", "-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:1"]
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE)
    n = width * height * 3
    try:
        while True:
            buf = p.stdout.read(n)
            if len(buf) < n:
                return
            yield np.frombuffer(buf, np.uint8).reshape(height, width, 3)
    finally:
        p.kill()


def event(box, res, model_name: str, args) -> dict:
    return {"event_id": f"{args.uin}-{uuid.uuid4().hex}", "drone_id": args.drone_id, "provider": f"{PROVIDER}:{model_name}"[:40],
            "label": box.label, "confidence": round(box.confidence, 4), "bbox": box.bbox_norm(res.frame_w, res.frame_h),
            "inferred_at": datetime.now(timezone.utc).isoformat(), "source": "hardware",
            "location_error": "companion has no camera-to-ground projection; location not computed"}


async def publish_loop(args, pipe, model_name):
    nc = None
    if args.nats:
        import nats  # nats-py

        nc = await nats.connect(args.nats)
    try:
        for frame in frames_from_ffmpeg(args.source, args.width, args.height, args.fps):
            res = pipe.run(frame)
            for b in res.boxes:
                ev = event(b, res, model_name, args)
                line = json.dumps(ev)
                print(line, flush=True)
                if nc:
                    await nc.publish(f"drone.{args.uin}.detection", line.encode())
    finally:
        if nc:
            await nc.drain()


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--model", required=True)
    ap.add_argument("--sha256", help="expected sha256 (from Model Management); refuse to run on mismatch")
    ap.add_argument("--target", choices=sorted(providers.PREFERENCES), help="default: auto-detect")
    ap.add_argument("--confidence", type=float, default=0.35)
    ap.add_argument("--threads", type=int)
    ap.add_argument("--source", default="/dev/video0")
    ap.add_argument("--width", type=int, default=1280)
    ap.add_argument("--height", type=int, default=720)
    ap.add_argument("--fps", type=float, default=5)
    ap.add_argument("--uin")
    ap.add_argument("--drone-id")
    ap.add_argument("--nats")
    ap.add_argument("--benchmark", type=int, metavar="RUNS")
    ap.add_argument("--report")
    args = ap.parse_args()

    if args.sha256:
        got = contract.sha256_file(args.model)
        if got != args.sha256.lower():
            raise SystemExit(f"model sha256 mismatch: expected {args.sha256}, got {got}")
    c = contract.inspect(args.model)
    pipe = pipeline.Pipeline(args.model, c, confidence=args.confidence, target=args.target, threads=args.threads)
    print(f"loaded {Path(args.model).name} in {pipe.load_ms:.0f} ms on {pipe.active_providers} (target {pipe.choice.target}; "
          f"skipped {pipe.choice.skipped or 'none'})", file=sys.stderr)

    if args.benchmark:
        frames = pipeline.synthetic_frames(4, args.width, args.height)
        rep = pipeline.benchmark(pipe, frames, warmup=5, runs=args.benchmark)
        rep.update(host={"machine": platform.machine(), "system": platform.system(), "release": platform.release(), "python": platform.python_version()},
                   model=Path(args.model).name, sha256=c.sha256, frame=[args.width, args.height],
                   measured_at=datetime.now(timezone.utc).isoformat(), frames="synthetic random RGB (latency only, not accuracy)")
        out = json.dumps(rep, indent=1)
        print(out)
        if args.report:
            Path(args.report).write_text(out)
        return
    if not (args.uin and args.drone_id):
        raise SystemExit("--uin and --drone-id are required for live inference")
    t = time.time()
    try:
        asyncio.run(publish_loop(args, pipe, Path(args.model).stem))
    except KeyboardInterrupt:
        pass
    print(f"stopped after {time.time() - t:.0f} s", file=sys.stderr)


if __name__ == "__main__":
    main()
