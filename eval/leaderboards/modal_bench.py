"""Run the full benchmark suite (eval/run_all.py) on a Modal GPU when you have no local GPU.

    pip install modal && modal token new                     # once
    modal run eval/leaderboards/modal_bench.py               # profile quick on an H100
    GYRA_BENCH_PROFILE=full GYRA_BENCH_TIMEOUT_H=4 modal run eval/leaderboards/modal_bench.py

The image bakes the pinned data and weights (eval/fetch_data.py), so GPU time is spent on inference only. Results
go to the Modal Volume "gyra-bench-results" as they are produced. A run stopped by its timeout resumes from there the
next time you start it with the same tag. At the end they are copied to eval/scores/<tag>/ with REPORT.md.

Cost: one GPU container, stopped at GYRA_BENCH_TIMEOUT_H hours (default 2). H100 SXM is $4.29/h on Modal, so the
default cap is about $8.60. Timings per job are written to timing.json, so the next run can be sized from them.

Environment:
    GYRA_BENCH_GPU        Modal GPU type (default H100; L40S is cheaper and about 2-3x slower)
    GYRA_BENCH_PROFILE    quick | full (see eval/run_all.py)
    GYRA_BENCH_TAG        output folder name (default <profile>-modal-<GPU>)
    GYRA_BENCH_TIMEOUT_H  hours before the container is stopped
    GYRA_BENCH_HF_SECRET  name of a Modal secret holding HF_TOKEN (needed only for the gated Prompt Guard 2 reader)
    GYRA_BENCH_ARGS       extra arguments for run_all.py, e.g. "--stages pg ts"
"""
import os
import shlex
from pathlib import Path

import modal

GPU = os.environ.get("GYRA_BENCH_GPU", "H100")
PROFILE = os.environ.get("GYRA_BENCH_PROFILE", "quick")
TAG = os.environ.get("GYRA_BENCH_TAG", f"{PROFILE}-modal-{GPU.lower()}")
TIMEOUT_H = float(os.environ.get("GYRA_BENCH_TIMEOUT_H", "2"))
HF_SECRET = os.environ.get("GYRA_BENCH_HF_SECRET")
EXTRA = shlex.split(os.environ.get("GYRA_BENCH_ARGS", ""))
ROOT = Path(__file__).resolve().parents[2]

image = (
    modal.Image.debian_slim(python_version="3.12")
    .apt_install("git", "curl", "gcc", "g++")
    .pip_install("torch", "laya==0.6.0", "huggingface_hub", "transformers", "pyarrow", "vegaml==0.20.8")
    # data and weights first, from two files only, so code edits do not invalidate this layer
    .add_local_file(ROOT / "eval" / "fetch_data.py", "/opt/fetch/eval/fetch_data.py", copy=True)
    .add_local_file(ROOT / "eval" / "injection_position" / "build_docs.py", "/opt/fetch/eval/injection_position/build_docs.py", copy=True)
    .run_commands("python /opt/fetch/eval/fetch_data.py --data /data")
    .add_local_dir(ROOT, "/root/gyra", ignore=[".git", "eval/.data", "eval/scores", "**/__pycache__", "**/node_modules"])
)
app = modal.App("gyra-bench", image=image)
results = modal.Volume.from_name("gyra-bench-results", create_if_missing=True)
secrets = [modal.Secret.from_name(HF_SECRET)] if HF_SECRET else []


@app.function(gpu=GPU, timeout=int(TIMEOUT_H * 3600), volumes={"/scores": results}, secrets=secrets)
def bench(profile: str, tag: str, extra: list):
    import subprocess
    import threading
    stop = threading.Event()

    def commit_loop():   # keep the Volume current so a timeout loses at most a few minutes
        while not stop.wait(120):
            results.commit()
    threading.Thread(target=commit_loop, daemon=True).start()
    try:
        subprocess.run(["python", "/root/gyra/eval/run_all.py", "--profile", profile, "--tag", tag, "--data", "/data",
                        "--scores", "/scores", *extra], check=False)
    finally:
        stop.set(); results.commit()


@app.function(timeout=900, volumes={"/scores": results})
def collect(tag: str):
    results.reload()
    base = Path("/scores") / tag
    return {str(p.relative_to(base)): p.read_bytes() for p in base.rglob("*") if p.is_file()}


@app.local_entrypoint()
def main():
    print(f"profile {PROFILE}, GPU {GPU}, tag {TAG}, stops after {TIMEOUT_H} h")
    try:
        bench.remote(PROFILE, TAG, EXTRA)
    except Exception as e:   # a timeout keeps what was written; rerun with the same tag to resume
        print("container stopped early (rerun with the same GYRA_BENCH_TAG to resume):", type(e).__name__, e)
    out = ROOT / "eval" / "scores" / TAG
    for rel, data in collect.remote(TAG).items():
        p = out / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
    print(f"\nCopied to {out}. Read {out / 'REPORT.md'}, then commit eval/scores/{TAG} and push.")
