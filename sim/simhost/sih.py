"""PX4 SIH physics (Sprint 10.2): no Gazebo server.

Each PX4 instance runs its own Simulation-In-Hardware model (airframe 10040
sihsim_quadx) at the home position it is given. There is no shared world, so
there is no ground-truth pose, no obstacles, no wind, no cameras and no
simulation-speed control: those features report "unavailable" instead of
pretending. What SIH gives is a cheap, real PX4 flight stack per drone, which
is what a 16-drone stress test on an 8 GB Docker VM needs.

`SihWorld` implements the subset of `GazeboWorld` the session calls.
"""
from __future__ import annotations

import time
from pathlib import Path

SIH_AIRFRAME = 10040
SIH_MODEL = "sihsim_quadx"


class SihWorld:
    physics = "sih"

    def __init__(self, log_path: Path):
        self.log_path = Path(log_path)
        self.stats: dict = {"physics": "sih", "paused": False}
        self.started: float | None = None

    def start(self, timeout_s: float = 0.0) -> None:
        self.started = time.time()
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        self.log_path.write_text("PX4 SIH physics: no Gazebo server\n")

    def stop(self) -> None:
        self.started = None

    def achieved_rtf(self, window_s: float = 3.0) -> float | None:
        return None  # SIH runs in real time; no world clock to measure

    def set_real_time_factor(self, factor: float) -> bool:
        return factor == 1.0

    def pause(self, paused: bool) -> bool:
        return False

    def model_pose(self, model: str):
        return None  # no independent ground truth with SIH

    def model_yaw(self, model: str):
        return None

    def remove_entity(self, name: str) -> bool:
        return False

    def stop_motors(self, model: str, motors: int = 4, repeat_s: float = 1.0) -> None:
        return None

    def server_exit_code(self) -> int | None:
        return None

    def create_entity(self, sdf: str, name: str) -> bool:
        return False

    def apply_force(self, *a, **k) -> None:
        raise NotImplementedError("wind/forces need Gazebo physics")

    def clear_force(self, *a, **k) -> None:
        return None


def sih_env(lat: float, lon: float) -> dict[str, str]:
    """PX4 environment for one SIH instance at (lat, lon).

    px4-rc.simulator copies PX4_HOME_LAT/LON into SIH_LOC_LAT0/LON0, which are INT32
    parameters in degrees x 1e7 (PX4 v1.15): a decimal "23.2451625" would be truncated
    to 23 (= 0.0000023 deg) and every drone would start next to 0,0.
    """
    return {
        "PX4_SIMULATOR": "sihsim",
        "PX4_SYS_AUTOSTART": str(SIH_AIRFRAME),
        "PX4_SIM_MODEL": SIH_MODEL,
        "PX4_HOME_LAT": str(round(lat * 1e7)),
        "PX4_HOME_LON": str(round(lon * 1e7)),
    }
