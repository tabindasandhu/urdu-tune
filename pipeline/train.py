"""Stage 2 - train: fine-tune Whisper on the prepared data and log the run to MLflow.

Logged: every hyperparameter, the dataset commit, loss per epoch, and the trained model files.
"""
import json
import random

import mlflow
import numpy as np
import soundfile as sf
import torch
from torch.utils.data import DataLoader
from transformers import WhisperForConditionalGeneration, WhisperProcessor, get_linear_schedule_with_warmup

from common import MODEL_DIR, PROCESSED, params, read_jsonl

P = params()
cfg, base = P["train"], P["model"]["base"]
random.seed(cfg["seed"]); np.random.seed(cfg["seed"]); torch.manual_seed(cfg["seed"])
device = "cuda" if torch.cuda.is_available() else "cpu"

processor = WhisperProcessor.from_pretrained(base)
processor.tokenizer.set_prefix_tokens(language="urdu", task="transcribe")
model = WhisperForConditionalGeneration.from_pretrained(base).to(device)
model.generation_config.language, model.generation_config.task = "urdu", "transcribe"
model.generation_config.forced_decoder_ids = None
if cfg["freeze_encoder"]:
    model.model.encoder.requires_grad_(False)         # small data: only retrain the "writer" (decoder)
model.config.apply_spec_augment, model.config.mask_time_prob = True, cfg["mask_time_prob"]

train_rows = read_jsonl(PROCESSED / "train.jsonl")
start_id = model.config.decoder_start_token_id


def collate(rows):
    audio = [sf.read(r["audio"], dtype="float32")[0] for r in rows]
    feats = processor.feature_extractor(audio, sampling_rate=16000, return_tensors="pt").input_features
    lab = processor.tokenizer([r["text"] for r in rows], padding=True, return_tensors="pt")
    ids = lab.input_ids.masked_fill(lab.attention_mask == 0, -100)
    if (ids[:, 0] == start_id).all():
        ids = ids[:, 1:]
    return feats, ids


loader = DataLoader(train_rows, batch_size=cfg["batch_size"], shuffle=True, collate_fn=collate)
trainable = [p for p in model.parameters() if p.requires_grad]
optim = torch.optim.AdamW(trainable, lr=cfg["learning_rate"], weight_decay=0.01)
steps = cfg["epochs"] * len(loader)
sched = get_linear_schedule_with_warmup(optim, int(0.1 * steps), steps)
use_amp = device == "cuda"
scaler = torch.amp.GradScaler("cuda", enabled=use_amp)
meta = json.loads((PROCESSED / "meta.json").read_text(encoding="utf-8"))

mlflow.set_tracking_uri(P["mlflow"]["tracking_uri"])
mlflow.set_experiment(P["mlflow"]["experiment"])
with mlflow.start_run() as run:
    mlflow.log_params({**cfg, "base_model": base, "dataset": meta["dataset"],
                       "dataset_commit": meta["commit"][:7],
                       "train_clips": meta["splits"]["train"]["clips"],
                       "train_minutes": meta["splits"]["train"]["minutes"]})
    for epoch in range(1, cfg["epochs"] + 1):
        model.train(); total = 0.0
        for feats, ids in loader:
            with torch.autocast(device, dtype=torch.float16, enabled=use_amp):
                loss = model(input_features=feats.to(device), labels=ids.to(device)).loss
            optim.zero_grad()
            scaler.scale(loss).backward()
            scaler.unscale_(optim)
            torch.nn.utils.clip_grad_norm_(trainable, 1.0)
            scaler.step(optim); scaler.update(); sched.step()
            total += loss.item()
        mlflow.log_metric("train_loss", total / len(loader), step=epoch)
        print(f"epoch {epoch}: loss {total / len(loader):.3f}")

    MODEL_DIR.mkdir(parents=True, exist_ok=True)
    model.save_pretrained(MODEL_DIR)
    processor.save_pretrained(MODEL_DIR)
    (MODEL_DIR / "run.json").write_text(json.dumps({"run_id": run.info.run_id, "dataset_commit": meta["commit"]}))
    mlflow.log_artifacts(str(MODEL_DIR), artifact_path="model")
