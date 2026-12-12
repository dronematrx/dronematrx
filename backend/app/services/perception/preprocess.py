"""Letterbox an RGB frame into the model input (aspect-preserving, grey pad)."""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from PIL import Image

PAD_VALUE = 114  # YOLOv8 training pad colour


@dataclass
class Letterbox:
    scale: float
    pad_x: float
    pad_y: float
    src_w: int
    src_h: int

    def to_source(self, boxes_xyxy: np.ndarray) -> np.ndarray:
        """Model-input pixel boxes → source-frame pixel boxes (clipped)."""
        b = boxes_xyxy.copy()
        b[:, [0, 2]] = (b[:, [0, 2]] - self.pad_x) / self.scale
        b[:, [1, 3]] = (b[:, [1, 3]] - self.pad_y) / self.scale
        b[:, [0, 2]] = b[:, [0, 2]].clip(0, self.src_w)
        b[:, [1, 3]] = b[:, [1, 3]].clip(0, self.src_h)
        return b


def to_rgb_array(frame) -> np.ndarray:
    if isinstance(frame, Image.Image):
        return np.asarray(frame.convert("RGB"))
    a = np.asarray(frame)
    if a.ndim != 3 or a.shape[2] not in (3, 4):
        raise ValueError(f"expected an HxWx3 RGB frame, got shape {a.shape}")
    return a[:, :, :3]


def letterbox(frame, size: tuple[int, int]) -> tuple[np.ndarray, Letterbox]:
    """frame: HxWx3 uint8 RGB (numpy or PIL). Returns ([1,3,H,W] float32 0..1, Letterbox)."""
    rgb = to_rgb_array(frame)
    h0, w0 = rgb.shape[:2]
    th, tw = size
    s = min(tw / w0, th / h0)
    nw, nh = max(1, round(w0 * s)), max(1, round(h0 * s))
    img = Image.fromarray(rgb.astype(np.uint8)).resize((nw, nh), Image.BILINEAR) if (nw, nh) != (w0, h0) else Image.fromarray(rgb.astype(np.uint8))
    canvas = np.full((th, tw, 3), PAD_VALUE, dtype=np.uint8)
    px, py = (tw - nw) // 2, (th - nh) // 2
    canvas[py:py + nh, px:px + nw] = np.asarray(img)
    x = canvas.transpose(2, 0, 1)[None].astype(np.float32) / 255.0
    return np.ascontiguousarray(x), Letterbox(s, px, py, w0, h0)


def resize_center(frame, size: tuple[int, int]) -> np.ndarray:
    """Classifier input: plain resize to (H, W), [1,3,H,W] float32 0..1."""
    rgb = to_rgb_array(frame)
    th, tw = size
    img = Image.fromarray(rgb.astype(np.uint8)).resize((tw, th), Image.BILINEAR)
    return np.ascontiguousarray(np.asarray(img).transpose(2, 0, 1)[None].astype(np.float32) / 255.0)
