"""Urdu Tune inference server: speech in, Urdu text out.

A separate container from the web app, so the model can be scaled, updated or moved to a bigger machine
on its own. The web app calls POST /v1/transcribe to draft transcripts.
"""
import os
import tempfile
import time
from contextlib import asynccontextmanager

from fastapi import FastAPI, File, Header, HTTPException, UploadFile

MODEL_ID = os.getenv("MODEL_ID", "tabindasandhu/whisper-small-urdu-ct2")
MODEL_VERSION = os.getenv("MODEL_VERSION", "main")        # Hugging Face tag/commit, from the model registry
CPU_THREADS = int(os.getenv("CPU_THREADS", "2"))
API_KEY = os.getenv("INFERENCE_API_KEY") or None             # optional shared secret between services
MAX_BYTES = 10 * 1024 * 1024
MAX_SECONDS = 30.0

stats = {"requests": 0, "errors": 0, "total_latency_ms": 0}


def load_model():
    if MODEL_ID.lower() == "none":
        return None
    from faster_whisper import WhisperModel
    return WhisperModel(MODEL_ID, revision=MODEL_VERSION, device="cpu", compute_type="int8",
                        cpu_threads=CPU_THREADS)


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.model = load_model()       # loaded once at start-up, not per request
    yield


app = FastAPI(title="Urdu Tune Inference", version="1.0", lifespan=lifespan)


@app.get("/health")
def health():
    """Liveness + readiness: Docker and the web app wait until the model is loaded."""
    return {"status": "ok", "model_loaded": app.state.model is not None}


@app.get("/v1/model")
def model_info():
    return {"model_id": MODEL_ID, "version": MODEL_VERSION, "compute_type": "int8", "device": "cpu"}


@app.get("/metrics")
def metrics():
    n = stats["requests"]
    return {**stats, "avg_latency_ms": round(stats["total_latency_ms"] / n) if n else 0}


@app.post("/v1/transcribe")
async def transcribe(file: UploadFile = File(...), x_api_key: str | None = Header(default=None)):
    if API_KEY and x_api_key != API_KEY:
        raise HTTPException(401, "Invalid API key")
    model = app.state.model
    if model is None:
        raise HTTPException(503, "No model loaded (MODEL_ID=none)")
    data = await file.read()
    if not data:
        raise HTTPException(422, "Empty file")
    if len(data) > MAX_BYTES:
        raise HTTPException(413, "File larger than 10 MB")

    stats["requests"] += 1
    t0 = time.perf_counter()
    with tempfile.NamedTemporaryFile(suffix=os.path.splitext(file.filename or "")[1] or ".wav") as tmp:
        tmp.write(data)
        tmp.flush()
        try:
            segments, info = model.transcribe(tmp.name, language="ur", beam_size=1, vad_filter=True)
            text = " ".join(s.text.strip() for s in segments).strip()
        except Exception as exc:
            stats["errors"] += 1
            raise HTTPException(422, f"Could not read the audio: {type(exc).__name__}") from exc
    if info.duration > MAX_SECONDS:
        stats["errors"] += 1
        raise HTTPException(422, f"Audio is {info.duration:.1f}s; the limit is {MAX_SECONDS:.0f}s")
    latency = round((time.perf_counter() - t0) * 1000)
    stats["total_latency_ms"] += latency
    return {"text": text, "language": "ur", "duration_s": round(info.duration, 2),
            "latency_ms": latency, "model": MODEL_ID, "model_version": MODEL_VERSION}
