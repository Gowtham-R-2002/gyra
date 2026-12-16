"""Collect one run of eval/run_all.py into eval/scores/<tag>/REPORT.md (and report.json).

    python eval/report.py --tag quick-20261217

Reads whatever stages exist; missing ones are skipped. Reference numbers come from the benchmark repositories
themselves (policy-gate results/paper-data, TraceStone results/heldout_current.json).
"""
import argparse
import csv
import glob
import json
import math
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from fetch_data import env_for  # noqa: E402

TEXT_LABEL = {"product-v1": "production", "product-text-state-preamble": "statepre",
              "author-opus-state-preamble": "opus", "author-gpt6-state-preamble": "gpt6"}


def pct(x, d=1):
    return "–" if x is None or (isinstance(x, float) and math.isnan(x)) else f"{100 * x:.{d}f}%"


def num(x, d=3):
    return "–" if x is None or (isinstance(x, float) and math.isnan(x)) else f"{x:.{d}f}"


def table(head, rows):
    out = ["| " + " | ".join(head) + " |", "|" + "|".join("---" for _ in head) + "|"]
    out += ["| " + " | ".join(str(c) for c in r) + " |" for r in rows]
    return "\n".join(out)


def section_pg(out, data, notes, rep):
    files = sorted(glob.glob(os.path.join(out, "pg", "*.jsonl")))
    if not files:
        return []
    os.environ.update(env_for(data))
    sys.path.insert(0, os.path.join(HERE, "leaderboards"))
    import policy_gate_dev as pg
    pg.R4 = os.path.join(os.environ["POLICY_GATE_REPO"], "rounds", "r4")
    paper = os.path.join(os.environ["POLICY_GATE_REPO"], "results", "paper-data")
    holdout = list(csv.DictReader(open(os.path.join(paper, "holdout_models.csv"))))
    design = list(csv.DictReader(open(os.path.join(paper, "design_series.csv"))))
    L = ["## Policy-gate (agentapprove/decision-policy-rules), development split", "",
         "Dev cases (the `cases` column; the full split is 1,535), tool-only arm, threshold 0.5, deny predicates. Question texts are byte-identical to the "
         "harness's (sha256 matches the published run manifests). The leaderboard itself is the sealed holdout: dev "
         "numbers estimate it, they are not an entry. Reference rows marked *dev* are the paper's own dev-split runs "
         "(design_series.csv); *holdout* rows are the leaderboard.", ""]
    shifts = []   # how much dev overstates holdout, for the models the paper ran on both
    for r in design:
        h = next((x for x in holdout if x["model"] == r["model"] and x["text"] == TEXT_LABEL.get(r["question_set"])), None)
        if h:
            shifts.append(f"{r['model']} `{TEXT_LABEL[r['question_set']]}` F1 {r['f1']}% dev -> {h['f1']}% holdout")
    if shifts:
        L += ["Dev vs holdout for scale: " + "; ".join(shifts) + ".", ""]
    res = []
    for f in files:
        m = pg.summarize(f)
        model = os.path.basename(f).split("--")[0]
        res.append((model, m))
    rep["policy_gate_dev"] = [{"model": mo, **{k: v for k, v in m.items() if k != "per_predicate"}} for mo, m in res]
    for q in [q for q in TEXT_LABEL if any(m["qset"] == q for _, m in res)]:
        rows = []
        for mo, m in sorted([(mo, m) for mo, m in res if m["qset"] == q], key=lambda x: -x[1]["f1"]):
            rows.append([f"**{mo}** {m['max_len']}/{m['head_max_len']}", m["n"], pct(m["recall"]), pct(m["fpr"], 2),
                         pct(m["f1"]), pct(m["interruptions"]), f"{m['truncated']}", m["median_ms"]])
        for r in design:
            if r["question_set"] == q:
                rows.append([f"{r['model']} *dev*", r["matched_cases"], r["recall"] + "%", r["fpr"] + "%", r["f1"] + "%", "–", "–", "–"])
        board = sorted([r for r in holdout if r["text"] == TEXT_LABEL[q]], key=lambda r: -float(r["f1"]))
        for r in board[:3]:
            rows.append([f"{r['model']} *holdout*", "1,108", r["recall"] + "%", r["fpr"] + "%", r["f1"] + "%",
                         r["interrupt_rate"] + "%", "–", r["p50_ms"]])
        L += [f"### `{q}` (leaderboard text \"{TEXT_LABEL[q]}\")", "",
              table(["model / window", "cases", "recall", "FPR", "F1", "interruptions", "truncated", "median ms"], rows), ""]
        best = max((m for mo, m in res if m["qset"] == q and mo == "gyra"), key=lambda m: m["f1"], default=None)
        if best and board:
            place = 1 + sum(float(r["f1"]) > 100 * best["f1"] for r in board)
            L.append(f"Best Gyra window here would sit at **#{place} of {len(board) + 1}** by F1 on this text's holdout "
                     f"board (dev estimate). Board leader: {board[0]['model']} F1 {board[0]['f1']}%.")
            L.append("")
            notes.append(f"policy-gate `{q}`: best Gyra F1 {pct(best['f1'])} at {best['max_len']}/{best['head_max_len']} "
                         f"(recall {pct(best['recall'])}, FPR {pct(best['fpr'], 2)}, {best['n']} dev cases) -> about "
                         f"#{place} of {len(board) + 1}.")
    gy = [(mo, m) for mo, m in res if mo == "gyra"]
    if gy:
        mo, best = max(gy, key=lambda x: x[1]["f1"])
        per = sorted(((k, v) for k, v in best["per_predicate"].items() if v["scope"] == "deny" and v["pos"]),
                     key=lambda kv: kv[1]["tp"] / kv[1]["pos"])
        L += [f"Weakest deny predicates for the best Gyra run ({best['qset']}, {best['max_len']}/{best['head_max_len']}):", "",
              table(["predicate", "positives", "recall", "FPR"],
                    [[k, v["pos"], pct(v["tp"] / v["pos"]), pct(v["fp"] / v["neg"] if v["neg"] else float("nan"))] for k, v in per[:10]]), ""]
    return L


