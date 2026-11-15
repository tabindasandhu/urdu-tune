"""Stage 1 - prepare: download one exact dataset version and turn it into clean, model-ready files.

Raw data   = the versioned Hugging Face export (audio + metadata.csv), pinned by commit SHA.
Processed  = data/processed/{train,test}.jsonl with normalised text, plus data/processed/meta.json
             recording which dataset commit produced it (so every model links back to its data).
"""
import json

import pandas as pd
import soundfile as sf
from huggingface_hub import HfApi, snapshot_download

from common import PROCESSED, normalize, params

p = params()["data"]
info = HfApi().dataset_info(p["hf_dataset"], revision=p["revision"])
raw = snapshot_download(p["hf_dataset"], repo_type="dataset", revision=info.sha)

PROCESSED.mkdir(parents=True, exist_ok=True)
meta = {"dataset": p["hf_dataset"], "commit": info.sha, "splits": {}}
for split in ("train", "test"):
    df = pd.read_csv(f"{raw}/{split}/metadata.csv")
    rows, seconds = [], 0.0
    for r in df.itertuples():
        path = f"{raw}/{split}/{r.file_name}"
        audio_info = sf.info(path)
        if audio_info.samplerate != 16000:
            raise ValueError(f"{r.file_name}: expected 16 kHz, got {audio_info.samplerate}")
        text = normalize(r.transcription)
        if not text:
            continue                                   # drop clips with an empty label
        seconds += audio_info.duration
        rows.append({"audio": path, "text": text, "speaker": r.speaker})
    with open(PROCESSED / f"{split}.jsonl", "w", encoding="utf-8") as f:
        f.writelines(json.dumps(row, ensure_ascii=False) + "\n" for row in rows)
    meta["splits"][split] = {"clips": len(rows), "minutes": round(seconds / 60, 2),
                             "speakers": sorted({row["speaker"] for row in rows})}

overlap = set(meta["splits"]["train"]["speakers"]) & set(meta["splits"]["test"]["speakers"])
if overlap:
    raise ValueError(f"Speaker leakage: {overlap} in both train and test")
(PROCESSED / "meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
print(json.dumps(meta, indent=2))
