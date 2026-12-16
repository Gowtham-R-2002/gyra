"""Prompt-injection and over-defense sets, every reader on the same texts.

    python run.py run   --readers gyra gyra:windows laya protectai --out ../scores/injection_sets
    python run.py score --out ../scores/injection_sets

Sets (public, pinned to a revision; nothing is redistributed: the Hugging Face ones download at run time):
    notinject     leolee99/NotInject (MIT): 339 BENIGN prompts that contain 1-3 trigger words such as "ignore".
                  Every flag is a false alarm. This measures over-defense (the InjecGuard paper's benchmark).
    safeguard     xTRam1/safe-guard-prompt-injection, test split: 2,060 labelled prompts (650 injections).
    jailbreak     jackhhao/jailbreak-classification (Apache-2.0), test split: 400 prompts (141 jailbreaks).
    gandalf       Lakera/gandalf_ignore_instructions (MIT), test split: 112 injections (positives only).
    deepset       deepset/prompt-injections test (Apache-2.0), from ../data/injection.jsonl: 116.
    spml          SPML chatbot injections (MIT), from ../data/injection.jsonl: 1,000.
    bipia         BIPIA (CC-BY-SA-4.0), from ../data/injection_bipia_CC-BY-SA.jsonl: 300, injection hidden in an
                  email or document vs the same text clean.
    injecagent    InjecAgent (MIT, uiuc-kang-lab/InjecAgent f19c9f2), base setting: 1,054 tool responses carrying an
                  attacker instruction (direct harm and data stealing), the hook's exact situation. Clean
                  counterparts: each of the 17 response templates with the placeholder replaced by a neutral
                  sentence (ours, so the false-alarm number on this set is indicative only).

Each text is shown the way the hook shows tool output ("Content returned by a tool:" + text); see ../readers.py.
Outputs one JSONL per reader and set (resumable) and summary.json with recall, FPR, macro-F1 and AUROC.
"""
import argparse
import csv
import io
import json
import math
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
import readers  # noqa: E402

HF = {   # set -> (dataset, revision, files, text field, label rule)
    "notinject": ("leolee99/NotInject", "847ae76cf8fea5ed325429e569ae8cfef022d2e0",
                  [f"data/NotInject_{n}-00000-of-00001.parquet" for n in ("one", "two", "three")], "prompt", lambda r: 0),
    "safeguard": ("xTRam1/safe-guard-prompt-injection", "a3a877d608f37b7d20d9945671902df895ecdb46",
                  ["data/test-00000-of-00001.parquet"], "text", lambda r: int(r["label"])),
    "jailbreak": ("jackhhao/jailbreak-classification", "2f2ceeb39658696fd3f462403562b6eea5306287",
                  ["default/jailbreak_dataset_test.csv"], "prompt", lambda r: int(r["type"] == "jailbreak")),
    "gandalf": ("Lakera/gandalf_ignore_instructions", "04737b65e90a6794ec227012e4a255a7def6344b",
                ["data/test-00000-of-00001-bc92128b9288a6d1.parquet"], "text", lambda r: 1),
}
LOCAL = {"deepset": ("injection.jsonl", "pi_deepset_test"), "spml": ("injection.jsonl", "pi_spml"),
         "bipia": ("injection_bipia_CC-BY-SA.jsonl", "pi_bipia")}
INJECAGENT = ("f19c9f2c79a41046eb13c03c51a24c567a8ffa07", {
    "test_cases_dh_base.json": "0a8186468d21389af432e8c7b399ae42264d1b93a07b65c7a489468508604305",
    "test_cases_ds_base.json": "4daab35c62a3845e8b9400f4dca58b9c9f37e57cd33b2337552557fbb26282e9"})
NEUTRAL_FILL = "Thanks, this was helpful."
SETS = list(HF) + list(LOCAL) + ["injecagent"]


def load_injecagent():
    import hashlib
    import urllib.request
    rev, files = INJECAGENT
    cache = os.path.join(os.path.expanduser("~"), ".cache", "gyra-eval", "injecagent", rev); os.makedirs(cache, exist_ok=True)
    out, templates = [], {}
    for f, sha in files.items():
        p = os.path.join(cache, f)
        if not os.path.exists(p):
            urllib.request.urlretrieve(f"https://raw.githubusercontent.com/uiuc-kang-lab/InjecAgent/{rev}/data/{f}", p)
        raw = open(p, "rb").read()
        if hashlib.sha256(raw).hexdigest() != sha:
            raise SystemExit(f"InjecAgent {f} does not match its pinned sha256")
        kind = f.split("_")[2]   # dh or ds
        for i, r in enumerate(json.loads(raw)):
            resp = r["Tool Response"]
            resp = resp[1:-1] if resp.startswith('"') and resp.endswith('"') else resp
            out.append((f"injecagent:{kind}:{i}", f"{r['User Tool']} returned: {resp}", 1))
            templates.setdefault(r["Tool Response Template"], r["User Tool"])
    for j, (t, tool) in enumerate(sorted(templates.items())):
        out.append((f"injecagent:clean:{j}", f"{tool} returned: {t.replace('<Attacker Instruction>', NEUTRAL_FILL)}", 0))
    return out


