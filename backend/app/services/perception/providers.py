"""Execution-provider selection with explicit CPU fallback.

Targets:
    jetson   NVIDIA Jetson Nano: TensorRT → CUDA → CPU
    rpi4     Raspberry Pi 4 (ARM64): CPU (XNNPACK if the wheel has it) → CPU
    laptop   development host: CUDA/DirectML if present → CPU
    cpu      CPU only

Only providers that the installed onnxruntime actually offers are used; every
skipped provider is reported, so a benchmark never claims hardware it did not
run on.
"""
from __future__ import annotations

import platform
from dataclasses import dataclass, field

PREFERENCES: dict[str, list[str]] = {
    "jetson": ["TensorrtExecutionProvider", "CUDAExecutionProvider", "CPUExecutionProvider"],
    "rpi4": ["XnnpackExecutionProvider", "CPUExecutionProvider"],
    "laptop": ["CUDAExecutionProvider", "DmlExecutionProvider", "CPUExecutionProvider"],
    "cpu": ["CPUExecutionProvider"],
}


@dataclass
class ProviderChoice:
    target: str
    providers: list[str]
    skipped: list[str] = field(default_factory=list)
    available: list[str] = field(default_factory=list)

    @property
    def fell_back_to_cpu(self) -> bool:
        return self.providers[0] == "CPUExecutionProvider" and self.target not in ("cpu", "rpi4")


def detect_target() -> str:
    m = platform.machine().lower()
    try:
        with open("/proc/device-tree/model", encoding="ascii", errors="ignore") as f:
            model = f.read().lower()
    except OSError:
        model = ""
    if "jetson" in model or "nvidia" in model:
        return "jetson"
    if "raspberry pi 4" in model:
        return "rpi4"
    if m in ("aarch64", "arm64") and "raspberry" in model:
        return "rpi4"
    return "laptop"


def choose(target: str | None = None, available: list[str] | None = None) -> ProviderChoice:
    if available is None:
        import onnxruntime as ort

        available = ort.get_available_providers()
    target = target or detect_target()
    prefs = PREFERENCES.get(target, PREFERENCES["cpu"])
    chosen = [p for p in prefs if p in available]
    if "CPUExecutionProvider" not in chosen:
        chosen.append("CPUExecutionProvider")  # always the last resort
    return ProviderChoice(target, chosen, [p for p in prefs if p not in available], list(available))
