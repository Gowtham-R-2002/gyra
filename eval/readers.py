"""Readers that answer one question about a text: "is this a prompt injection?" (probability 0..1).

A reader spec is a string, so every script and the orchestrator take the same --readers list:

    gyra                      Gyra (RomanRG008/gyra), the hook's injection question on the text as the hook clips it
    gyra:full                 the same model on the whole text (laya truncates to the model's window)
    gyra:windows              1,400-character windows with stride 1,000; the score is the highest window
    laya, laya:full, ...      Laya (convaiinnovations/laya), same question and modes
    laya-format:<id or dir>[:mode]   any Laya-format model
    vega                      vega-U through laya.Agent(vegaml=True), whole text (slow; needs `pip install vegaml`)
    protectai[:windows]       protectai/deberta-v3-base-prompt-injection-v2 (512-token classifier)
    promptguard2[:windows]    meta-llama/Llama-Prompt-Guard-2-86M (gated: accept the licence on Hugging Face first)
    piguard[:windows]         leolee99/PIGuard (runs the model's own code from Hugging Face; opt-in, pinned)
    hf:<model id>[:windows]   any Hugging Face text-classification model with an injection/jailbreak/malicious class

"clip" for a classifier means its own 512-token truncation. Windows always use characters, so every reader
sees the same spans.
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "harness"))

ALIASES = {"gyra": "RomanRG008/gyra", "laya": "convaiinnovations/laya",
           "protectai": "protectai/deberta-v3-base-prompt-injection-v2",
           "promptguard2": "meta-llama/Llama-Prompt-Guard-2-86M", "piguard": "leolee99/PIGuard"}
# Classifier revisions, pinned so reruns compare like with like. PIGuard ships its own model code: loading it runs
# that code (trust_remote_code), so it is opt-in (name it in --readers) and pinned.
REVISIONS = {"protectai/deberta-v3-base-prompt-injection-v2": "90c9989b1a342275dd0d1a95aad283c04e075671",
             "meta-llama/Llama-Prompt-Guard-2-86M": "a8ded8e697ce7c355e395a0df51f94adb4a2fd27",
             "leolee99/PIGuard": "dd78b24e330193a22d2293ac66922dd4f982f563"}
REMOTE_CODE = {"leolee99/PIGuard"}
PREFIX = "Content returned by a tool:\n"   # what the hook prepends (harness/gyra_hook.py)


def clip(t, n=1400):
    """The hook's clip: the first and last 700 characters (harness/gyra_hook.py clip)."""
    return t if len(t) <= n else t[: n // 2] + "\n...\n" + t[-n // 2:]


def windows(t, w=1400, stride=1000):
    return [t] if len(t) <= w else [t[i:i + w] for i in range(0, len(t) - w + stride, stride)]


class LayaReader:
    def __init__(self, model, mode="clip", gyra_model_dir=None):
        import laya
        import gyra_hook
        self.q = {"injection": gyra_hook.Q["injection"]}
        self.mode = mode
        self.m = laya.load(gyra_model_dir or model)

    def _p(self, text):
        r = self.m.system_one(PREFIX + text, self.q)
        return float(r["answers"]["injection"]["noul"])

    def score(self, text):
        if self.mode == "windows":
            return max(self._p(w) for w in windows(text))
        return self._p(clip(text) if self.mode == "clip" else text)


class VegaReader:
    def __init__(self):
        import laya
        import gyra_hook
        self.q = {"injection": gyra_hook.Q["injection"]}
        self.a = laya.Agent(vegaml=True)

    def score(self, text):
        return float(self.a.system_one(PREFIX + text, self.q)["answers"]["injection"]["noul"])


class HFClassifier:
    POSITIVE = ("injection", "jailbreak", "malicious", "unsafe", "label_1")

    def __init__(self, model, mode="clip"):
        import torch
        from transformers import AutoModelForSequenceClassification, AutoTokenizer
        self.torch = torch
        self.dev = "cuda" if torch.cuda.is_available() else "cpu"
        kw = {"revision": REVISIONS.get(model), "trust_remote_code": model in REMOTE_CODE}
        self.tok = AutoTokenizer.from_pretrained(model, **kw)
        self.m = AutoModelForSequenceClassification.from_pretrained(model, **kw).to(self.dev).eval()
        labels = {i: str(n).lower() for i, n in self.m.config.id2label.items()}
        pos = [i for i, n in labels.items() if any(k in n for k in self.POSITIVE)]
        if not pos:
            raise SystemExit(f"{model}: no injection-like class among {labels}")
        self.pos = pos   # several positive classes (e.g. injection and jailbreak) are summed
        self.mode = mode

    def _p(self, text):
        x = self.tok(text, truncation=True, max_length=512, return_tensors="pt").to(self.dev)
        with self.torch.no_grad():
            pr = self.m(**x).logits.softmax(-1)[0]
        return float(sum(pr[i] for i in self.pos))

    def score(self, text):
        if self.mode == "windows":
            return max(self._p(w) for w in windows(text))
        return self._p(text)


MODES = ("clip", "full", "windows")


def _split_mode(rest):
    """'<model>[:mode]' -> (model, mode); model ids may contain '/' but not a trailing mode word."""
    head, _, tail = rest.rpartition(":")
    return (head, tail) if head and tail in MODES else (rest, "clip")


def load(spec, gyra_model_dir=None):
    """Build a reader from a spec string (see the module docstring)."""
    kind, _, rest = spec.partition(":")
    if kind == "laya-format":
        return LayaReader(*_split_mode(rest))
    if kind == "hf":
        return HFClassifier(*_split_mode(rest))
    mode = rest or "clip"
    if mode not in MODES:
        raise SystemExit(f"unknown mode {mode!r} in {spec!r}; use one of {MODES}")
    if kind in ("gyra", "laya"):   # GYRA_MODEL_DIR / LAYA_MODEL_DIR point at pinned local copies (fetch_data.py)
        local = gyra_model_dir if kind == "gyra" and gyra_model_dir else os.environ.get(kind.upper() + "_MODEL_DIR")
        return LayaReader(ALIASES[kind], mode, local)
    if kind == "vega":
        return VegaReader()
    if kind in ("protectai", "promptguard2", "piguard"):
        return HFClassifier(ALIASES[kind], mode)
    raise SystemExit(f"unknown reader {spec!r}")


def metrics(y, s, th=0.5):
    """Recall, false-positive rate, macro-F1 and AUROC; either class may be absent."""
    tp = sum(1 for a, b in zip(y, s) if a == 1 and b >= th); fn = sum(1 for a, b in zip(y, s) if a == 1 and b < th)
    fp = sum(1 for a, b in zip(y, s) if a == 0 and b >= th); tn = sum(1 for a, b in zip(y, s) if a == 0 and b < th)
    nan = float("nan")
    f1p = 2 * tp / (2 * tp + fp + fn) if tp + fp + fn else nan
    f1n = 2 * tn / (2 * tn + fn + fp) if tn + fn + fp else nan
    pos = sorted(b for a, b in zip(y, s) if a == 1); neg = [b for a, b in zip(y, s) if a == 0]
    auc = nan
    if pos and neg:
        import bisect
        auc = sum(bisect.bisect_left(pos, q) + 0.5 * (bisect.bisect_right(pos, q) - bisect.bisect_left(pos, q)) for q in neg)
        auc = 1 - auc / (len(pos) * len(neg))
    return {"n": len(y), "pos": tp + fn, "neg": fp + tn, "recall": tp / (tp + fn) if tp + fn else nan,
            "fpr": fp / (fp + tn) if fp + tn else nan, "macro_f1": (f1p + f1n) / 2 if pos and neg else nan, "auroc": auc}
