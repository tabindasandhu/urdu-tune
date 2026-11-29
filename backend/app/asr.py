"""First-draft transcripts.

Three modes, picked by environment variables:
- INFERENCE_URL set  -> ask the separate inference server (Docker Compose / production)
- ASR_MODEL set      -> load the model inside this process (simple local development)
- ASR_MODEL=none     -> drafting off (small free servers); drafts are made later on a laptop
"""
from pathlib import Path

import httpx

from .config import ASR_MODEL, INFERENCE_API_KEY, INFERENCE_URL

_model = None


def load_model():
    """Load the drafting model once, at startup (only in the in-process mode)."""
    global _model
    if INFERENCE_URL:
        print(f"Drafting via inference server at {INFERENCE_URL}")
        return
    if ASR_MODEL.lower() == "none":
        print("ASR drafting is off (ASR_MODEL=none)")
        return
    from faster_whisper import WhisperModel

    print(f"Loading {ASR_MODEL} ...")
    _model = WhisperModel(ASR_MODEL, device="cpu", compute_type="int8")
    print("ASR ready")


def _remote_draft(path: Path) -> str:
    headers = {"X-API-Key": INFERENCE_API_KEY} if INFERENCE_API_KEY else {}
    try:
        with open(path, "rb") as f:
            r = httpx.post(f"{INFERENCE_URL}/v1/transcribe", files={"file": (path.name, f, "audio/wav")},
                           headers=headers, timeout=60)
        r.raise_for_status()
        return r.json()["text"]
    except (httpx.HTTPError, KeyError) as exc:
        # A failed draft must never lose the recording: save it with an empty draft instead
        print(f"Inference server error, saving without a draft: {exc}")
        return ""


def draft(path) -> str:
    """First-draft transcript. Empty string if drafting is off or the inference server fails."""
    if INFERENCE_URL:
        return _remote_draft(Path(path))
    if _model is None:
        return ""
    segments, _ = _model.transcribe(str(path), language="ur", beam_size=1, vad_filter=True)
    return " ".join(s.text.strip() for s in segments).strip()
