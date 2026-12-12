"""Crop-stress classification: INTERFACE ONLY — status BLOCKED.

No trained crop-stress model exists in this project, and none is invented
here. This module fixes the contract a future model must meet so it can be
uploaded through Model Management and run unchanged:

    task            classification
    input           [1, 3, H, W] float32, RGB, 0..1 (H, W fixed, e.g. 224)
    output          [1, C] logits or probabilities
    labels          exactly REQUIRED_LABELS (any order) — names in metadata
                    or supplied at upload
    imagery         nadir RGB tiles; multispectral (NDVI) is out of scope

Until such a model is uploaded and simulation-validated, `available()` is
False and `classify_tile` raises CropStressUnavailable — the UI shows
"Crop-stress model: not available" instead of any output.
"""
from __future__ import annotations

REQUIRED_LABELS = ("healthy", "water_stress", "nutrient_deficiency", "disease")
STATUS = "BLOCKED"
REASON = "No trained crop-stress model or labelled dataset is available; interface defined, no model shipped."


class CropStressUnavailable(Exception):
    pass


def check_labels(labels: list[str]) -> list[str]:
    """Missing required labels (empty list = compatible)."""
    have = {x.strip().lower() for x in labels}
    return [x for x in REQUIRED_LABELS if x not in have]


def available(pipeline=None) -> bool:
    return pipeline is not None and pipeline.contract.task == "classification" and not check_labels(pipeline.contract.labels)


def classify_tile(pipeline, tile):
    if not available(pipeline):
        raise CropStressUnavailable(REASON)
    return pipeline.run(tile).classes
