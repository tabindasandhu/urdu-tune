"""Tests the API contract with a stand-in model, so CI doesn't need to download Whisper."""
import io
import math
import os
import struct
import wave

os.environ["MODEL_ID"] = "none"

from fastapi.testclient import TestClient  # noqa: E402

import app as inference  # noqa: E402


class FakeSegment:
    text = " جی ہاں آرڈر کنفرم کر دیں "


class FakeInfo:
    duration = 2.0


class FakeModel:
    def transcribe(self, path, **kwargs):
        assert kwargs["language"] == "ur"
        return iter([FakeSegment()]), FakeInfo()


def wav_bytes(seconds=2.0):
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(16000)
        w.writeframes(b"".join(struct.pack("<h", int(8000 * math.sin(i / 20))) for i in range(int(16000 * seconds))))
    return buf.getvalue()


def client(model):
    c = TestClient(inference.app)
    c.__enter__()
    inference.app.state.model = model
    return c


def test_health_reports_model_state():
    c = client(None)
    assert c.get("/health").json() == {"status": "ok", "model_loaded": False}
    c = client(FakeModel())
    assert c.get("/health").json()["model_loaded"] is True


def test_transcribe_returns_text():
    c = client(FakeModel())
    r = c.post("/v1/transcribe", files={"file": ("a.wav", wav_bytes(), "audio/wav")})
    assert r.status_code == 200
    body = r.json()
    assert body["text"] == "جی ہاں آرڈر کنفرم کر دیں"
    assert body["duration_s"] == 2.0 and body["language"] == "ur"
    assert c.get("/metrics").json()["requests"] >= 1


def test_no_model_gives_503():
    c = client(None)
    r = c.post("/v1/transcribe", files={"file": ("a.wav", wav_bytes(), "audio/wav")})
    assert r.status_code == 503


def test_empty_file_rejected():
    c = client(FakeModel())
    assert c.post("/v1/transcribe", files={"file": ("a.wav", b"", "audio/wav")}).status_code == 422


def test_api_key_enforced(monkeypatch):
    monkeypatch.setattr(inference, "API_KEY", "secret")
    c = client(FakeModel())
    files = {"file": ("a.wav", wav_bytes(), "audio/wav")}
    assert c.post("/v1/transcribe", files=files).status_code == 401
    assert c.post("/v1/transcribe", files=files, headers={"X-API-Key": "secret"}).status_code == 200
