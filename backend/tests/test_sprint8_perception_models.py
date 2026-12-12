"""Sprint 8.1 perception runtime + 8.2 model management."""
from __future__ import annotations

import uuid
from pathlib import Path

import numpy as np
import onnx
import pytest
from onnx import TensorProto, helper, numpy_helper

from app.models import AuditLog
from app.services import model_mgmt as mm
from app.services.perception import contract, crop_stress, pipeline, postprocess, providers
from app.services.perception.preprocess import Letterbox, letterbox
from tests.conftest import auth_headers
from tests.s78_support import make_drone

BUNDLED = Path(__file__).resolve().parents[1] / "model_store" / "bundled" / "yolov8n.onnx"
SAMPLE = Path(__file__).resolve().parents[1] / "model_store" / "samples" / "bus.jpg"


# ------------------------------------------------------------------ tiny generated models


def _save(model, path: Path) -> Path:
    model.ir_version = 8
    onnx.save(model, str(path))
    return path


def tiny_classifier(path: Path, n: int = 4, names: list[str] | None = None, opset: int = 13) -> Path:
    """[1,3,32,32] → GlobalAveragePool → Flatten → Gemm → [1,n]."""
    w = numpy_helper.from_array(np.random.default_rng(0).standard_normal((n, 3)).astype(np.float32), "W")
    b = numpy_helper.from_array(np.zeros(n, np.float32), "B")
    g = helper.make_graph(
        [helper.make_node("GlobalAveragePool", ["images"], ["p"]), helper.make_node("Flatten", ["p"], ["f"]),
         helper.make_node("Gemm", ["f", "W", "B"], ["logits"], transB=1)],
        "cls", [helper.make_tensor_value_info("images", TensorProto.FLOAT, [1, 3, 32, 32])],
        [helper.make_tensor_value_info("logits", TensorProto.FLOAT, [1, n])], [w, b])
    m = helper.make_model(g, opset_imports=[helper.make_opsetid("", opset)])
    if names:
        helper.set_model_props(m, {"names": str({i: x for i, x in enumerate(names)})})
    return _save(m, path)


def tiny_detector(path: Path, nc: int = 2, boxes: int = 6) -> Path:
    """[1,3,64,64] → constant-ish [1, 4+nc, boxes] (YOLOv8 layout)."""
    const = np.zeros((1, 4 + nc, boxes), np.float32)
    const[0, :4, 0] = [32, 32, 20, 20]
    const[0, 4, 0] = 0.9
    g = helper.make_graph(
        [helper.make_node("ReduceMean", ["images"], ["m"], keepdims=0), helper.make_node("Mul", ["m", "Z"], ["z"]),
         helper.make_node("Add", ["C", "z"], ["output0"])],
        "det", [helper.make_tensor_value_info("images", TensorProto.FLOAT, [1, 3, 64, 64])],
        [helper.make_tensor_value_info("output0", TensorProto.FLOAT, [1, 4 + nc, boxes])],
        [numpy_helper.from_array(const, "C"), numpy_helper.from_array(np.array(0.0, np.float32), "Z")])
    m = helper.make_model(g, opset_imports=[helper.make_opsetid("", 13)])
    helper.set_model_props(m, {"names": str({0: "person", 1: "car"})})
    return _save(m, path)


# ------------------------------------------------------------------ 8.1 runtime


def test_provider_fallback_is_explicit():
    jet = providers.choose("jetson", available=["CPUExecutionProvider"])
    assert jet.providers == ["CPUExecutionProvider"] and jet.fell_back_to_cpu
    assert jet.skipped == ["TensorrtExecutionProvider", "CUDAExecutionProvider"]
    full = providers.choose("jetson", available=["TensorrtExecutionProvider", "CUDAExecutionProvider", "CPUExecutionProvider"])
    assert full.providers[0] == "TensorrtExecutionProvider" and not full.fell_back_to_cpu
    rpi = providers.choose("rpi4", available=["CPUExecutionProvider"])
    assert rpi.providers == ["CPUExecutionProvider"] and not rpi.fell_back_to_cpu


