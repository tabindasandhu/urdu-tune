"""Urdu Tune pipeline for the Kubeflow monitoring lab.

Two steps, mirroring the real Urdu Tune training pipeline:
  1. extract_features      - turns audio into log-mel spectrograms (the input format Whisper uses).
                             CPU-heavy, so it shows up clearly on the Grafana CPU panel.
  2. check_speaker_leakage - the data-quality gate: training must never contain a test speaker.
                             With inject_leakage=True it finds a leaked speaker and fails on purpose,
                             which is what fires the KubeflowPipelineStepFailed alert.

Usage (lab.sh calls these):
  python urdu_tune_pipeline.py compile
  python urdu_tune_pipeline.py run --burn-seconds 180                   # healthy run
  python urdu_tune_pipeline.py run --burn-seconds 30 --inject-leakage   # failing run
"""
import argparse
import sys

from kfp import compiler, dsl

PIPELINE_NAME = "urdu-tune-features"
PACKAGE = "urdu_tune_pipeline.yaml"


@dsl.component(base_image="python:3.11-slim", packages_to_install=["numpy==2.1.3"])
def extract_features(seconds: int) -> str:
    """Compute 80-band log-mel spectrograms (25 ms windows, 10 ms hop, 16 kHz) on synthetic
    5-second clips, over and over for `seconds` seconds."""
    import time

    import numpy as np

    sr, n_fft, hop, n_mels = 16000, 512, 160, 80

    # Mel filterbank: maps 257 FFT bins onto 80 perceptual (mel) bands
    def hz_to_mel(f):
        return 2595 * np.log10(1 + f / 700)

    def mel_to_hz(m):
        return 700 * (10 ** (m / 2595) - 1)

    mel_points = mel_to_hz(np.linspace(hz_to_mel(0), hz_to_mel(sr / 2), n_mels + 2))
    bins = np.floor((n_fft + 1) * mel_points / sr).astype(int)
    fbank = np.zeros((n_mels, n_fft // 2 + 1))
    for m in range(1, n_mels + 1):
        left, centre, right = bins[m - 1], bins[m], bins[m + 1]
        fbank[m - 1, left:centre] = (np.arange(left, centre) - left) / max(centre - left, 1)
        fbank[m - 1, centre:right] = (right - np.arange(centre, right)) / max(right - centre, 1)

    rng = np.random.default_rng(0)
    t = np.arange(5 * sr) / sr
    window = np.hanning(400)
    end, clips = time.time() + seconds, 0
    while time.time() < end:
        # A synthetic "voice": a few harmonics of a pitch between 100 and 250 Hz, plus noise
        pitch = rng.uniform(100, 250)
        audio = sum(np.sin(2 * np.pi * pitch * k * t) / k for k in range(1, 6))
        audio = audio + 0.05 * rng.standard_normal(t.size)
        frames = np.lib.stride_tricks.sliding_window_view(audio, 400)[::hop] * window
        power = np.abs(np.fft.rfft(frames, n=n_fft)) ** 2
        log_mel = np.log(power @ fbank.T + 1e-10)        # shape: (frames, 80)
        clips += 1

    msg = f"extracted log-mel features for {clips} clips ({log_mel.shape[0]} frames x {n_mels} bands each)"
    print(msg)
    return msg


@dsl.component(base_image="python:3.11-slim")
def check_speaker_leakage(features_summary: str, inject_leakage: bool) -> str:
    """Fail the pipeline if any speaker appears in both the train and the test split."""
    train = {"Ayesha", "Bilal", "Sara"}
    test = {"Hamza"}
    if inject_leakage:
        test.add("Sara")    # simulate a bad export: Sara's voice in both splits
    print(f"input: {features_summary}")
    leaked = train & test
    if leaked:
        raise RuntimeError(
            f"Speaker leakage: {sorted(leaked)} in both train and test. "
            "Test scores would be inflated, so this dataset version is rejected."
        )
    return f"ok: {len(train)} train speakers, {len(test)} test speakers, no overlap"


@dsl.pipeline(name=PIPELINE_NAME, description="Urdu Tune: feature extraction + data-quality gate")
def urdu_tune_features(burn_seconds: int = 180, inject_leakage: bool = False):
    features = extract_features(seconds=burn_seconds)
    features.set_cpu_limit("1")                  # one core, so the CPU panel peaks near 1.0
    features.set_display_name("extract-features")
    gate = check_speaker_leakage(features_summary=features.output, inject_leakage=inject_leakage)
    gate.set_display_name("check-speaker-leakage")


def run(host: str, burn_seconds: int, inject_leakage: bool, wait: bool) -> int:
    import kfp

    client = kfp.Client(host=host)
    # Upload once (shows under "Pipelines" in the UI); later runs add a new version
    pipeline_id = client.get_pipeline_id(PIPELINE_NAME)
    if pipeline_id is None:
        pipeline_id = client.upload_pipeline(PACKAGE, pipeline_name=PIPELINE_NAME).pipeline_id
        print(f"uploaded pipeline {PIPELINE_NAME} ({pipeline_id})")
    versions = client.list_pipeline_versions(pipeline_id, sort_by="created_at desc").pipeline_versions
    version_id = versions[0].pipeline_version_id

    experiment = client.create_experiment("urdu-tune-monitoring")
    name = f"{'failing' if inject_leakage else 'healthy'}-burn{burn_seconds}s"
    result = client.run_pipeline(
        experiment_id=experiment.experiment_id,
        job_name=name,
        pipeline_id=pipeline_id,
        version_id=version_id,
        params={"burn_seconds": burn_seconds, "inject_leakage": inject_leakage},
        enable_caching=False,   # always really run, so every run creates CPU load to monitor
    )
    print(f"started run {name}: {host}/#/runs/details/{result.run_id}")
    if not wait:
        return 0
    state = wait_for_run(host, result.run_id, timeout=1800)
    print(f"run {name} finished: {state}")
    return 0 if state == "SUCCEEDED" or inject_leakage else 1


def wait_for_run(host: str, run_id: str, timeout: int) -> str:
    """Poll the run until it ends. Survives the port-forward dropping:
    a connection error just means 'try again in 10 s' (lab.sh restarts the forward)."""
    import time
    import kfp

    done = {"SUCCEEDED", "FAILED", "SKIPPED", "CANCELED"}
    deadline = time.time() + timeout
    last, errors = None, 0
    while time.time() < deadline:
        try:
            state = str(kfp.Client(host=host).get_run(run_id).state)
            errors = 0
            if state != last:
                print(f"  run state: {state}", flush=True)
                last = state
            if state in done:
                return state
        except Exception as e:  # connection refused / reset while the forward restarts
            errors += 1
            print(f"  lost connection to KFP ({type(e).__name__}), retrying... [{errors}]", flush=True)
        time.sleep(10)
    return "TIMEOUT"


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("action", choices=["compile", "run"])
    ap.add_argument("--host", default="http://localhost:8080")
    ap.add_argument("--burn-seconds", type=int, default=180)
    ap.add_argument("--inject-leakage", action="store_true")
    ap.add_argument("--no-wait", action="store_true")
    a = ap.parse_args()
    if a.action == "compile":
        compiler.Compiler().compile(urdu_tune_features, PACKAGE)
        print(f"compiled {PACKAGE}")
        sys.exit(0)
    sys.exit(run(a.host, a.burn_seconds, a.inject_leakage, not a.no_wait))
