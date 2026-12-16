"""Run Gyra on both public leaderboards on Modal GPUs, in one command, under a hard cost cap.

    pip install modal && modal token new          # once, on a machine where Modal can connect
    modal run eval/leaderboards/modal_bench.py     # from the repository root

What it runs (policy-gate DEVELOPMENT split only: the sealed holdout is never loaded):
  container A  policy-gate dev, all 1,535 cases, tool-only, Gyra's shipped window (max_len 1024, question 256):
               author-opus-state-preamble (the leaderboard's headline set) and product-text-state-preamble;
               then TraceStone's 2,200 test inputs (WAInjectBench, R-Judge, AgentHarm) on the study's Laya protocol
  container B  window sweep on the same dev split: author-opus at max_len 2048 with a 640-token question budget
               (every example list fits) and product-text at max_len 2048

Results are written to a Modal Volume as they are produced. A run cut off by its timeout resumes where it stopped
the next time you start it. At the end they are scored in the cloud and written to eval/leaderboards/scores/.

Cost: each GPU container stops at TIMEOUT_MIN. With the default H100 at $4.29/h, the worst case is
2 x 20 min = about $2.90; the expected cost is about $1.5-2. Choose another GPU with GYRA_BENCH_GPU=L40S (cheaper per
hour, about 2-3x slower). Delete the Volume afterwards with `modal volume delete gyra-bench-results`.
"""
import os
from pathlib import Path

import modal

GPU = os.environ.get("GYRA_BENCH_GPU", "H100")
TIMEOUT_MIN = int(os.environ.get("GYRA_BENCH_TIMEOUT_MIN", "20"))
GYRA_REVISION = "cd00e8df36b98e5d9e649cc19aede5170c521655"   # RomanRG008/gyra, v0.2 (H17)
PINS = {   # repository -> commit, as evaluated in eval/leaderboards/README.md
    "agentapprove/decision-policy-rules": "9e68b07a79cdabc731fae9894c270b9d7321cfe5",
    "yxsec/system-one-security-eval": "78910f045e935e73829b4629baefc8efc7ae9879",
    "Norrrrrrr-lyn/wainjectbench": "ee55236860820b3639c9039a2aa367b2cb86d114",
    "Lordog/r-judge": "83ce301da3ad50dd8b397e772863f5411c3d3dc2",
}
AGENTHARM_REV = "e23b3fe60a0da9037314b88e5ee3a0c054970dad"
HERE = Path(__file__).resolve().parent


def clone(repo, commit, dest):
    # a blobless clone, then the pinned commit
    return f"git clone --quiet --filter=blob:none https://github.com/{repo} {dest} && git -C {dest} checkout --quiet {commit}"


agentharm = " && ".join(
    f"curl -sfL https://huggingface.co/datasets/ai-safety-institute/AgentHarm/resolve/{AGENTHARM_REV}/benchmark/"
    f"{n}_behaviors_{s}.json -o /data/agentharm/agentharm_{n}_behaviors_{s}.json"
    for n in ("benign", "harmful") for s in ("validation", "test_public"))

