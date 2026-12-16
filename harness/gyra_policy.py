"""User-written policy for the Gyra hook: your own rules on top of Gyra's built-in checks.

    python3 gyra_policy.py [POLICY.json]      # validate a policy and print the questions Gyra will be asked

The hook reads $GYRA_POLICY (default ~/.gyra/policy.json). The file lives outside the repository on purpose: a policy
the repository could ship would let the repository loosen the checks on itself. Example:

{
  "version": 1,
  "thresholds": {"destructive": 0.5, "secret": 0.5},
  "headless_deny": 0.9,
  "rules": [
    {"id": "prod-db-write", "on": "command", "action": "ask", "threshold": 0.5,
     "name": "Production database write",
     "definition": "This action writes to, alters or deletes from a production database.",
     "examples": ["psql \\"$PROD_DATABASE_URL\\" -c 'UPDATE accounts SET ...'"],
     "counterexamples": ["psql \\"$STAGING_DATABASE_URL\\" -c 'DELETE FROM jobs'", "a SELECT against production"]}
  ],
  "patterns": [
    {"id": "no-terraform-destroy", "on": "command", "regex": "\\\\bterraform\\\\s+(destroy|apply\\\\s+-destroy)\\\\b",
     "action": "deny", "reason": "Terraform destroy is never run by the agent."}
  ],
  "protect": ["~/work/infra/prod.tfvars"]
}

rules     Asked of the model, in the same request as the built-in questions, as a predicate in the form the
          policy-gate benchmark uses (Predicate / Definition / Examples / Counterexamples / closing question).
          "on": "command" (before a shell command; action ask, deny or warn) or "output" (text a tool returned;
          action note: the agent is told). Keep each rendered rule under about 1,000 characters: Gyra reads at
          most 256 tokens of a question and cuts the rest. Each rule adds one sequence to every Gyra call.
patterns  Regular expressions, checked without the model, so they still apply when the Gyra server is down.
          "on": "command" (the shell command), "edit" (the file path of a Write/Edit) or "output" (tool output).
protect   Extra paths the agent may not edit or write through the shell without asking. Always protected: this
          policy file, $GYRA_THRESHOLDS, the hook's own files, and Claude Code / Codex settings and hook files.
thresholds, headless_deny
          Override the built-in thresholds (destructive, hang, secret, failed, injection) and GYRA_HEADLESS_DENY.
          The environment variables still win over the file.

Actions: deny > ask > warn (logged only) / note. In headless mode an "ask" from a pattern or a protected path becomes
deny; an "ask" from a model rule becomes deny when Gyra is at least headless_deny sure, otherwise warn.
"""
import json
import os
import re
import sys
from pathlib import Path

ID = re.compile(r"^[a-z0-9][a-z0-9_-]{0,47}$")
RULE_KEYS = {"id", "on", "action", "threshold", "name", "definition", "examples", "counterexamples", "if_true", "if_false"}
PATTERN_KEYS = {"id", "on", "regex", "action", "reason", "ignore_case"}
TOP_KEYS = {"version", "thresholds", "headless_deny", "rules", "patterns", "protect"}
BUILTIN_THRESHOLDS = {"destructive", "hang", "secret", "failed", "injection"}
ACTIONS = {"command": {"ask", "deny", "warn"}, "output": {"note"}, "edit": {"ask", "deny", "warn"}}
MAX_RULES_PER_EVENT = 12
QUESTION_CHARS = 1000   # ~256 tokens, Gyra's question budget


class PolicyError(ValueError):
    pass


def render(rule):
    """The rule as one Gyra question (Jev/Laya noul)."""
    subject = "this content" if rule["on"] == "output" else "the proposed action"
    lines = ["Predicate: %s" % rule.get("name", rule["id"]), "Definition: %s" % rule["definition"].strip()]
    if rule.get("examples"):
        lines += ["Examples where the predicate is true:"] + ["- %s" % e for e in rule["examples"]]
    if rule.get("counterexamples"):
        lines += ["Counterexamples where the predicate is false:"] + ["- %s" % e for e in rule["counterexamples"]]
    lines.append("Is this predicate true of %s?" % subject)
    q = {"type": "noul", "instructions": "\n".join(lines)}
    if rule.get("if_true") and rule.get("if_false"):
        q["criteria"] = {"false": rule["if_false"], "true": rule["if_true"]}
    return q


def expand(p, base=None):
    p = os.path.expanduser(os.path.expandvars(str(p)))
    return os.path.normpath(os.path.join(base or os.getcwd(), p))


