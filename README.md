# Urdu Tune

MLOps platform for Urdu speech recognition: collect and label real Urdu speech, version the data,
fine-tune and register Whisper models, and serve transcriptions from a containerized inference API.

**Live app:** https://urdu-tune.onrender.com (access code required)

![Architecture](docs/architecture.png)

## Services

| Service | Folder | What it does | Port |
|---|---|---|---|
| `web` | `backend/` + `frontend/` | React UI + FastAPI: record, label (model drafts, human corrects), split by speaker, export versioned datasets | 7860 |
| `inference` | `inference/` | FastAPI + faster-whisper (CTranslate2 int8): `POST /v1/transcribe`, `GET /health`, `/v1/model`, `/metrics` | 8000 |
| `mlflow` | (image) | Experiment tracking and model registry used by `pipeline/` | 5000 |

## Run everything locally

```bash
cp backend/.env.example backend/.env    # add HF_TOKEN etc. (never committed)
docker compose up --build
```

Then open http://localhost:7860 (app), http://localhost:8000/docs (inference API), http://localhost:5000 (MLflow).

Try the inference API directly:

```bash
curl -F "file=@clip.wav" http://localhost:8000/v1/transcribe
# {"text": "...", "duration_s": 3.2, "latency_ms": 640, "model": "...", "model_version": "main"}
```

## CI/CD (`.github/workflows/ci-cd.yml`)

1. **Test** in parallel: web API (pytest), inference server (pytest with a stand-in model), frontend (eslint + build).
2. **Build** both Docker images and validate `docker-compose.yml`; on `main`, push to GitHub Container Registry
   (`ghcr.io/tabindasandhu/urdu-tune-web`, `-inference`) tagged `latest` and with the commit SHA.
3. **Deploy** on `main` only: call the Render deploy hook, then poll the live `/api/health` until it reports
   the new commit (fails after 15 minutes).

Repository secret needed: `RENDER_DEPLOY_HOOK` (Render → service → Settings → Deploy Hook). Render's own
auto-deploy is turned off, so only code that passed CI reaches production.

## Production notes

- The free Render instance has 512 MB RAM, so the web container runs without a model (`ASR_MODEL=none`) and
  drafts are generated offline (`backend/pull_online.py`). With Docker Compose, or any VM with about 2 GB RAM,
  the web container calls the inference container instead (`INFERENCE_URL`).
- Recordings and the database are backed up every 2 minutes to a private Hugging Face dataset and restored on
  start, because the free instance's disk is wiped on restart.
- ML pipeline (Phase 1): see `pipeline/README.md` (DVC stages, MLflow tracking, model registry).
