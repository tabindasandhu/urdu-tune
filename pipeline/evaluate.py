"""Stage 3 - evaluate: word/character error rate of the base model vs the tuned model
on the held-out test speakers (voices never seen in training). Logged to the same MLflow run."""
import json

import mlflow
import soundfile as sf
import torch
from transformers import WhisperForConditionalGeneration, WhisperProcessor

from common import MODEL_DIR, PROCESSED, REPORTS, params, read_jsonl, score

P = params()
device = "cuda" if torch.cuda.is_available() else "cpu"
test = read_jsonl(PROCESSED / "test.jsonl")
refs = [r["text"] for r in test]


@torch.no_grad()
def transcribe(model_path):
    proc = WhisperProcessor.from_pretrained(model_path)
    model = WhisperForConditionalGeneration.from_pretrained(model_path).to(device).eval()
    out = []
    for i in range(0, len(test), 8):
        audio = [sf.read(r["audio"], dtype="float32")[0] for r in test[i:i + 8]]
        feats = proc.feature_extractor(audio, sampling_rate=16000, return_tensors="pt").input_features.to(device)
        ids = model.generate(feats, language="urdu", task="transcribe", max_new_tokens=128)
        out += proc.batch_decode(ids, skip_special_tokens=True)
    return out


before, after = score(refs, transcribe(P["model"]["base"])), score(refs, transcribe(MODEL_DIR))
metrics = {"base_wer": before["wer"], "base_cer": before["cer"],
           "tuned_wer": after["wer"], "tuned_cer": after["cer"],
           "wer_improvement": round(before["wer"] - after["wer"], 2), "test_clips": len(test)}
REPORTS.mkdir(exist_ok=True)
(REPORTS / "metrics.json").write_text(json.dumps(metrics, indent=2))

run_id = json.loads((MODEL_DIR / "run.json").read_text())["run_id"]
mlflow.set_tracking_uri(P["mlflow"]["tracking_uri"])
with mlflow.start_run(run_id=run_id):
    mlflow.log_metrics(metrics)
    mlflow.log_artifact(str(REPORTS / "metrics.json"))
print(json.dumps(metrics, indent=2))