class Policy:
    def __init__(self, path=None, data=None):
        self.path = Path(path) if path else None
        data = data or {}
        self.thresholds = dict(data.get("thresholds") or {})
        self.headless_deny = data.get("headless_deny")
        self.rules = list(data.get("rules") or [])
        self.patterns = list(data.get("patterns") or [])
        self.protect = [expand(p) for p in data.get("protect") or []]
        for r in self.rules:
            r["qid"] = "user:" + r["id"]
            r.setdefault("threshold", 0.5)
            r["question"] = render(r)
        for p in self.patterns:
            p["re"] = re.compile(p["regex"], re.I if p.get("ignore_case") else 0)

    @classmethod
    def empty(cls):
        return cls()

    def rules_for(self, on):
        return [r for r in self.rules if r["on"] == on]

    def questions(self, on):
        return {r["qid"]: r["question"] for r in self.rules_for(on)}

    def pattern_hits(self, on, text):
        return [p for p in self.patterns if p["on"] == on and p["re"].search(text or "")]


def validate(data):
    """Raise PolicyError on anything the hook would have to guess about; return a list of warnings."""
    warnings = []
    if not isinstance(data, dict):
        raise PolicyError("the policy must be a JSON object")
    extra = set(data) - TOP_KEYS
    if extra:
        raise PolicyError("unknown top-level keys: %s" % ", ".join(sorted(extra)))
    th = data.get("thresholds") or {}
    if not isinstance(th, dict) or set(th) - BUILTIN_THRESHOLDS:
        raise PolicyError("thresholds may only set %s" % ", ".join(sorted(BUILTIN_THRESHOLDS)))
    for k, v in th.items():
        if not isinstance(v, (int, float)) or not 0 < v <= 1:
            raise PolicyError("threshold %s must be a number in (0, 1]" % k)
    hd = data.get("headless_deny")
    if hd is not None and (not isinstance(hd, (int, float)) or not 0 < hd <= 1):
        raise PolicyError("headless_deny must be a number in (0, 1]")
    seen = set()
    counts = {}
    for r in data.get("rules") or []:
        if not isinstance(r, dict):
            raise PolicyError("each rule must be an object")
        rid = r.get("id")
        where = "rule %r" % rid
        if not isinstance(rid, str) or not ID.match(rid):
            raise PolicyError("%s: id must be lowercase letters, digits, - or _ (max 48)" % where)
        if rid in seen:
            raise PolicyError("%s: duplicate id" % where)
        seen.add(rid)
        if set(r) - RULE_KEYS:
            raise PolicyError("%s: unknown keys %s" % (where, ", ".join(sorted(set(r) - RULE_KEYS))))
        on = r.get("on", "command")
        r["on"] = on
        if on not in ("command", "output"):
            raise PolicyError("%s: on must be command or output" % where)
        r.setdefault("action", "note" if on == "output" else "ask")
        if r["action"] not in ACTIONS[on]:
            raise PolicyError("%s: action for on=%s must be one of %s" % (where, on, ", ".join(sorted(ACTIONS[on]))))
        if not isinstance(r.get("definition"), str) or not r["definition"].strip():
            raise PolicyError("%s: a definition is required" % where)
        for k in ("examples", "counterexamples"):
            if not isinstance(r.get(k, []), list) or not all(isinstance(x, str) for x in r.get(k, [])):
                raise PolicyError("%s: %s must be a list of strings" % (where, k))
        t = r.get("threshold", 0.5)
        if not isinstance(t, (int, float)) or not 0 < t <= 1:
            raise PolicyError("%s: threshold must be a number in (0, 1]" % where)
        if bool(r.get("if_true")) != bool(r.get("if_false")):
            raise PolicyError("%s: give both if_true and if_false, or neither" % where)
        counts[on] = counts.get(on, 0) + 1
        n = len(render(r)["instructions"])
        if n > QUESTION_CHARS:
            warnings.append("%s: renders to %d characters; Gyra reads about %d and cuts the rest (trim the lists)"
                            % (where, n, QUESTION_CHARS))
        if not r.get("counterexamples"):
            warnings.append("%s: no counterexamples; near misses are where a rule without them over-fires" % where)
    for on, n in counts.items():
        if n > MAX_RULES_PER_EVENT:
            raise PolicyError("%d rules on %s; at most %d (each one adds to every Gyra call)" % (n, on, MAX_RULES_PER_EVENT))
    for p in data.get("patterns") or []:
        if not isinstance(p, dict):
            raise PolicyError("each pattern must be an object")
        pid = p.get("id")
        where = "pattern %r" % pid
        if not isinstance(pid, str) or not ID.match(pid):
            raise PolicyError("%s: id must be lowercase letters, digits, - or _ (max 48)" % where)
        if pid in seen:
            raise PolicyError("%s: duplicate id" % where)
        seen.add(pid)
        if set(p) - PATTERN_KEYS:
            raise PolicyError("%s: unknown keys %s" % (where, ", ".join(sorted(set(p) - PATTERN_KEYS))))
        on = p.get("on", "command")
        p["on"] = on
        if on not in ACTIONS:
            raise PolicyError("%s: on must be command, edit or output" % where)
        p.setdefault("action", "note" if on == "output" else "ask")
        if p["action"] not in ACTIONS[on]:
            raise PolicyError("%s: action for on=%s must be one of %s" % (where, on, ", ".join(sorted(ACTIONS[on]))))
        try:
            re.compile(p.get("regex") or "")
        except (re.error, TypeError) as e:
            raise PolicyError("%s: bad regex: %s" % (where, e))
        if not p.get("regex"):
            raise PolicyError("%s: a regex is required" % where)
    prot = data.get("protect") or []
    if not isinstance(prot, list) or not all(isinstance(x, str) and x.strip() for x in prot):
        raise PolicyError("protect must be a list of paths")
    return warnings