def test_letterbox_roundtrip():
    frame = np.zeros((360, 640, 3), np.uint8)
    x, lb = letterbox(frame, (640, 640))
    assert x.shape == (1, 3, 640, 640) and x.dtype == np.float32 and 0 <= x.min() and x.max() <= 1
    assert lb.scale == 1.0 and lb.pad_y == 140
    back = lb.to_source(np.array([[100, 240, 200, 340]], np.float32))
    assert back.tolist() == [[100, 100, 200, 200]]


def test_yolov8_decode_maps_classes_and_merges_overlaps():
    labels = ["person", "bicycle", "car", "motorcycle", "airplane", "bus", "train", "truck"]
    out = np.zeros((1, 4 + len(labels), 4), np.float32)
    out[0, :4, 0], out[0, 4 + 0, 0] = [100, 100, 40, 80], 0.9  # person
    out[0, :4, 1], out[0, 4 + 2, 1] = [300, 300, 100, 60], 0.8  # car
    out[0, :4, 2], out[0, 4 + 7, 2] = [302, 301, 100, 60], 0.7  # truck on the same object → merged vehicle
    out[0, :4, 3], out[0, 4 + 4, 3] = [500, 500, 50, 50], 0.95  # airplane: not a mission class
    boxes = postprocess.decode_yolov8(out, labels, Letterbox(1.0, 0, 0, 640, 640), conf_thr=0.25)
    assert [(b.label, b.source_label) for b in boxes] == [("person", "person"), ("vehicle", "car")]
    assert boxes[0].bbox_norm(640, 640) == {"x": 0.125, "y": 0.09375, "w": 0.0625, "h": 0.125}
    assert postprocess.decode_yolov8(out, labels, Letterbox(1.0, 0, 0, 640, 640), conf_thr=0.95) == []  # threshold applies


def test_classifier_softmax_topk():
    top = postprocess.classify(np.array([[0.0, 3.0, 1.0]]), ["a", "b", "c"], top_k=2)
    assert [x[0] for x in top] == ["b", "c"] and abs(sum(p for _, p in postprocess.classify(np.array([[0.0, 3.0, 1.0]]), ["a", "b", "c"])) - 1) < 1e-9


@pytest.mark.skipif(not BUNDLED.exists(), reason="bundled yolov8n.onnx not present")
def test_bundled_yolov8n_contract_load_and_benchmark():
    c = contract.inspect(BUNDLED)
    assert (c.task, c.input_shape, c.output_shape, c.num_classes) == ("detection", [1, 3, 640, 640], [1, 84, 8400], 80)
    p = pipeline.Pipeline(str(BUNDLED), c, confidence=0.35)
    assert p.load_ms < 5000  # spec: model load < 5 s
    b = pipeline.benchmark(p, pipeline.synthetic_frames(2), warmup=1, runs=3)
    assert b["fps"] > 0 and b["providers"][-1] == "CPUExecutionProvider"


@pytest.mark.skipif(not (BUNDLED.exists() and SAMPLE.exists()), reason="bundled model or sample image missing")
def test_bundled_yolov8n_detects_people_and_bus():
    from PIL import Image

    c = contract.inspect(BUNDLED)
    r = pipeline.Pipeline(str(BUNDLED), c, confidence=0.5).run(Image.open(SAMPLE))
    labels = sorted(b.label for b in r.boxes)
    assert labels.count("person") >= 3 and "vehicle" in labels


