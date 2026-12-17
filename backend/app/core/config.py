"""Application configuration loaded from environment variables (.env)."""
from functools import lru_cache

from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Sprint 10 hardening: published development secrets. A production deployment that
# still uses one of them would accept tokens anyone can forge, so it refuses to start.
DEV_SECRETS = {
    "JWT_SECRET": "dev-secret-change-me-in-production",
    "SIGNED_URL_SECRET": "dev-signed-url-secret-change-me",
    "MINIO_SECRET_KEY": "dmx-storage-dev-secret",
}


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    APP_NAME: str = "Drone MatrX API"
    ENVIRONMENT: str = "development"
    API_V1_PREFIX: str = ""

    DATABASE_URL: str = (
        "postgresql+psycopg2://dronematrx:dronematrx@localhost:5433/dronematrx"
    )

    JWT_SECRET: str = "dev-secret-change-me-in-production"
    JWT_ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 60
    REFRESH_TOKEN_EXPIRE_MINUTES: int = 60 * 24 * 7

    CORS_ORIGINS: list[str] = [
        "http://localhost:5173",
        "http://127.0.0.1:5173",
    ]

    # When true, the backend runs an in-process simulated telemetry generator
    # and broadcasts updates over the /ws/telemetry websocket. This is the
    # local/offline-first development mode. Disable once a real telemetry
    # provider (MAVLink/MAVSDK/NATS) is wired up via TELEMETRY_PROVIDER.
    TELEMETRY_SIMULATOR_ENABLED: bool = True
    TELEMETRY_PROVIDER: str = "simulator"  # simulator | mavlink | nats (future)
    TELEMETRY_TICK_SECONDS: float = 1.0

    # Sprint 4: NATS JetStream message bus (drone telemetry/state/alert/command).
    # Credentials, if any, belong in the URL via .env -- never in code.
    NATS_ENABLED: bool = True
    NATS_URL: str = "nats://localhost:4222"
    NATS_STREAM: str = "DRONES"
    NATS_SUBJECT_PREFIX: str = ""  # tests use an isolated prefix + stream
    # Suffix for this backend's durable consumers (e.g. "stress"), so a second backend on the
    # same stream gets every message instead of sharing a queue group with the first.
    NATS_CONSUMER_TAG: str = ""
    NATS_MAX_AGE_HOURS: float = 24.0  # JetStream retention = replay window
    NATS_CONNECT_TIMEOUT_S: float = 2.0
    NATS_MONITOR_URL: str = "http://localhost:8222"

    # Sprint 4: ORCA collision avoidance (10 Hz) + communication manager (2 Hz).
    ORCA_ENABLED: bool = True
    ORCA_RATE_HZ: float = 10.0
    COMMS_POLL_HZ: float = 2.0

    # Mission planning (Sprint 3)
    CBBA_TIME_LIMIT_SECONDS: float = 5.0  # hard cap; acceptance target is < 2 s for 8 drones
    MISSION_TELEMETRY_MAX_AGE_SECONDS: float = 120.0  # ARMED -> ACTIVE requires fresher telemetry

    # Sprint 5: Gazebo + PX4 SITL simulation (docker-compose.sim.yml).
    SIMHOST_URL: str = "http://localhost:8100"
    SIM_WORKSPACE_DIR: str = "sim_workspace"  # host path (relative to backend/), bind-mounted into simhost
    SIM_WORKSPACE_URI: str = "/workspace"  # the same directory as the simulator sees it
    SIM_DEM_CACHE_DIR: str = "sim_cache/dem"
    SIM_DEM_SOURCE: str = "terrarium"  # terrarium | flat
    SIM_ALLOW_FLAT_FALLBACK: bool = True  # labelled fallback when no DEM data can be fetched
    SIM_COMM_LOSS_S: float = 3.0  # telemetry silence that marks a simulated drone comm_lost

    # Sprint 6: mission control.
    MC_TELEMETRY_STALE_S: float = 5.0  # no telemetry for this long -> STALE (not connected)
    MC_TELEMETRY_OFFLINE_S: float = 60.0  # ... and for this long -> OFFLINE
    MC_PREARM_MIN_BATTERY_PCT: float = 30.0
    MC_COMMAND_CONFIRM_TIMEOUT_S: float = 20.0  # telemetry must show the commanded state within this time
    MC_BENCH_LAT: float = 23.2400  # SITL bench site (open ground, Gandhinagar; same area as the demo fleet)
    MC_BENCH_LON: float = 72.6500
    # Flight-controller discovery scope. SITL: bench sessions on SIMHOST_URL.
    # Hardware: explicit allow-list only ("udp:192.168.1.10:14550,serial:/dev/ttyACM0"); never scanned.
    FC_HARDWARE_ENDPOINTS: str = ""
    # Media relay (MediaMTX, docker-compose.sim.yml). Backend-only credentials.
    MEDIAMTX_WHEP_URL: str = "http://127.0.0.1:8889"
    MEDIAMTX_API_URL: str = "http://127.0.0.1:9997"
    MEDIAMTX_PLAYBACK_URL: str = "http://127.0.0.1:9996"
    MEDIAMTX_RTSP_URL: str = "rtsp://127.0.0.1:8554"  # read side for backend ONNX inference on simulation feeds
    MEDIAMTX_USER: str = "dmx-backend"
    MEDIAMTX_PASS: str = "dmx-backend-dev"
    # Admin-only deterministic detection fixtures (labelled TEST FIXTURE). Off in production.
    DETECTION_TEST_FIXTURES: bool = True
    # Real aircraft: the hardware bridge (hwbridge/, ArduPilot over MAVLink) on the ops laptop.
    HWBRIDGE_URL: str = "http://127.0.0.1:8110"
    # Leave empty: the bridge writes its token to hwbridge/.bridge_token and the backend reads it there.
    HWBRIDGE_TOKEN: str = ""
    HWBRIDGE_TOKEN_FILE: str = ""  # default: <repo>/hwbridge/.bridge_token
    HW_PREARM_MIN_BATTERY_PCT: float = 50.0  # real batteries: stricter than the simulator
    HW_FLIGHT_PERMISSION_MAX_MIN: int = 30  # a human flight permission lasts at most this long

    # Sprint 7: object storage for reports / exports. Credentials stay server-side.
    STORAGE_BACKEND: str = "minio"  # minio | local
    MINIO_ENDPOINT: str = "127.0.0.1:9000"
    MINIO_ACCESS_KEY: str = "dmx-storage"
    MINIO_SECRET_KEY: str = "dmx-storage-dev-secret"
    MINIO_BUCKET: str = "dronematrx"
    MINIO_SECURE: bool = False
    LOCAL_STORAGE_DIR: str = "storage_local"  # relative to backend/ when STORAGE_BACKEND=local
    # Backend-signed download links (HMAC-SHA256). Change the secret in production.
    SIGNED_URL_SECRET: str = "dev-signed-url-secret-change-me"
    SIGNED_URL_TTL_S: int = 7 * 24 * 3600
    PUBLIC_API_BASE: str = "http://127.0.0.1:8000"  # base the signed links are built on
    EXPORT_WORK_DIR: str = ""  # temp dir for ffmpeg work; default: system temp
    CLIP_MAX_DURATION_S: float = 600.0
    REPORT_JOB_WORKERS: int = 2

    # Sprint 8: perception models (stored outside any web-served directory).
    MODEL_STORE_DIR: str = "model_store"  # relative to backend/
    MODEL_MAX_UPLOAD_MB: int = 200
    PERCEPTION_WORKER_ENABLED: bool = True  # run deployed ONNX models on simulated drones' camera feeds
    PERCEPTION_FPS: float = 2.0
    # Sprint 8: runtime geofence enforcement.
    GEOFENCE_MONITOR_ENABLED: bool = True
    SYSTEM_HEALTH_MONITOR_ENABLED: bool = True
    TELEMETRY_BATCH_MS: float = 100.0  # WebSocket telemetry batching window per organization (0 = one message per sample)
    TELEMETRY_BATCH_MAX: int = 5000  # per-organization buffer bound (oldest dropped and counted on overflow)  # 30 s probes of every service; transitions notify operators
    GEOFENCE_CHECK_HZ: float = 1.0
    GEOFENCE_GRACE_S: float = 5.0
    GEOFENCE_TELEMETRY_MAX_AGE_S: float = 3.0  # older position -> no automated command
    GEOFENCE_AUTO_RTH_SIM: bool = True
    # Real aircraft: alert only unless this is explicitly enabled (separately authorised operation).
    GEOFENCE_AUTO_RTH_HARDWARE: bool = False
    GEOFENCE_MAX_ALT_M: float = 120.0  # regulatory ceiling applied everywhere (AGL, metres)

    # Sprint 11: public API (/api/v1). Requests per minute; counters live in this process.
    PUBLIC_API_RATE_PER_MIN: int = 120  # per API key / signed-in user (a key can have its own limit)
    PUBLIC_API_ORG_RATE_PER_MIN: int = 600  # all credentials of one organization together
    PUBLIC_API_SENSITIVE_PER_MIN: int = 20  # mission control, report generation, key management
    PUBLIC_API_AUTH_FAILURES_PER_MIN: int = 30  # refused credentials per client address
    API_KEY_MAX_PER_ORG: int = 50  # active keys
    # Public WebSocket (/api/v1/stream).
    STREAM_PING_INTERVAL_S: float = 20.0
    STREAM_IDLE_TIMEOUT_S: float = 45.0  # no message from the client (a pong is enough) -> closed with 4408
    STREAM_AUTH_TIMEOUT_S: float = 5.0
    STREAM_MAX_CONNECTIONS_PER_CREDENTIAL: int = 10
    STREAM_MAX_CONNECTIONS_PER_ORG: int = 100
    STREAM_MAX_SUBSCRIPTIONS: int = 50
    STREAM_QUEUE_MAX: int = 1000  # messages waiting for one slow client

    @model_validator(mode="after")
    def _no_dev_secrets_in_production(self) -> "Settings":
        if self.ENVIRONMENT.strip().lower() in ("production", "prod"):
            weak = [k for k, v in DEV_SECRETS.items() if getattr(self, k) == v]
            if len(self.JWT_SECRET) < 32 and "JWT_SECRET" not in weak:
                weak.append("JWT_SECRET (shorter than 32 characters)")
            if weak:
                raise ValueError(f"ENVIRONMENT=production but these settings use development values: {', '.join(weak)}")
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