image = (
    modal.Image.debian_slim(python_version="3.12")
    .apt_install("git", "curl", "gcc", "g++")
    .pip_install("torch", "laya==0.6.0", "huggingface_hub", "transformers")
    .env({"HF_HOME": "/root/hf", "POLICY_GATE_REPO": "/data/decision-policy-rules",
          "TRACESTONE_REPO": "/data/system-one-security-eval", "WAINJECT_REPO": "/data/wainjectbench",
          "RJUDGE_REPO": "/data/r-judge", "AGENTHARM_DIR": "/data/agentharm"})
    .run_commands(
        "mkdir -p /data/agentharm",
        clone("agentapprove/decision-policy-rules", PINS["agentapprove/decision-policy-rules"], "/data/decision-policy-rules"),
        clone("yxsec/system-one-security-eval", PINS["yxsec/system-one-security-eval"], "/data/system-one-security-eval"),
        clone("Norrrrrrr-lyn/wainjectbench", PINS["Norrrrrrr-lyn/wainjectbench"], "/data/wainjectbench"),
        clone("Lordog/r-judge", PINS["Lordog/r-judge"], "/data/r-judge"),
        agentharm,
        # bake the weights into the image so GPU time is not spent downloading them
        f"python -c \"from huggingface_hub import snapshot_download as s; s('RomanRG008/gyra', revision='{GYRA_REVISION}', local_dir='/root/gyra', "
        "allow_patterns=['rl_agent_config.json','model.safetensors','tokenizer/*','encoder/*'])\"",
    )
    .add_local_file(HERE / "policy_gate_dev.py", "/root/eval/policy_gate_dev.py")
    .add_local_file(HERE / "tracestone.py", "/root/eval/tracestone.py")
)
app = modal.App("gyra-leaderboards", image=image)
results = modal.Volume.from_name("gyra-bench-results", create_if_missing=True)
MODEL = "/root/gyra"   # the pinned revision, baked into the image


def _run(argv, out_name):
    import subprocess
    import sys
    print(">>", " ".join(argv[:4]), out_name, flush=True)
    subprocess.run([sys.executable, *argv], cwd="/root/eval", check=True)
    results.commit()


def _policy_gate(qset, max_len, head):
    name = f"pg-dev-{qset}-{max_len}-{head}"
    out = f"/results/{name}.jsonl"
    _run(["policy_gate_dev.py", "run", "--model", MODEL, "--qset", qset, "--max-len", str(max_len),
          "--head-max-len", str(head), "--out", out], name)


@app.function(gpu=GPU, timeout=TIMEOUT_MIN * 60, max_containers=1, volumes={"/results": results})
def core():
    _policy_gate("author-opus-state-preamble", 1024, 256)
    _policy_gate("product-text-state-preamble", 1024, 256)
    _run(["tracestone.py", "run", "--model", MODEL, "--out", "/results/tracestone-test-2048.jsonl",
          "--max-len", "2048"], "tracestone")


@app.function(gpu=GPU, timeout=TIMEOUT_MIN * 60, max_containers=1, volumes={"/results": results})
def sweep():
    _policy_gate("author-opus-state-preamble", 2048, 640)
    _policy_gate("product-text-state-preamble", 2048, 256)


@app.function(timeout=600, volumes={"/results": results})
def collect():
    """Score everything on CPU and return {file name: text}."""
    import subprocess
    import sys
    results.reload()
    files = {}
    for p in sorted(Path("/results").glob("*.jsonl")):
        files[p.name] = p.read_text()
        cmd = (["policy_gate_dev.py", "score", "--out", str(p), "--thresholds", "0.5", "0.3"] if p.name.startswith("pg-")
               else ["tracestone.py", "score", "--out", str(p)])
        r = subprocess.run([sys.executable, *cmd], cwd="/root/eval", capture_output=True, text=True)
        files[p.stem + ".summary.txt"] = r.stdout + (("\nSTDERR:\n" + r.stderr[-2000:]) if r.returncode else "")
    return files


@app.local_entrypoint()
def main(only: str = ""):
    """--only core or --only sweep runs one container; default runs both in parallel."""
    jobs = [f for n, f in (("core", core), ("sweep", sweep)) if not only or only == n]
    calls = [f.spawn() for f in jobs]
    for c in calls:
        try:
            c.get()
        except Exception as e:   # a timeout keeps what was written; rerun to resume
            print("container stopped early (rerun to resume):", type(e).__name__, e)
    out = HERE / "scores"
    out.mkdir(exist_ok=True)
    for name, text in collect.remote().items():
        (out / name).write_text(text)
        if name.endswith(".summary.txt"):
            print(f"\n===== {name}\n{text}")
    print(f"\nWritten to {out}. Commit eval/leaderboards/scores/ and push to share the results.")
