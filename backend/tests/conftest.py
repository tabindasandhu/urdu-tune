import os
import sys
import tempfile
from pathlib import Path

# Isolated data folder, no model, no login, no backup: the app runs fully offline in CI
os.environ["DATA_DIR"] = tempfile.mkdtemp(prefix="urdu-tune-test-")
os.environ["ASR_MODEL"] = "none"
for var in ("INFERENCE_URL", "ACCESS_CODE", "ADMIN_CODE", "BACKUP_REPO", "STATIC_DIR"):
    os.environ.pop(var, None)
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