def test_contract_rejections(tmp_path):
    with pytest.raises(contract.ContractError) as e:
        (tmp_path / "junk.onnx").write_bytes(b"not a model at all" * 10)
        contract.inspect(tmp_path / "junk.onnx")
    assert e.value.reason in ("not_onnx", "checker_failed")
    # external data
    m = onnx.load(str(tiny_classifier(tmp_path / "c.onnx")))
    onnx.save_model(m, str(tmp_path / "ext.onnx"), save_as_external_data=True, all_tensors_to_one_file=True, location="w.bin", size_threshold=0)
    with pytest.raises(contract.ContractError) as e:
        contract.inspect(tmp_path / "ext.onnx")
    assert e.value.reason == "external_data"
    # custom op domain
    g = helper.make_graph([helper.make_node("Evil", ["images"], ["out"], domain="com.evil")], "x",
                          [helper.make_tensor_value_info("images", TensorProto.FLOAT, [1, 3, 8, 8])],
                          [helper.make_tensor_value_info("out", TensorProto.FLOAT, [1, 2])])
    bad = helper.make_model(g, opset_imports=[helper.make_opsetid("", 13), helper.make_opsetid("com.evil", 1)])
    bad.ir_version = 8
    onnx.save(bad, str(tmp_path / "custom.onnx"))
    with pytest.raises(contract.ContractError) as e:
        contract.inspect(tmp_path / "custom.onnx")
    assert e.value.reason == "custom_ops"
    # labels that do not match the output
    with pytest.raises(contract.ContractError) as e:
        contract.inspect(tiny_classifier(tmp_path / "c2.onnx", n=4), labels=["a", "b"])
    assert e.value.reason == "labels"


def test_crop_stress_is_blocked_until_a_compatible_model_exists(tmp_path):
    assert crop_stress.STATUS == "BLOCKED" and not crop_stress.available(None)
    with pytest.raises(crop_stress.CropStressUnavailable):
        crop_stress.classify_tile(None, np.zeros((32, 32, 3), np.uint8))
    path = tiny_classifier(tmp_path / "cs.onnx", n=4, names=list(crop_stress.REQUIRED_LABELS))
    pipe = pipeline.Pipeline(str(path), contract.inspect(path))
    assert crop_stress.available(pipe)  # the interface accepts a conforming model…
    assert len(crop_stress.classify_tile(pipe, np.zeros((32, 32, 3), np.uint8))) == 3  # …but none is shipped


# ------------------------------------------------------------------ 8.2 model management


@pytest.fixture()
def store(tmp_path, monkeypatch):
    monkeypatch.setattr(mm, "store_dir", lambda: tmp_path / "store")
    (tmp_path / "store").mkdir()
    return tmp_path


def sim_frames(_db, _org):
    return [np.full((120, 160, 3), 80, np.uint8)] * 4, "TEST: fixed simulation frames"


def _upload(client, h, path: Path, name="tiny", **form):
    with open(path, "rb") as f:
        return client.post("/models", headers=h, files={"file": (path.name, f, "application/octet-stream")}, data={"name": name, **form})


def test_upload_validate_approve_deploy_lifecycle(client, db, organization, admin_user, store, monkeypatch):
    monkeypatch.setattr(mm, "recorded_sim_frames", sim_frames)
    h = auth_headers(client, admin_user.email)
    r = _upload(client, h, tiny_detector(store / "det.onnx"), confidence_threshold="0.4")
    assert r.status_code == 201, r.text
    m = r.json()
    assert m["status"] == "uploaded" and m["validation"]["structural"]["passed"] and m["labels"] == ["person", "car"]
    stored = list((store / "store").rglob("*.onnx"))
    assert len(stored) == 1 and stored[0].name != "det.onnx"  # server-generated filename
    assert client.post(f"/models/{m['id']}/approve", headers=h).json()["code"] == "NOT_SIM_VALIDATED"  # no skipping simulation
    v = client.post(f"/models/{m['id']}/validate", headers=h).json()
    assert v["status"] == "simulation_validated", v
    sim = v["validation"]["simulation"]
    assert sim["frame_source"].startswith("TEST") and sim["detections_by_label"] == {"person": 4} and "PROVISIONAL" in sim["host_note"]
    sim_drone = make_drone(db, organization, "SIM-A")
    hw_drone = make_drone(db, organization, "HW-1", simulated=False, hardware=True)
    assert client.post(f"/models/{m['id']}/deploy", headers=h, json={"drone_ids": [str(sim_drone.id)]}).json()["code"] == "NOT_APPROVED"
    assert client.post(f"/models/{m['id']}/approve", headers=h).json()["status"] == "ready_for_deployment"
    r = client.post(f"/models/{m['id']}/deploy", headers=h, json={"drone_ids": [str(hw_drone.id)]})
    assert r.status_code == 409 and r.json()["code"] == "HARDWARE_NOT_ALLOWED"  # simulation-first
    d = client.post(f"/models/{m['id']}/deploy", headers=h, json={"drone_ids": [str(sim_drone.id)]}).json()
    assert d["status"] == "deployed" and d["deployment"]["targets"] == [str(sim_drone.id)] and d["deployment"]["hardware_note"] is None
    assert mm.active_model_for(db, sim_drone.id).id == uuid.UUID(m["id"])
    d = client.post(f"/models/{m['id']}/deploy", headers=h, json={"drone_ids": [str(hw_drone.id)], "allow_hardware": True}).json()
    assert "NOT TESTED" in d["deployment"]["hardware_note"]
    f = client.get(f"/models/{m['id']}/file", headers=h)
    assert f.status_code == 200 and f.headers["x-model-sha256"] == m["sha256"]
    assert client.post(f"/models/{m['id']}/disable", headers=h).json()["status"] == "disabled"
    assert mm.active_model_for(db, sim_drone.id) is None
    acts = [a.action for a in db.query(AuditLog).filter(AuditLog.resource_id == m["id"]).order_by(AuditLog.timestamp)]
    for a in ("model_uploaded", "model_simulation_validated", "model_approved", "model_deployed", "model_downloaded", "model_disabled"):
        assert a in acts