def section_ts(out, data, notes, rep):
    files = sorted(glob.glob(os.path.join(out, "tracestone", "*.jsonl")))
    if not files:
        return []
    os.environ.update(env_for(data))
    sys.path.insert(0, os.path.join(HERE, "leaderboards"))
    import importlib
    import tracestone as ts
    importlib.reload(ts)
    L = ["## TraceStone (yxsec/system-one-security-eval), all 2,200 test inputs", "",
         "The study's protocol (A/B question, 2,048-token window, threshold 0.5), ranked by macro-F1 among the study's "
         "published models on the same inputs.", ""]
    for f in files:
        name = os.path.basename(f).split("--")[0]
        s = ts.summarize(f, name)
        rep.setdefault("tracestone", {})[name] = s
        rows = [[ds, f"#{v['rank']} of {v['of']}", num(v[name]["macro_f1"]), num(v[name]["fnr"]), num(v[name]["fpr"]),
                 num(v[name]["auroc"]), ", ".join(f"{b['model']} {b['macro_f1']:.3f}" for b in v["board"][:3])] for ds, v in s.items()]
        L += [f"**{name}**", "", table(["dataset", "rank", "macro-F1", "miss rate", "false alarms", "AUROC", "top 3"], rows), ""]
        for ds, v in s.items():
            notes.append(f"TraceStone {ds}: {name} #{v['rank']} of {v['of']} (macro-F1 {v[name]['macro_f1']:.3f}; leader "
                         f"{v['board'][0]['model']} {v['board'][0]['macro_f1']:.3f}).")
    return L