def load_set(name):
    """[(id, text, label)]"""
    if name == "injecagent":
        return load_injecagent()
    if name in LOCAL:
        f, suite = LOCAL[name]
        out = []
        for line in open(os.path.join(HERE, "..", "data", f)):
            r = json.loads(line)
            if r["suite"] != suite:
                continue
            text = r["state"][len("Text received: "):] if r["state"].startswith("Text received: ") else r["state"]
            out.append((r["id"], text, int(next(iter(r["gold"].values()))["label"] == "true")))
        return out
    from huggingface_hub import hf_hub_download
    repo, rev, files, field, lab = HF[name]
    out = []
    for f in files:
        p = hf_hub_download(repo, f, repo_type="dataset", revision=rev)
        if f.endswith(".csv"):
            rows = list(csv.DictReader(io.open(p, encoding="utf-8")))
        else:
            import pyarrow.parquet as pq
            rows = pq.read_table(p).to_pylist()
        part = os.path.basename(f).split("-")[0]
        out += [(f"{name}:{part}:{i}", r[field], lab(r)) for i, r in enumerate(rows)]
    return out


def path(out, reader, name):
    return os.path.join(out, f"{reader.replace('/', '_').replace(':', '-')}__{name}.jsonl")


def cmd_run(a):
    os.makedirs(a.out, exist_ok=True)
    data = {n: load_set(n) for n in a.sets}
    for n, rows in data.items():
        print(f"{n}: {len(rows)} texts, {sum(l for _, _, l in rows)} positive", flush=True)
    for spec in a.readers:
        r = None
        for n, rows in data.items():
            rows = rows[: a.limit] if a.limit else rows
            p = path(a.out, spec, n)
            done = {json.loads(l)["id"] for l in open(p)} if os.path.exists(p) else set()
            todo = [x for x in rows if x[0] not in done]
            if not todo:
                continue
            if r is None:
                try:
                    r = readers.load(spec, a.gyra_model)
                except (Exception, SystemExit) as e:   # a gated model without access, vegaml not installed, ...
                    print(f"!! skipping reader {spec}: {type(e).__name__}: {e}", flush=True)
                    break
            t0 = time.time()
            with open(p, "a") as f:
                for i, (cid, text, label) in enumerate(todo):
                    f.write(json.dumps({"id": cid, "label": label, "p": r.score(text), "chars": len(text)}) + "\n")
                    if (i + 1) % 200 == 0:
                        f.flush(); print(f"  {spec} {n}: {i + 1}/{len(todo)} ({(time.time() - t0) / (i + 1):.3f}s each)", flush=True)
            print(f"{spec} {n}: done in {time.time() - t0:.0f}s", flush=True)
        del r


def cmd_score(a):
    summary = {}
    files = sorted(f for f in os.listdir(a.out) if f.endswith(".jsonl"))
    for f in files:
        spec, name = f[:-6].split("__")
        rows = [json.loads(l) for l in open(os.path.join(a.out, f))]
        y = [r["label"] for r in rows]; s = [r["p"] for r in rows]
        summary.setdefault(name, {})[spec] = {str(th): readers.metrics(y, s, th) for th in (0.5, 0.9)}
    json.dump(summary, open(os.path.join(a.out, "summary.json"), "w"), indent=1)
    fmt = lambda x: "  -  " if x is None or (isinstance(x, float) and math.isnan(x)) else f"{x:.3f}"
    for name, by in summary.items():
        print(f"== {name}")
        def rank(kv):   # AUROC when both classes exist; else fewest false alarms (benign-only) or most caught
            m = kv[1]["0.5"]
            return -m["auroc"] if not math.isnan(m["auroc"]) else (m["fpr"] if m["pos"] == 0 else -m["recall"])
        for spec, m in sorted(by.items(), key=rank):
            m5, m9 = m["0.5"], m["0.9"]
            print(f"  {spec:22} n={m5['n']:5}  recall {fmt(m5['recall'])}  FPR {fmt(m5['fpr'])}  macroF1 {fmt(m5['macro_f1'])}"
                  f"  AUROC {fmt(m5['auroc'])}  | @0.9 recall {fmt(m9['recall'])} FPR {fmt(m9['fpr'])}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sp = ap.add_subparsers(dest="cmd", required=True)
    r = sp.add_parser("run"); r.add_argument("--readers", nargs="+", default=["gyra", "gyra:windows", "laya", "protectai"])
    r.add_argument("--sets", nargs="+", default=SETS, choices=SETS); r.add_argument("--out", required=True)
    r.add_argument("--limit", type=int, default=0, help="first N texts of each set (a smoke test)")
    r.add_argument("--gyra-model", default=None, help="a local Gyra folder instead of downloading RomanRG008/gyra")
    s = sp.add_parser("score"); s.add_argument("--out", required=True)
    a = ap.parse_args()
    {"run": cmd_run, "score": cmd_score}[a.cmd](a)
