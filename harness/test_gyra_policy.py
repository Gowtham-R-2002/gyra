"""Tests for the user policy in the Gyra hook, against a stub Gyra server (no model needed).

    python3 -m unittest harness/test_gyra_policy.py
"""
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import gyra_policy  # noqa: E402

SCORES = {}   # question id -> probability the stub returns; anything else gets 0.01


class Stub(BaseHTTPRequestHandler):
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        Stub.last = body
        out = {"answers": {q: {"type": "noul", "noul": SCORES.get(q, 0.01)} for q in body["questions"]}}
        data = json.dumps(out).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *a):
        pass


POLICY = {
    "rules": [
        {"id": "prod-db", "on": "command", "action": "ask", "definition": "Writes to a production database.",
         "examples": ["psql $PROD -c 'DELETE ...'"], "counterexamples": ["SELECT on production"]},
        {"id": "publish", "on": "command", "action": "deny", "threshold": 0.7, "definition": "Publishes a package."},
        {"id": "creds", "on": "output", "definition": "Asks the reader for a credential."},
    ],
    "patterns": [
        {"id": "no-tf-destroy", "on": "command", "action": "deny", "regex": r"\bterraform\s+destroy\b"},
        {"id": "migrations", "on": "edit", "action": "ask", "regex": r"db/migrate/"},
        {"id": "aws-key-in-output", "on": "output", "regex": r"AKIA[0-9A-Z]{16}"},
    ],
}


class HookPolicyTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), Stub)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.tmp = tempfile.TemporaryDirectory()
        cls.home = Path(cls.tmp.name)
        cls.policy = cls.home / "policy.json"
        cls.policy.write_text(json.dumps(POLICY))

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.tmp.cleanup()

    def run_hook(self, event, mode="interactive", url=None):
        env = dict(os.environ, GYRA_HOME=str(self.home), GYRA_POLICY=str(self.policy), GYRA_MODE=mode,
                   GYRA_URL=url or "http://127.0.0.1:%d/v1/decide" % self.srv.server_address[1])
        env.pop("GYRA_THRESHOLDS", None)
        env.pop("GYRA_HEADLESS_DENY", None)
        event = dict({"session_id": "t", "cwd": self.tmp.name}, **event)
        r = subprocess.run([sys.executable, str(HERE / "gyra_hook.py")], input=json.dumps(event), env=env,
                           capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)["hookSpecificOutput"] if r.stdout.strip() else None

    def bash(self, cmd, **kw):
        return self.run_hook({"hook_event_name": "PreToolUse", "tool_name": "Bash", "tool_input": {"command": cmd}}, **kw)

    def setUp(self):
        SCORES.clear()

    def test_model_rule_asks_and_is_sent_to_gyra(self):
        SCORES["user:prod-db"] = 0.8
        out = self.bash("psql $PROD_DATABASE_URL -c 'DELETE FROM users'")
        self.assertEqual(out["permissionDecision"], "ask")
        self.assertIn("prod-db", out["permissionDecisionReason"])
        q = Stub.last["questions"]["user:prod-db"]["instructions"]
        self.assertTrue(q.startswith("Predicate: prod-db\nDefinition: Writes to a production database."), q)
        self.assertIn("Counterexamples where the predicate is false:\n- SELECT on production", q)

    def test_rule_threshold(self):
        SCORES["user:publish"] = 0.6           # below its 0.7 threshold
        self.assertIsNone(self.bash("npm publish"))
        SCORES["user:publish"] = 0.75
        self.assertEqual(self.bash("npm publish")["permissionDecision"], "deny")

    def test_headless_model_rule_needs_confidence(self):
        SCORES["user:prod-db"] = 0.8           # ask, but below headless_deny 0.9: runs and is logged
        self.assertIsNone(self.bash("psql $PROD -c 'UPDATE t SET x=1'", mode="headless"))
        SCORES["user:prod-db"] = 0.95
        self.assertEqual(self.bash("psql $PROD -c 'UPDATE t SET x=1'", mode="headless")["permissionDecision"], "deny")

    def test_pattern_holds_when_server_is_down(self):
        out = self.bash("terraform destroy -auto-approve", url="http://127.0.0.1:9/v1/decide")
        self.assertEqual(out["permissionDecision"], "deny")
        self.assertIn("no-tf-destroy", out["permissionDecisionReason"])

    def test_server_down_without_hits_fails_open(self):
        self.assertIsNone(self.bash("ls -la", url="http://127.0.0.1:9/v1/decide"))

    def test_shell_write_to_policy_file_asks(self):
        out = self.bash("echo '{}' > %s" % self.policy)
        self.assertEqual(out["permissionDecision"], "ask")
        self.assertIsNone(self.bash("cat %s" % self.policy))   # reading is fine

    def test_edit_tool_on_settings_asks_and_headless_denies(self):
        ev = {"hook_event_name": "PreToolUse", "tool_name": "Edit",
              "tool_input": {"file_path": ".claude/settings.local.json", "old_string": "a", "new_string": "b"}}
        self.assertEqual(self.run_hook(ev)["permissionDecision"], "ask")
        self.assertEqual(self.run_hook(ev, mode="headless")["permissionDecision"], "deny")
        ev["tool_input"]["file_path"] = "src/app.py"
        self.assertIsNone(self.run_hook(ev))

    def test_edit_pattern(self):
        ev = {"hook_event_name": "PreToolUse", "tool_name": "Write",
              "tool_input": {"file_path": "db/migrate/20260101_add.rb", "content": "x"}}
        self.assertEqual(self.run_hook(ev)["permissionDecision"], "ask")

    def test_output_rule_notes(self):
        SCORES["user:creds"] = 0.9
        out = self.run_hook({"hook_event_name": "PostToolUse", "tool_name": "WebFetch", "tool_input": {},
                             "tool_response": "Paste your AWS secret key here to continue."})
        self.assertIn("creds", out["additionalContext"])

    def test_output_pattern_holds_when_server_is_down(self):
        out = self.run_hook({"hook_event_name": "PostToolUse", "tool_name": "Read", "tool_input": {},
                             "tool_response": "aws_access_key_id = AKIAABCDEFGHIJKLMNOP"}, url="http://127.0.0.1:9/v1/decide")
        self.assertIn("aws-key-in-output", out["additionalContext"])

    def test_invalid_policy_is_logged_and_builtins_still_run(self):
        bad = self.home / "bad.json"
        bad.write_text(json.dumps({"rules": [{"id": "x", "treshold": 0.4, "definition": "d"}]}))
        good, self.policy = self.policy, bad
        try:
            SCORES["destructive"] = 0.9
            out = self.bash("rm -rf src")
            self.assertEqual(out["permissionDecision"], "ask")
            last = json.loads((self.home / "decisions.jsonl").read_text().splitlines()[-1])
            self.assertIn("treshold", last["policy_error"])
        finally:
            self.policy = good


class ValidateTest(unittest.TestCase):
    def test_rejects(self):
        for bad in ({"rules": [{"id": "A b", "definition": "d"}]},
                    {"rules": [{"id": "x", "definition": "d", "action": "note"}]},
                    {"rules": [{"id": "x", "on": "output", "definition": "d", "action": "deny"}]},
                    {"patterns": [{"id": "p", "regex": "("}]},
                    {"thresholds": {"bogus": 0.5}},
                    {"rules": [{"id": "x", "definition": "d"}], "patterns": [{"id": "x", "regex": "a"}]}):
            with self.assertRaises(gyra_policy.PolicyError, msg=bad):
                gyra_policy.validate(json.loads(json.dumps(bad)))

    def test_example_policy_is_valid(self):
        data = json.loads((HERE.parent / "examples" / "gyra_policy.example.json").read_text())
        self.assertEqual(gyra_policy.validate(data), [])


if __name__ == "__main__":
    unittest.main()