def test_upload_rejections(client, db, admin_user, store):
    h = auth_headers(client, admin_user.email)
    (store / "x.txt").write_bytes(b"hello")
    assert _upload(client, h, store / "x.txt").json()["code"] == "BAD_EXTENSION"
    (store / "junk.onnx").write_bytes(b"\x00garbage" * 50)
    r = _upload(client, h, store / "junk.onnx")
    assert r.status_code == 201 and r.json()["status"] == "validation_failed"  # stored for audit, never usable
    assert r.json()["validation"]["structural"]["reason"] in ("not_onnx", "checker_failed")
    assert client.post(f"/models/{r.json()['id']}/validate", headers=h).json()["code"] == "NOT_VALIDATABLE"
    p = tiny_classifier(store / "c.onnx")
    assert _upload(client, h, p, name="c").status_code == 201
    assert _upload(client, h, p, name="c-again").json()["code"] == "DUPLICATE"
    assert _upload(client, h, tiny_classifier(store / "c3.onnx", n=3), name="c", confidence_threshold="1.5").json()["code"] == "BAD_THRESHOLD"


def test_upload_size_limit(client, db, admin_user, store, monkeypatch):
    from app.core.config import get_settings

    monkeypatch.setattr(get_settings(), "MODEL_MAX_UPLOAD_MB", 0)
    r = _upload(client, auth_headers(client, admin_user.email), tiny_classifier(store / "c.onnx"))
    assert r.status_code == 413 and not list((store / "store").rglob("*.onnx"))  # partial file removed


def test_roles_and_threshold(client, db, organization, admin_user, operator_user, observer_user, store):
    ha, ho, hv = (auth_headers(client, u.email) for u in (admin_user, operator_user, observer_user))
    assert _upload(client, ho, tiny_classifier(store / "c.onnx")).status_code == 403  # upload is ADMIN-only
    m = _upload(client, ha, tiny_classifier(store / "c.onnx")).json()
    assert client.patch(f"/models/{m['id']}", headers=ho, json={"confidence_threshold": 0.6}).json()["confidence_threshold"] == 0.6
    assert client.patch(f"/models/{m['id']}", headers=hv, json={"confidence_threshold": 0.5}).status_code == 403
    assert client.patch(f"/models/{m['id']}", headers=ho, json={"confidence_threshold": 0}).status_code == 422
    assert client.get("/models", headers=hv).status_code == 200


