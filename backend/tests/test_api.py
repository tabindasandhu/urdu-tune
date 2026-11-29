"""End-to-end through the API: create a project, upload a clip, label it, check the dataset."""
import io
import math
import struct
import wave

import pytest
from fastapi.testclient import TestClient

from app.main import app


def wav(seconds=2.0):
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(16000)
        w.writeframes(b"".join(struct.pack("<h", int(8000 * math.sin(i / 20))) for i in range(int(16000 * seconds))))
    return buf.getvalue()


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


def test_health(client):
    assert client.get("/api/health").json() == {"ok": True, "asr": "off", "version": "dev"}


def test_collect_label_dataset_flow(client):
    pid = client.post("/api/projects", json={"name": "COD calls", "use_case": "order confirmation"}).json()["id"]
    r = client.post(f"/api/projects/{pid}/clips", data={"speaker": "Sara"},
                    files={"file": ("a.wav", wav(), "audio/wav")})
    assert r.status_code == 201, r.text
    clip = r.json()
    assert clip["status"] == "needs_review" and clip["duration_s"] == pytest.approx(2.0, abs=0.05)

    r = client.put(f"/api/clips/{clip['id']}", json={"text": "جی ہاں کنفرم کر دیں", "status": "labelled"})
    assert r.status_code == 200
    summary = client.get(f"/api/projects/{pid}/dataset").json()
    assert summary["totals"]["train"]["clips"] == 1      # new speakers start in train
    assert summary["can_export"] is False                 # no test speaker yet, so export is blocked


def test_rejects_too_short_audio(client):
    pid = client.post("/api/projects", json={"name": "Short clips"}).json()["id"]
    r = client.post(f"/api/projects/{pid}/clips", data={"speaker": "Ali"},
                    files={"file": ("b.wav", wav(0.3), "audio/wav")})
    assert r.status_code == 422


def test_remote_inference_used_when_configured(monkeypatch, tmp_path):
    from app import asr

    class Resp:
        def raise_for_status(self): pass
        def json(self): return {"text": "آزمائش"}

    monkeypatch.setattr(asr, "INFERENCE_URL", "http://inference:8000")
    monkeypatch.setattr(asr.httpx, "post", lambda *a, **k: Resp())
    f = tmp_path / "x.wav"; f.write_bytes(wav())
    assert asr.draft(f) == "آزمائش"


def test_inference_failure_keeps_recording(monkeypatch, tmp_path):
    from app import asr

    def boom(*a, **k):
        raise asr.httpx.ConnectError("down")

    monkeypatch.setattr(asr, "INFERENCE_URL", "http://inference:8000")
    monkeypatch.setattr(asr.httpx, "post", boom)
    f = tmp_path / "x.wav"; f.write_bytes(wav())
    assert asr.draft(f) == ""
