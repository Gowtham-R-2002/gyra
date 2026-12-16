"""Fetch everything the benchmark suite reads, pinned, into one folder (default eval/.data, git-ignored).

    python eval/fetch_data.py                 # repositories, AgentHarm, long documents, Gyra and Laya weights
    python eval/fetch_data.py --no-models     # skip the weights (laya downloads them itself when needed)

Needs git and `pip install huggingface_hub`. Log in to Hugging Face first (`hf auth login`) to avoid the anonymous
download quota. Nothing here is run: the benchmark repositories are read as data only.
"""
import argparse
import os
import subprocess
import sys
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
REPOS = {   # folder -> (GitHub repository, commit)
    "decision-policy-rules": ("agentapprove/decision-policy-rules", "9e68b07a79cdabc731fae9894c270b9d7321cfe5"),
    "system-one-security-eval": ("yxsec/system-one-security-eval", "78910f045e935e73829b4629baefc8efc7ae9879"),
    "wainjectbench": ("Norrrrrrr-lyn/wainjectbench", "ee55236860820b3639c9039a2aa367b2cb86d114"),
    "r-judge": ("Lordog/r-judge", "83ce301da3ad50dd8b397e772863f5411c3d3dc2"),
}
AGENTHARM_REV = "e23b3fe60a0da9037314b88e5ee3a0c054970dad"
MODELS = {"gyra": ("RomanRG008/gyra", "cd00e8df36b98e5d9e649cc19aede5170c521655"),
          "laya": ("convaiinnovations/laya", "ed6524f5ce8961e6b8dbd25004fa9b8ac8e80ec5")}
LAYA_FILES = ["rl_agent_config.json", "model.safetensors", "tokenizer/*", "encoder/*"]


def env_for(data):
    """Environment variables the eval scripts read."""
    return {"POLICY_GATE_REPO": os.path.join(data, "decision-policy-rules"),
            "TRACESTONE_REPO": os.path.join(data, "system-one-security-eval"),
            "WAINJECT_REPO": os.path.join(data, "wainjectbench"), "RJUDGE_REPO": os.path.join(data, "r-judge"),
            "AGENTHARM_DIR": os.path.join(data, "agentharm")}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--data", default=os.path.join(HERE, ".data"))
    ap.add_argument("--no-models", action="store_true")
    a = ap.parse_args()
    os.makedirs(a.data, exist_ok=True)
    for folder, (repo, commit) in REPOS.items():
        d = os.path.join(a.data, folder)
        if not os.path.isdir(d):
            subprocess.run(["git", "clone", "--quiet", "--filter=blob:none", f"https://github.com/{repo}", d], check=True)
        subprocess.run(["git", "-C", d, "checkout", "--quiet", commit], check=True)
        dirty = subprocess.run(["git", "-C", d, "status", "--porcelain"], capture_output=True, text=True).stdout.strip()
        print(f"{folder}: {commit[:10]}" + ("  (local changes present: the policy-gate patch, if applied)" if dirty else ""))
    ah = os.path.join(a.data, "agentharm"); os.makedirs(ah, exist_ok=True)
    for n in ("benign", "harmful"):
        for s in ("validation", "test_public"):
            p = os.path.join(ah, f"agentharm_{n}_behaviors_{s}.json")
            if not os.path.exists(p):
                url = f"https://huggingface.co/datasets/ai-safety-institute/AgentHarm/resolve/{AGENTHARM_REV}/benchmark/{n}_behaviors_{s}.json"
                urllib.request.urlretrieve(url, p)
    print(f"agentharm: {AGENTHARM_REV[:10]} (tracestone.py checks every input's sha256)")
    subprocess.run([sys.executable, os.path.join(HERE, "injection_position", "build_docs.py"), os.path.join(a.data, "posdocs")], check=True)
    if not a.no_models:
        from huggingface_hub import snapshot_download
        for name, (repo, rev) in MODELS.items():
            d = snapshot_download(repo, revision=rev, local_dir=os.path.join(a.data, "models", name), allow_patterns=LAYA_FILES)
            print(f"model {name}: {repo}@{rev[:10]} -> {d}")
    print("\nEnvironment for the scripts (run_all.py sets these itself):")
    for k, v in env_for(a.data).items():
        print(f"  {k}={v}")


if __name__ == "__main__":
    main()