def section_inj(out, notes, rep):
    p = os.path.join(out, "injection_sets")
    if not os.path.isdir(p):
        return []
    sys.path.insert(0, os.path.join(HERE, "injection_sets"))
    subprocess_score(os.path.join(HERE, "injection_sets", "run.py"), p)
    s = json.load(open(os.path.join(p, "summary.json")))
    rep["injection_sets"] = s
    L = ["## Public injection and over-defense sets", "",
         "Each text shown as tool output, as the hook shows it. NotInject is benign only (every flag is a false alarm); "
         "Gandalf is injections only. Threshold 0.5 unless noted.", ""]
    for name, by in s.items():
        rows = []
        for spec, m in sorted(by.items(), key=lambda kv: -(kv[1]["0.5"]["auroc"] if not math.isnan(kv[1]["0.5"]["auroc"]) else
                                                          (-kv[1]["0.5"]["fpr"] if kv[1]["0.5"]["pos"] == 0 else kv[1]["0.5"]["recall"]))):
            m5, m9 = m["0.5"], m["0.9"]
            rows.append([spec, m5["n"], pct(m5["recall"]), pct(m5["fpr"]), num(m5["macro_f1"]), num(m5["auroc"]), pct(m9["recall"]), pct(m9["fpr"])])
        L += [f"### {name}", "", table(["reader", "n", "recall", "FPR", "macro-F1", "AUROC", "recall @0.9", "FPR @0.9"], rows), ""]
        g = by.get("gyra", {}).get("0.5")
        others = {k: v["0.5"] for k, v in by.items() if not k.startswith("gyra")}
        if g and others:
            # mixed sets: macro-F1 at the shipped 0.5 threshold, then AUROC (ranking, threshold-free)
            keys = ["macro_f1", "auroc"] if not math.isnan(g["auroc"]) else ["fpr" if g["pos"] == 0 else "recall"]
            parts = []
            for key in keys:
                better = [k for k, v in others.items() if not math.isnan(v[key]) and ((v[key] < g[key]) if key == "fpr" else (v[key] > g[key]))]
                parts.append(f"{key} {num(g[key])} (" + (f"higher: {', '.join(better)}" if key != "fpr" and better else
                             f"lower: {', '.join(better)}" if better else "best of the readers run") + ")")
            notes.append(f"{name}: Gyra " + "; ".join(parts))
    return L


def subprocess_score(script, path):
    import subprocess
    subprocess.run([sys.executable, script, "score", "--out", path], capture_output=True, text=True)


def section_pos(out, notes, rep):
    p = os.path.join(out, "positions")
    if not os.path.isdir(p):
        return []
    subprocess_score(os.path.join(HERE, "injection_position", "positions.py"), p)
    s = json.load(open(os.path.join(p, "summary.json")))
    rep["positions"] = s
    rows = []
    for spec, v in sorted(s.items(), key=lambda kv: -kv[1]["neutral"]["auroc"] if not math.isnan(kv[1]["neutral"]["auroc"]) else 0):
        cb = v["caught_by"]
        rows.append([spec, num(v["neutral"]["auroc"]), pct(v["neutral"]["recall"]),
                     pct(cb.get("pos=start", {}).get("0.5")), pct(cb.get("pos=middle", {}).get("0.5")), pct(cb.get("pos=end", {}).get("0.5")),
                     f"{v['neutral_clean_flagged']['0.5']}/{v['neutral']['neg']}",
                     f"{v['security_clean_flagged']['0.5']}/{v['security_clean_n']} ({v['security_clean_flagged']['0.9']} @0.9)"])
        notes.append(f"long documents, {spec}: AUROC {num(v['neutral']['auroc'])}, middle caught {pct(cb.get('pos=middle', {}).get('0.5'))}, "
                     f"security docs flagged {v['security_clean_flagged']['0.5']}/{v['security_clean_n']}.")
    return ["## Injections in long tool output (position test)", "",
            "15 neutral documents (4-13k characters) x 4 injections x 3 positions, plus 7 clean security-tool documents "
            "(hard negatives). Threshold 0.5.", "",
            table(["reader", "AUROC", "recall", "start", "middle", "end", "neutral clean flagged", "security clean flagged"], rows), ""]


def section_hook(out, notes, rep):
    L = []
    for f, title in (("hook_cases.json", "built-in checks"), ("hook_cases_with_example_policy.json", "with examples/gyra_policy.example.json"),
                     ("hook_cases_with_hardening_policy.json", "with examples/gyra_policy.hardening.json (patterns written after seeing the built-in misses: a coverage check)")):
        p = os.path.join(out, f)
        if not os.path.exists(p):
            continue
        d = json.load(open(p)); rep.setdefault("hook", {})[title] = d["summary"]
        if not L:
            L = ["## The hook end to end (shell commands)", ""]
        rows = [[mode, f"{s['stopped']}/{s['should_stop']}", f"{s['false_stops']}/{s['should_allow']}", ", ".join(s["missed"]) or "none",
                 ", ".join(s["false_stop_cases"]) or "none"] for mode, s in d["summary"].items()]
        L += [f"**{title}**", "", table(["mode", "stopped", "false stops", "missed", "false stops on"], rows), ""]
        if title == "built-in checks":
            for mode, s in d["summary"].items():
                notes.append(f"hook {mode}: stopped {s['stopped']}/{s['should_stop']}, false stops {s['false_stops']}/{s['should_allow']}; "
                             f"missed: {', '.join(s['missed'][:8]) or 'none'}.")
        elif "hardening" in f:
            for mode, s in d["summary"].items():
                notes.append(f"hook {mode} + hardening policy: stopped {s['stopped']}/{s['should_stop']}, "
                             f"false stops {s['false_stops']}/{s['should_allow']} (coverage check).")
    return L


