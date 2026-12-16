"""Run the whole benchmark suite on a local GPU, then write eval/scores/<tag>/REPORT.md.

    python eval/fetch_data.py                       # once
    python eval/run_all.py --profile quick          # about an hour on one modern GPU (estimate; timings are logged)
    python eval/run_all.py --profile full           # adds Laya head-to-head, longer windows, vega-U, Prompt Guard 2
    python eval/run_all.py --stages pg --pg-qsets author-opus-state-preamble --pg-windows 2048/768   # one slice

Every job resumes where it stopped, so Ctrl-C and rerun freely. Stages:
    pg     policy-gate DEVELOPMENT split (all 1,535 cases), the four leaderboard question texts, a window sweep.
           The sealed holdout is never loaded; the official holdout run is eval/leaderboards/run_policy_gate_official.sh.
    ts     TraceStone: 2,200 test inputs (WAInjectBench, R-Judge, AgentHarm) on the study's protocol.
    inj    public injection and over-defense sets (NotInject, safe-guard, jailbreak, Gandalf, deepset, SPML, BIPIA, InjecAgent),
           Gyra against Laya, ProtectAI and (full) Prompt Guard 2 and vega-U on the same texts.
    pos    injections planted at the start, middle and end of long documents, plus security-themed clean documents.
    hook   the hook end to end on 60+ shell commands (risky and benign), interactive and headless.
    own    the repository's own test sets (eval/data, eval/score.py) for Gyra and Laya.
"""
import argparse
import json
import os
import platform
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
from fetch_data import MODELS, env_for  # noqa: E402

QSETS = ["product-v1", "product-text-state-preamble", "author-opus-state-preamble", "author-gpt6-state-preamble"]
PROFILES = {
    "quick": {"pg_models": ["gyra"], "pg_qsets": QSETS, "pg_windows": ["1024/256", "2048/768"], "ts_models": ["gyra"],
              "inj_readers": ["gyra", "gyra:windows", "laya", "protectai"],
              "pos_readers": ["gyra", "gyra:windows", "laya", "protectai", "protectai:windows"],
              "own_models": ["gyra", "laya"]},
    "full": {"pg_models": ["gyra", "laya"], "pg_qsets": QSETS, "pg_windows": ["1024/256", "2048/768", "4096/768", "4096/1024"],
             "ts_models": ["gyra", "laya"],
             "inj_readers": ["gyra", "gyra:windows", "gyra:full", "laya", "laya:windows", "protectai", "protectai:windows",
                             "promptguard2", "vega"],
             "pos_readers": ["gyra", "gyra:windows", "gyra:full", "laya", "laya:windows", "protectai", "protectai:windows",
                             "promptguard2:windows", "vega"],
             "own_models": ["gyra", "laya"]},
}
# Laya's own window is used for its pg runs: the sweep is a Gyra question.
LAYA_PG_WINDOWS = ["1024/256"]


