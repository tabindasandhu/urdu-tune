# Urdu Tune ML pipeline

The app (`backend/`, `frontend/`) collects and labels Urdu speech and exports versioned datasets.
This folder turns one dataset version into a tested, versioned model.

```
prepare  ->  train  ->  evaluate  ->  register
(HF dataset @ commit)  (MLflow run)  (base vs tuned WER)  (MLflow registry + HF tag)
```

| Stage | What it does |
|---|---|
| `prepare.py` | Downloads the dataset at an exact commit, normalises Urdu text, checks 16 kHz audio and speaker leakage, writes `data/processed/` + `meta.json` |
| `train.py` | Fine-tunes Whisper (frozen encoder, SpecAugment, fixed seed); logs params, dataset commit and loss to MLflow |
| `evaluate.py` | WER/CER of base vs tuned model on held-out speakers; logs to the same MLflow run |
| `register.py` | Only if it improved: registers a new MLflow model version with tags, pushes model + int8 copy to Hugging Face with a version tag |

## Run

```bash
pip install -r pipeline/requirements.txt
huggingface-cli login
dvc init            # once
dvc repro           # runs only the stages whose inputs changed
mlflow ui --backend-store-uri sqlite:///mlflow.db   # browse runs and the model registry
```

Settings live in `params.yaml`. Data versioning: raw datasets are versioned as Hugging Face dataset
commits (each app export = one commit), processed data and models are tracked by DVC.