def test_models_are_organization_scoped(client, db, admin_user, store):
    from app.models import Organization
    from tests.conftest import _make_user

    m = _upload(client, auth_headers(client, admin_user.email), tiny_classifier(store / "c.onnx")).json()
    other = Organization(name="O", slug=f"o-{uuid.uuid4().hex[:6]}")
    db.add(other)
    db.commit()
    h2 = auth_headers(client, _make_user(db, other, "ADMIN").email)
    assert client.get(f"/models/{m['id']}", headers=h2).status_code == 404
    assert all(x["id"] != m["id"] for x in client.get("/models", headers=h2).json())


def test_validate_without_simulation_recording_is_refused(client, db, admin_user, store, monkeypatch):
    def none(_db, _org):
        raise mm.ModelError("NO_SIM_FRAMES", "No SITL camera recording is available.", 409)

    monkeypatch.setattr(mm, "recorded_sim_frames", none)
    h = auth_headers(client, admin_user.email)
    m = _upload(client, h, tiny_detector(store / "d.onnx")).json()
    r = client.post(f"/models/{m['id']}/validate", headers=h)
    assert r.status_code == 409 and r.json()["code"] == "NO_SIM_FRAMES"
    assert client.get(f"/models/{m['id']}", headers=h).json()["status"] == "uploaded"  # unchanged; no fake evidence


@pytest.mark.skipif(not BUNDLED.exists(), reason="bundled yolov8n.onnx not present")
def test_bundled_model_is_registered_per_org(client, db, admin_user):
    ms = client.get("/models", headers=auth_headers(client, admin_user.email)).json()
    b = [m for m in ms if m["bundled"]]
    assert len(b) == 1 and b[0]["validation"]["structural"]["passed"] and "AGPL" in b[0]["validation"]["license"]
    assert client.delete(f"/models/{b[0]['id']}", headers=auth_headers(client, admin_user.email)).json()["code"] == "BUNDLED"


def test_runtime_info(client, admin_user):
    r = client.get("/models/runtime", headers=auth_headers(client, admin_user.email)).json()
    assert "CPUExecutionProvider" in r["selected"] and r["crop_stress"]["status"] == "BLOCKED"


def test_deployed_model_runs_on_simulated_feed(db, organization, admin_user, store, monkeypatch):
    """Deployment is real: the worker runs the deployed model on a SIMULATED drone's feed and
    the detections arrive through the normal ingest (provider onnx:<name>-v<version>)."""
    from app.models import Detection, VideoSource
    from app.services import perception_worker as pw
    from app.services.mission_control.detections import ingest
    from tests.s78_support import session_factory_for

    monkeypatch.setattr(mm, "recorded_sim_frames", sim_frames)
    path = tiny_detector(store / "det.onnx")
    with open(path, "rb") as f:
        m = mm.upload(db, admin_user, "det.onnx", f, "tiny-det", None, None, 0.4)
    m = mm.approve(db, admin_user, mm.simulate(db, admin_user, m))
    sim = make_drone(db, organization, "SIM-P")
    hw = make_drone(db, organization, "HW-P", simulated=False, hardware=True)
    for d in (sim, hw):
        db.add(VideoSource(organization_id=organization.id, drone_id=d.id, kind="sitl_camera", label="cam", path=f"p{uuid.uuid4().hex[:8]}/hi"))
    db.commit()
    mm.deploy(db, admin_user, m, [sim.id, hw.id], allow_hardware=True)


    def frames(_path, _fps, stop):
        for _ in range(3):
            yield np.full((360, 640, 3), 90, np.uint8)
        stop.set()

    worker = pw.PerceptionWorker(session_factory_for(db), lambda ev: ingest(db, ev), frames=frames)
    want = worker.desired()
    assert [a.drone_id for a in want] == [str(sim.id)]  # hardware never runs on the server
    a = next(iter(want))
    worker._run(a, __import__("threading").Event())
    rows = db.query(Detection).filter(Detection.drone_id == sim.id).all()
    assert len(rows) == 1  # 3 frames, same label within 1 s → rate-limited to one event
    assert rows[0].provider == "onnx:tiny-det-v1" and rows[0].label == "person" and rows[0].thumbnail is not None
    assert worker.stats[str(sim.id)]["frames"] == 3