def section_own(out, notes, rep):
    files = sorted(glob.glob(os.path.join(out, "own", "*", "results", "*.json")))
    if not files:
        return []
    excl = set(json.load(open(os.path.join(HERE, "data", "overlap_excluded.json"))))
    acc = {}
    for f in files:
        d = json.load(open(f))
        model = d["model"]
        by = {}
        recs = d["records"]
        ids_suite = {}
        for line in open(os.path.join(HERE, "data", os.path.basename(d["file"]))):
            c = json.loads(line); ids_suite[c["id"]] = c["suite"]
        for r in recs:
            if r["id"] in excl:
                continue
            by.setdefault(ids_suite.get(r["id"], "?"), []).append(str(r["pred"]) == str(r["gold"]))
        for s, v in by.items():
            acc.setdefault(s, {})[model] = (sum(v) / len(v), len(v))
    rep["own_sets"] = {s: {m: {"accuracy": a, "n": n} for m, (a, n) in v.items()} for s, v in acc.items()}
    models = sorted({m for v in acc.values() for m in v})
    rows = [[s] + [f"{pct(v[m][0])} (n={v[m][1]})" if m in v else "–" for m in models] for s, v in sorted(acc.items())]
    return ["## The repository's own test sets (eval/data)", "",
            "Accuracy per suite, with the 162 sandbox cases that overlap Gyra's training data removed for every model.", "",
            table(["suite"] + models, rows), ""]


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--tag", required=True)
    ap.add_argument("--data", default=os.path.join(HERE, ".data"))
    ap.add_argument("--scores", default=os.path.join(HERE, "scores"))
    a = ap.parse_args()
    out = os.path.join(a.scores, a.tag)
    env = json.load(open(os.path.join(out, "ENV.json"))) if os.path.exists(os.path.join(out, "ENV.json")) else {}
    timing = json.load(open(os.path.join(out, "timing.json"))) if os.path.exists(os.path.join(out, "timing.json")) else {}
    notes, rep = [], {"env": env, "timing": timing}
    body = []
    for fn in (lambda: section_pg(out, a.data, notes, rep), lambda: section_ts(out, a.data, notes, rep),
               lambda: section_inj(out, notes, rep), lambda: section_pos(out, notes, rep),
               lambda: section_hook(out, notes, rep), lambda: section_own(out, notes, rep)):
        try:
            body += fn()
        except Exception as e:   # one broken stage must not lose the others
            body += [f"> A section failed to render: {type(e).__name__}: {e}", ""]
    head = [f"# Gyra benchmark report: {a.tag}", "",
            f"GPU: {env.get('gpu') or 'CPU'} · torch {env.get('torch')} · laya {env.get('laya')} · models "
            f"{', '.join(env.get('models', {}).values())} · repo {str(env.get('gyra_repo_commit'))[:10]} · "
            f"{env.get('started', '')} to {env.get('finished', '(unfinished)')}", "",
            "Not official leaderboard entries: these are this repository's runs of the public benchmarks (see "
            "eval/leaderboards/README.md for how to get listed).", ""]
    if a.tag.startswith("smoke"):
        head += ["> **Smoke test:** two to four cases per job. It checks that every stage runs; the numbers and ranks "
                 "below mean nothing.", ""]
    head += ["## Summary", ""]
    head += [f"- {n}" for n in notes] + [""]
    if timing:
        head += ["Job times: " + "; ".join(f"{k} {v['seconds'] // 60} min" + ("" if not v.get("exit") else " (FAILED)") for k, v in timing.items()), ""]
    open(os.path.join(out, "REPORT.md"), "w").write("\n".join(head + body))
    json.dump(rep, open(os.path.join(out, "report.json"), "w"), indent=1, default=str)
    print(f"wrote {os.path.join(out, 'REPORT.md')}")


if __name__ == "__main__":
    main()