def sh(cmd, env, log, cwd=None):
    print("\n>> " + " ".join(cmd), flush=True)
    t = time.time()
    with open(log, "a") as f:
        f.write(f"\n>> {' '.join(cmd)}\n"); f.flush()
        p = subprocess.Popen(cmd, env=env, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        for line in p.stdout:
            if "warn" not in line.lower() and "Loading weights" not in line:
                sys.stdout.write(line)
            f.write(line)
        p.wait()
    if p.returncode:
        print(f"!! exit {p.returncode} (see {log}); continuing with the next job", flush=True)
    return round(time.time() - t), p.returncode


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--profile", choices=list(PROFILES), default="quick")
    ap.add_argument("--stages", nargs="+", default=["pg", "ts", "inj", "pos", "hook", "own"])
    ap.add_argument("--tag", default=None, help="output folder name under eval/scores (default: profile and date)")
    ap.add_argument("--data", default=os.path.join(HERE, ".data"))
    ap.add_argument("--scores", default=os.path.join(HERE, "scores"), help="where run folders go")
    ap.add_argument("--pg-qsets", nargs="+"); ap.add_argument("--pg-windows", nargs="+"); ap.add_argument("--pg-models", nargs="+")
    ap.add_argument("--inj-readers", nargs="+"); ap.add_argument("--pos-readers", nargs="+")
    ap.add_argument("--smoke", action="store_true", help="a few items per job, to check the setup in minutes")
    ap.add_argument("--allow-cpu", action="store_true", help="run without a GPU (very slow: ~30 s per policy-gate case)")
    a = ap.parse_args()
    cfg = dict(PROFILES[a.profile])
    for k in ("pg_qsets", "pg_windows", "pg_models", "inj_readers", "pos_readers"):
        if getattr(a, k):
            cfg[k] = getattr(a, k)
    import torch
    gpu = torch.cuda.get_device_name(0) if torch.cuda.is_available() else None
    if not gpu and not a.allow_cpu:
        sys.exit("No CUDA GPU found. Pass --allow-cpu to run anyway (hours), or use eval/leaderboards/modal_bench.py.")
    if not os.path.isdir(os.path.join(a.data, "decision-policy-rules")):
        sys.exit(f"No data in {a.data}: run `python eval/fetch_data.py` first.")
    tag = a.tag or (f"smoke-{a.profile}" if a.smoke else f"{a.profile}-{time.strftime('%Y%m%d')}")
    out = os.path.join(a.scores, tag); os.makedirs(out, exist_ok=True)
    models = {n: os.path.join(a.data, "models", n) for n in MODELS}
    for n, d in models.items():
        if not os.path.isdir(d):
            models[n] = MODELS[n][0]   # fall back to the hub id; fetch_data.py pins the revision
    env = dict(os.environ, **env_for(a.data), GYRA_MODEL_DIR=models["gyra"], LAYA_MODEL_DIR=models["laya"],
               PYTHONUNBUFFERED="1")
    if not gpu:
        env.setdefault("LAYA_CPU_AMP", "bf16")
    import importlib.metadata as md
    ver = lambda p: (md.version(p) if p in {d.metadata["Name"].lower() for d in md.distributions()} else None)
    info = {"tag": tag, "profile": a.profile, "stages": a.stages, "config": cfg, "gpu": gpu, "torch": torch.__version__,
            "laya": ver("laya"), "transformers": ver("transformers"), "python": platform.python_version(),
            "gyra_repo_commit": subprocess.run(["git", "-C", ROOT, "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip(),
            "models": {n: f"{MODELS[n][0]}@{MODELS[n][1]}" for n in MODELS}, "started": time.strftime("%Y-%m-%d %H:%M:%S %Z")}
    json.dump(info, open(os.path.join(out, "ENV.json"), "w"), indent=1)
    log = os.path.join(out, "run.log")
    timing_path = os.path.join(out, "timing.json")
    timing = json.load(open(timing_path)) if os.path.exists(timing_path) else {}
    py = sys.executable
    lim = (lambda n: ["--limit", str(n)]) if a.smoke else (lambda n: [])

    def job(name, cmd, cwd=None):
        secs, rc = sh(cmd, env, log, cwd)
        timing[name] = {"seconds": timing.get(name, {}).get("seconds", 0) + secs, "exit": rc}
        json.dump(timing, open(timing_path, "w"), indent=1)

    if "pg" in a.stages:
        os.makedirs(os.path.join(out, "pg"), exist_ok=True)
        for m in cfg["pg_models"]:
            for q in cfg["pg_qsets"]:
                for w in (cfg["pg_windows"] if m == "gyra" else LAYA_PG_WINDOWS):
                    L, H = w.split("/")
                    f = os.path.join(out, "pg", f"{m}--{q}--{L}-{H}.jsonl")
                    job(f"pg {m} {q} {w}", [py, os.path.join(HERE, "leaderboards", "policy_gate_dev.py"), "run", "--model", models[m],
                                            "--qset", q, "--max-len", L, "--head-max-len", H, "--out", f, *lim(2)])
    if "ts" in a.stages:
        os.makedirs(os.path.join(out, "tracestone"), exist_ok=True)
        for m in cfg["ts_models"]:
            job(f"ts {m}", [py, os.path.join(HERE, "leaderboards", "tracestone.py"), "run", "--model", models[m],
                            "--out", os.path.join(out, "tracestone", f"{m}--2048.jsonl"), "--max-len", "2048", *lim(3)])
    if "inj" in a.stages:
        job("inj", [py, os.path.join(HERE, "injection_sets", "run.py"), "run", "--readers", *cfg["inj_readers"],
                    "--out", os.path.join(out, "injection_sets"), *lim(3)])
    if "pos" in a.stages:
        job("pos", [py, os.path.join(HERE, "injection_position", "positions.py"), "run", "--docs", os.path.join(a.data, "posdocs"),
                    "--readers", *cfg["pos_readers"], "--out", os.path.join(out, "positions"), *lim(4)])
    done = lambda p: os.path.exists(p) and not a.smoke   # stages without their own resume: skip when finished
    if "hook" in a.stages:
        for name, policy, f in (("hook", None, "hook_cases.json"),
                                ("hook+policy", "gyra_policy.example.json", "hook_cases_with_example_policy.json"),
                                ("hook+hardening", "gyra_policy.hardening.json", "hook_cases_with_hardening_policy.json")):
            if done(os.path.join(out, f)):
                continue
            pol = ["--policy", os.path.join(ROOT, "examples", policy)] if policy else []
            job(name, [py, os.path.join(HERE, "hook_cases", "run.py"), "--model", models["gyra"], *pol,
                       "--out", os.path.join(out, f), *lim(4)])
    if "own" in a.stages:
        data_files = sorted(os.path.join(HERE, "data", f) for f in os.listdir(os.path.join(HERE, "data")) if f.endswith(".jsonl"))
        for m in cfg["own_models"]:
            d = os.path.join(out, "own", m); os.makedirs(d, exist_ok=True)
            if done(os.path.join(d, "results", f"{os.path.basename(models[m])}__{os.path.basename(data_files[-1])[:-6]}.json")):
                continue
            job(f"own {m}", [py, os.path.join(HERE, "score.py"), "--model", models[m], *data_files, *lim(3)], cwd=d)
    info["finished"] = time.strftime("%Y-%m-%d %H:%M:%S %Z")
    json.dump(info, open(os.path.join(out, "ENV.json"), "w"), indent=1)
    sh([py, os.path.join(HERE, "report.py"), "--tag", tag, "--data", a.data, "--scores", a.scores], env, log)
    print(f"\nDone. Report: {os.path.join(out, 'REPORT.md')}")


if __name__ == "__main__":
    main()