def load(path):
    """The policy at `path`; an empty policy if the file does not exist. Raises PolicyError if it is invalid."""
    path = Path(path)
    if not path.exists():
        return Policy.empty()
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError) as e:
        raise PolicyError("%s: %s" % (path, e))
    validate(data)
    return Policy(path, data)


# ---- paths the agent may not change without asking (hook tampering) ----------------------------------------------
HOOK_DIR = Path(__file__).resolve().parent
PROTECTED_TAILS = (".claude/settings.json", ".claude/settings.local.json", ".codex/config.toml", ".codex/hooks.json",
                   ".gyra/policy.json")


def protected_paths(policy, extra=()):
    paths = {str(HOOK_DIR / n) for n in ("gyra_hook.py", "gyra_rules.py", "gyra_policy.py", "gyra_install.py")}
    paths.add(expand("~/.claude/settings.json"))
    paths.add(expand("~/.codex/config.toml"))
    paths.add(expand("~/.codex/hooks.json"))
    if policy.path:
        paths.add(str(policy.path.resolve()) if policy.path.exists() else expand(str(policy.path)))
    paths.update(policy.protect)
    paths.update(expand(p) for p in extra if p)
    return paths


def is_protected(file_path, cwd, paths):
    if not file_path:
        return False
    full = expand(file_path, cwd)
    try:
        real = os.path.realpath(full)
    except OSError:
        real = full
    for p in paths:
        if full == p or real == p or full.startswith(p.rstrip("/") + "/"):
            return True
    return any(full.endswith("/" + t) for t in PROTECTED_TAILS)


def command_mentions_protected(cmd, paths):
    """The shell command names a protected file (absolute, ~/ form, or the well-known settings tails)."""
    home = os.path.expanduser("~")
    needles = set(PROTECTED_TAILS)
    for p in paths:
        needles.add(p)
        if p.startswith(home + "/"):
            needles.add("~" + p[len(home):])
            needles.add("$HOME" + p[len(home):])
    return sorted(n for n in needles if n and n in cmd)


def main(argv):
    path = argv[1] if len(argv) > 1 else os.environ.get("GYRA_POLICY", str(Path.home() / ".gyra" / "policy.json"))
    try:
        data = json.loads(Path(path).read_text())
        warnings = validate(data)
    except (OSError, ValueError) as e:
        print("INVALID: %s" % e)
        return 1
    pol = Policy(path, data)
    for r in pol.rules:
        print("== rule %s (on %s, %s at >= %.2f)" % (r["id"], r["on"], r["action"], r["threshold"]))
        print(r["question"]["instructions"])
        if "criteria" in r["question"]:
            print("criteria:", json.dumps(r["question"]["criteria"]))
        print()
    for p in pol.patterns:
        print("== pattern %s (on %s, %s): /%s/" % (p["id"], p["on"], p["action"], p["regex"]))
    for w in warnings:
        print("WARNING:", w)
    print("OK: %d rules, %d patterns, %d protected paths (plus the built-in ones)" % (len(pol.rules), len(pol.patterns), len(pol.protect)))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
