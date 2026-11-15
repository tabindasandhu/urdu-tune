"""Shared helpers: settings, the Urdu text normaliser (same rules as the app), scoring."""
import json
import re
import unicodedata
from pathlib import Path

import jiwer
import yaml

ROOT = Path(__file__).resolve().parent.parent
PROCESSED = ROOT / "data" / "processed"
MODEL_DIR = ROOT / "models" / "tuned"
REPORTS = ROOT / "reports"

DIACRITICS = re.compile(r"[ً-ْٰ]")
PUNCTUATION = re.compile(r"[۔،؟!?.,:;\"'()]")


def params():
    return yaml.safe_load((ROOT / "params.yaml").read_text(encoding="utf-8"))


def normalize(text):
    text = unicodedata.normalize("NFC", str(text))
    text = DIACRITICS.sub("", text)
    text = text.replace("ي", "ی").replace("ك", "ک")
    text = PUNCTUATION.sub(" ", text)
    return " ".join(text.split())


def score(refs, hyps):
    refs = [normalize(t) for t in refs]
    hyps = [normalize(t) or "-" for t in hyps]
    return {"wer": round(100 * jiwer.wer(refs, hyps), 2), "cer": round(100 * jiwer.cer(refs, hyps), 2)}


def read_jsonl(path):
    return [json.loads(line) for line in Path(path).read_text(encoding="utf-8").splitlines() if line]
