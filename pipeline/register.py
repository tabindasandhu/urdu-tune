"""Stage 4 - register: version the model only if it beat the base model.

- MLflow Model Registry: registers the run's model as a new version, tagged with dataset commit + WER
- Hugging Face Hub: pushes the model (and an int8 copy for CPU serving) to a private repo,
  with a git tag like v3-data-f249a15 so any version can be pulled back exactly
"""
import json
import subprocess

import mlflow
from huggingface_hub import HfApi
from mlflow.tracking import MlflowClient

from common import MODEL_DIR, REPORTS, params

P = params()
metrics = json.loads((REPORTS / "metrics.json").read_text())
run = json.loads((MODEL_DIR / "run.json").read_text())
record = {"promoted": metrics["tuned_wer"] < metrics["base_wer"], **metrics}

if record["promoted"]:
    mlflow.set_tracking_uri(P["mlflow"]["tracking_uri"])
    name = P["mlflow"]["registered_model"]
    mv = mlflow.register_model(f"runs:/{run['run_id']}/model", name)
    client = MlflowClient()
    client.set_model_version_tag(name, mv.version, "dataset_commit", run["dataset_commit"][:7])
    client.set_model_version_tag(name, mv.version, "tuned_wer", str(metrics["tuned_wer"]))

    ct2_dir = MODEL_DIR.parent / "tuned-ct2"
    subprocess.run(["ct2-transformers-converter", "--model", str(MODEL_DIR), "--output_dir", str(ct2_dir),
                    "--quantization", "int8", "--force", "--copy_files", "tokenizer.json",
                    "preprocessor_config.json"], check=True)
    api, repo = HfApi(), P["model"]["output_repo"]
    tag = f"v{mv.version}-data-{run['dataset_commit'][:7]}"
    for folder, repo_id in [(MODEL_DIR, repo), (ct2_dir, repo + "-ct2")]:
        api.create_repo(repo_id, private=True, exist_ok=True)
        api.upload_folder(folder_path=str(folder), repo_id=repo_id, commit_message=f"{tag}: WER {metrics['tuned_wer']}")
        api.create_tag(repo_id, tag=tag, exist_ok=True)
    record.update({"mlflow_model": name, "mlflow_version": mv.version, "hf_repo": repo, "hf_tag": tag})
else:
    print("Not promoted: the tuned model did not beat the base model on the test speakers.")

(REPORTS / "registry.json").write_text(json.dumps(record, indent=2))
print(json.dumps(record, indent=2))
