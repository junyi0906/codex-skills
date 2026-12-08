"""Exercise the actual commands with isolated Codex homes and simulated hook events."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SCRIPTS = Path(__file__).resolve().parents[1] / "skills/review-and-refine/scripts"
GATE = SCRIPTS / "review_gate.py"
INSTALL = SCRIPTS / "install_hooks.py"


@unittest.skipUnless(os.name == "posix", "the optional local hook uses POSIX file locking")
class GateTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.home = self.root / "user home"
        self.home.mkdir()
        self.env = dict(os.environ, CODEX_HOME=str(self.home), CODEX_THREAD_ID="thread-one")
        self.output = self.root / "公告.md"
        self.output.write_text("东门 16:30 开放", encoding="utf-8")

    def invoke(self, *args, body="", fail=False, program=GATE):
        r = subprocess.run([sys.executable, "-IB", str(program), *args], env=self.env, cwd=self.root,
                           input=body, encoding="utf-8", capture_output=True, timeout=10)
        self.assertNotIn("Traceback", r.stderr)
        if fail:
            self.assertNotEqual(r.returncode, 0, r.stdout)
            return r.stderr
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout) if program == GATE else r.stdout

    def event(self, name, turn="A", **data):
        obj = dict(hook_event_name=name, session_id=self.env["CODEX_THREAD_ID"], turn_id=turn, **data)
        return self.invoke("hook", body=json.dumps(obj))

    def start(self, prompt="请修改公告，最多自审 2 轮。", turn="A", **kwargs):
        return self.event("UserPromptSubmit", turn, prompt=prompt, **kwargs)

    def stop(self, text="已完成，全部通过。", turn="A"):
        return self.event("Stop", turn, last_assistant_message=text)

    def check(self, *args, **kwargs):
        return self.invoke("check", str(self.output), "--need", "16:30", *args, **kwargs)

    def test_consultation_and_zero(self):
        for p in ("hook是什么意思", "交付自审怎么用？", "只给意见，不要改文章", "如何做 PPT？"):
            self.assertEqual(self.start(p), {})
            self.assertEqual(self.stop(), {})
        self.start("请写文章，自审 0 轮。")
        self.check(fail=True)
        self.assertEqual(self.stop(), {})
        self.assertEqual(self.invoke("status")["status"], "skipped")

    def test_ambiguous_old_and_negated_choices_do_not_authorize_review(self):
        for i, prompt in enumerate(("以前自审 4 轮，这次帮我改通知。", "不要跳过自审，帮我写通知。",
                                    "把自审 3 轮改成 1 轮，重写通知。", "请改通知，尚未决定是否跳过自审。",
                                    "自审 6 轮，写一篇文章。", "请写一篇文章，最多自审 1 到 5 轮")):
            self.start(prompt, str(i))
            self.assertEqual(self.invoke("status")["status"], "waiting", prompt)
        self.start("请修复公告，最多 2 轮", "valid")
        self.assertEqual(self.invoke("status")["limit"], 2)

    def test_selection_is_not_inferred_or_reused(self):
        self.start("请写一篇文章。")
        self.assertEqual(self.invoke("status")["status"], "waiting")
        self.assertEqual(self.stop("你选几轮？"), {})
        self.start("3 轮", turn="B")
        self.assertEqual(self.invoke("status")["limit"], 3)
        self.check()
        self.stop(turn="B")
        self.start("请再写一篇文章", turn="C")
        self.assertIsNone(self.invoke("status")["limit"])
        self.assertEqual(self.stop(turn="C")["decision"], "block")
        self.assertNotIn("decision", self.stop(turn="C"))

    def test_desktop_answer_is_scoped_to_the_active_user_turn(self):
        d = self.home / "sessions"
        d.mkdir()
        transcript = d / "test.jsonl"
        self.start("请写一篇公告", transcript_path=str(transcript))
        def reply(n, role):
            answer = json.dumps([{"question": "自审几轮？", "answer": "%d 轮" % n}], ensure_ascii=False)
            msg = "<send_user_message_question_reply>\n" + answer + "\n</send_user_message_question_reply>"
            return {"type": "response_item", "payload": {"role": role, "type": "message",
                    "content": [{"type": "input_text", "text": msg}]}}
        events = [{"type": "turn_context", "payload": {"turn_id": "other"}}, reply(5, "user"),
                  {"type": "turn_context", "payload": {"turn_id": "A"}}, reply(4, "assistant")]
        transcript.write_text("".join(json.dumps(x) + "\n" for x in events))
        self.check(fail=True)
        with transcript.open("a") as f:
            f.write(json.dumps(reply(2, "user")) + "\n")
        self.assertEqual(self.check()["limit"], 2)

    def test_claim_without_execution_is_not_evidence_or_an_endless_loop(self):
        self.start()
        for _ in range(2):
            self.assertEqual(self.stop()["decision"], "block")
        self.assertNotIn("decision", self.stop())
        self.assertEqual(self.invoke("status")["status"], "incomplete")
        self.assertEqual(self.stop(), {})

    def test_file_version_invalidates_a_real_receipt(self):
        self.start()
        self.assertEqual(self.check()["status"], "verified")
        self.output.write_text("东门 16:30 开放，新增一条说明")
        self.assertEqual(self.stop()["decision"], "block")
        self.assertEqual(self.invoke("status")["status"], "stale")
        self.assertEqual(self.check("--recheck")["round"], 1)
        self.assertNotIn("decision", self.stop())
        self.assertEqual(self.invoke("status")["status"], "closed")
        self.check("--next", fail=True)

    def test_peer_ticket_is_single_use_and_requires_another_agent(self):
        self.start("请修改公告，需要独立评审，自审 1 轮")
        self.check(fail=True)
        ticket = self.check("--peer")["ticket"]
        def receipt(agent, value):
            self.event("SubagentStop", "Z", agent_id=agent, last_assistant_message=value)
        code = self.invoke("identify", str(self.output))["review_code"]
        good = "RR %s PASS %s 第一句明确写了东门在十六点三十分开放，符合场地确认。" % (ticket, code)
        receipt("thread-one", good)
        receipt("second", good.replace(ticket, "a"*24))
        receipt("second", good.replace(code, "b"*24))
        receipt("second", good.replace(code + " ", ""))
        self.assertEqual(self.invoke("status")["status"], "peer_pending")
        receipt("second", good)
        receipt("second", good.replace("PASS", "FAIL"))
        self.assertEqual(self.invoke("status")["status"], "verified")
        self.assertNotIn("decision", self.stop())

    def test_reviewer_rejection_cannot_be_overwritten(self):
        self.start()
        ticket = self.check("--peer")["ticket"]
        message = "RR %s FAIL 第一句要求十六点半从东门入场，原始资料仅允许西门。" % ticket
        for text in (message, message.replace("FAIL", "PASS")):
            self.event("SubagentStop", agent_id="other", last_assistant_message=text)
        self.assertEqual(self.invoke("status")["status"], "failed")
        self.assertEqual(self.stop()["decision"], "block")

    def test_round_cap_and_locked_expectations(self):
        self.start("请修改公告，最多自审 1 轮")
        self.output.write_text("错误时间")
        self.check(fail=True)
        self.invoke("check", str(self.output), "--need", "错误", "--recheck", fail=True)
        self.check("--recheck", fail=True)
        self.check("--next", fail=True)
        self.assertNotIn("decision", self.stop())
        self.assertEqual(self.invoke("status")["status"], "incomplete")

    def test_next_round_only_after_recheck_and_no_stall_loop(self):
        self.start("请修改公告，自审 5 轮")
        self.output.write_text("错误时间")
        for flags in [(), ("--recheck",), ("--next",), ("--recheck",)]:
            self.check(*flags, fail=True)
        self.assertTrue(self.invoke("status")["stalled"])
        self.assertNotIn("decision", self.stop())

    def test_chat_body_changes_or_empty_text_do_not_pass(self):
        self.start()
        args = ["check", "--chat", "--need", "西门"]
        self.invoke(*args, body="西门仅限员工")
        self.assertEqual(self.stop("西门面向公众")["decision"], "block")
        self.invoke(*args, "--recheck", body="西门仅限员工")
        self.stop("西门仅限员工\n---\n自审 1 轮。")
        self.assertEqual(self.invoke("status")["status"], "closed")

    def test_case_inputs_are_pinned_and_cannot_use_self_comparison(self):
        self.start()
        left, right = self.root / "truth.json", self.root / "result.json"
        left.write_text('{"门":"东"}')
        right.write_text('{"门":"西"}')
        args = ["--cases", str(left), str(right)]
        self.check(*args, fail=True)
        left.write_bytes(right.read_bytes())
        self.check(*args, "--recheck", fail=True)
        left.write_text('{"门":"东"}')
        right.write_bytes(left.read_bytes())
        self.check(*args, "--recheck")
        right.unlink()
        self.assertEqual(self.stop()["decision"], "block")

    def test_old_measurements_and_a_changed_expected_file_are_not_current_evidence(self):
        a, b = self.root / "expected.json", self.root / "actual.json"
        for f in (a, b):
            f.write_text('{"门":"东"}')
        os.utime(b, (1, 1))
        self.start()
        args = ["--cases", str(a), str(b)]
        self.assertIn("早于", self.check(*args, fail=True))
        b.write_bytes(a.read_bytes())
        self.check(*args, "--recheck")
        a.write_text('{"门":"西"}')
        self.assertNotIn("decision", self.stop("自审受阻"))
        self.assertEqual(self.invoke("status")["status"], "incomplete")

    def test_unittest_must_actually_run_and_changes_invalidate_the_receipt(self):
        self.start()
        suite = self.root / "suite"
        suite.mkdir()
        (suite / "test_case.py").write_text("import unittest\n")
        args = ["--suite", str(suite)]
        self.check(*args, fail=True)
        self.start("请更新文档，最多自审 2 轮", turn="B")
        (suite / "test_case.py").write_text(
            "import unittest\nfrom pathlib import Path\nclass T(unittest.TestCase):\n"
            "    def test_file(self): self.assertIn('16:30', Path('公告.md').read_text())\n")
        self.assertIn("运行 1 个测试", self.check(*args)["counts"])
        (suite / "test_more.py").write_text("import unittest\n")
        self.assertEqual(self.stop(turn="B")["decision"], "block")

    def test_session_isolation_and_private_log(self):
        self.start()
        self.check()
        self.env["CODEX_THREAD_ID"] = "different"
        self.assertEqual(self.invoke("status")["status"], "inactive")
        log = next(self.home.rglob("events.jsonl"))
        self.assertNotIn("东门", log.read_text())
        self.assertNotIn("16:30", log.read_text())
        self.assertEqual(log.stat().st_mode & 0o077, 0)

    def test_installer_is_repeatable_and_preserves_existing_configuration(self):
        path = self.home / "hooks.json"
        existing = {"description": "other", "hooks": {"Stop": [{"hooks": [
            {"type": "command", "command": "echo other"}]}]}}
        path.write_text(json.dumps(existing))
        self.invoke("install", program=INSTALL)
        first = path.read_bytes()
        self.invoke("install", program=INSTALL)
        self.assertEqual(path.read_bytes(), first)
        self.assertEqual(len(json.loads(first)["hooks"]["Stop"]), 2)
        self.invoke("remove", program=INSTALL)
        self.assertEqual(json.loads(path.read_bytes()), existing)
        self.assertFalse((self.home / "config.toml").exists())
        for broken in ('{', '{"hooks": {}, "hooks": {}}'):
            path.write_text(broken)
            self.invoke("install", program=INSTALL, fail=True)
            self.assertEqual(path.read_text(), broken)
