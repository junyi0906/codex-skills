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
        # The CLI (unlike hooks) may need the user's local renderer packages.
        render = args[0] == "check" and any(str(v).endswith(".svg") for v in args)
        r = subprocess.run([sys.executable, "-B" if render else "-IB", str(program), *args], env=self.env, cwd=self.root,
                           input=body, encoding="utf-8", capture_output=True, timeout=30 if render else 10)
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
        for prompt in ("以前自审 4 轮，这次帮我改通知。", "请改通知，尚未决定是否跳过自审。",
                       "把要更新的skill内容再发我一遍", "请修复公告，最多 2 轮"):
            self.assertEqual(self.start(prompt), {})
            self.assertEqual(self.stop(), {})
            self.assertEqual(self.invoke("status")["status"], "inactive")
        for i, prompt in enumerate(("不要跳过自审，帮我写通知。", "请自审，3 轮或 1 轮，重写通知。",
                                    "自审 6 轮，写一篇文章。", "请写一篇文章，最多自审 1 到 5 轮")):
            self.start(prompt, str(i))
            self.assertEqual(self.invoke("status")["status"], "waiting", prompt)
        self.start("请修复公告，自审最多 2 轮", "valid")
        self.assertEqual(self.invoke("status")["limit"], 2)

    def test_selection_is_not_inferred_or_reused(self):
        self.start("请写一篇文章，并自审。")
        self.assertEqual(self.invoke("status")["status"], "waiting")
        self.assertEqual(self.stop("你选几轮？"), {})
        self.start("3 轮", turn="B")
        self.assertEqual(self.invoke("status")["limit"], 3)
        self.check()
        self.stop(turn="B")
        self.start("请再写一篇文章", turn="C")
        self.assertEqual(self.invoke("status")["status"], "inactive")
        self.assertEqual(self.stop(turn="C"), {})
        self.start("请自审这篇文章", turn="C2")
        self.assertIsNone(self.invoke("status")["limit"])
        self.assertEqual(self.stop(turn="C2")["decision"], "block")
        self.assertNotIn("decision", self.stop(turn="C2"))
        self.assertEqual(self.start("0轮，直接原样发我。", turn="D"), {})
        self.assertEqual(self.invoke("status")["status"], "skipped")
        self.assertEqual(self.stop(turn="D"), {})

    def test_desktop_answer_is_scoped_to_the_active_user_turn(self):
        d = self.home / "sessions"
        d.mkdir()
        transcript = d / "test.jsonl"
        self.start("请写一篇公告，然后自审。", transcript_path=str(transcript))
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
        good = "RR %s PASS %s " % (ticket, code) + json.dumps(
            {"@1": dict(at="第一句", answer="东门 16:30 开放", basis="开放地点和时间与场地确认一致", verdict="PASS")})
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

    def test_drawing_needs_answers_from_the_drawing_even_if_the_checklist_passes(self):
        diagram, notes = self.root / "图.svg", self.root / "附录.md"
        def draw(label):
            diagram.write_text('<svg xmlns="http://www.w3.org/2000/svg" width="500" height="130">'
                '<desc>沿用原目的</desc><text x="20" y="40">开始</text>'
                '<line x1="70" y1="35" x2="178" y2="35" stroke="black" stroke-width="2"/>'
                '<text x="200" y="40">' + label + '</text></svg>')
        draw("询问用途")
        notes.write_text("沿用原目的")
        self.start("还是不太看的懂，再生成一张全局的思维导图给我，我看下整个消息和处理的流转到底是怎么走的。请自审。")
        self.start("2 轮", "B")
        files = [str(diagram), str(notes)]
        old = ["check", *files, "--need", "开始", "--need-in", str(notes), "沿用原目的"]
        self.assertTrue(self.invoke("status")["require_questions"])
        self.assertIn("--questions", self.invoke(*old, fail=True))
        self.assertEqual(self.invoke("status")["round"], 0)
        expected, observed = self.root / "问题.json", self.root / "实测.json"
        task = "已确认用途时怎样处理"
        expected.write_text(json.dumps({task: {"target": str(diagram), "expect": "已有用途时沿用原目的",
                                               "route": ["开始", "已有用途时沿用原目的"]}}))
        def observe(answer, at, path=diagram):
            version = self.invoke("identify", str(path))["review_code"]
            observed.write_text(json.dumps({task: dict(answer=answer, at=at, version=version)}))
        flags = [*old, "--questions", str(expected), str(observed)]
        observe("已有用途时沿用原目的", "沿用原目的")
        self.assertIn("指定成品", self.invoke(*flags, fail=True))  # Only in metadata and notes.
        draw("已有用途时沿用原目的")
        self.assertIn("版本不符", self.invoke(*flags, "--recheck", fail=True))
        draw("已有用途时沿用原目的")
        notes.write_text("附录未提供处理方式")
        observe("已有用途时沿用原目的", "已有用途时沿用原目的")
        self.assertIn("必含内容缺失", self.invoke(*flags, "--next", fail=True))
        notes.write_text("沿用原目的")
        observe("已有用途时沿用原目的", "已有用途时沿用原目的")
        self.assertEqual(self.invoke(*flags, "--recheck")["status"], "verified")
        self.assertNotIn("decision", self.stop(turn="B"))

    def test_new_questions_can_be_added_without_weakening_existing_decisions(self):
        self.start()
        self.output.write_text("十六时半开放。入口在东门。")
        a, b = self.root / "q.json", self.root / "answers.json"
        code = self.invoke("identify", str(self.output))["review_code"]
        q = {"时间": {"target": str(self.output), "expect": "十六时半开放"}}
        answers = {"时间": dict(answer="十六时半开放", at="十六时半开放", version=code)}
        def write():
            a.write_text(json.dumps(q))
            b.write_text(json.dumps(answers))
        flags = ["check", str(self.output), "--questions", str(a), str(b)]
        write()
        self.assertEqual(self.invoke(*flags)["status"], "verified")
        self.assertIn("原问题", self.invoke("check", str(self.output), "--peer", "--recheck", fail=True))
        q["入口"] = {"target": str(self.output), "expect": "入口在东门"}
        write()
        self.assertIn("漏项", self.invoke(*flags, "--recheck", fail=True))
        q["时间"]["expect"] = "十七时"
        write()
        self.assertIn("原问题", self.invoke(*flags, "--next", fail=True))
        q["时间"]["expect"] = "十六时半开放"
        answers["入口"] = dict(answer="入口在西门", at="入口在东门", version=code)
        write()
        self.assertIn("决定与预期不符", self.invoke(*flags, "--next", fail=True))
        answers["入口"]["answer"] = "入口在东门"
        write()
        self.assertEqual(self.invoke(*flags, "--recheck")["round"], 2)
        self.assertEqual(self.invoke("status")["counts"], ["从指定成品核对 2 个接手问题"])
        b.write_text("{}")
        self.assertEqual(self.invoke("status")["status"], "stale")

    def test_chat_question_uses_this_body_and_names_a_delivered_target(self):
        self.start()
        a, b = self.root / "q.json", self.root / "answers.json"
        text = "新规则从周五起执行。"
        code = self.invoke("identify", "--chat", body=text)["review_code"]
        def target(name):
            a.write_text(json.dumps({"新规何时执行": dict(target=name, expect="新规则从周五起执行")}))
        target("附件.md")
        b.write_text(json.dumps({"新规何时执行": dict(answer="新规则从周五起执行", at="新规则从周五起执行", version=code)}))
        cmd = ["check", "--chat", "--questions", str(a), str(b)]
        self.assertIn("未列在", self.invoke(*cmd, body=text, fail=True))
        target("@chat")
        self.assertEqual(self.invoke(*cmd, body=text)["status"], "verified")
        self.assertNotIn("decision", self.stop(text))

    def test_claim_with_only_a_question_label_or_a_negated_answer_needs_a_reader(self):
        self.start()
        self.output.write_text("谁来接单？\n不能沿用原负责人。")
        a, b = self.root / "q.json", self.root / "a.json"
        q = "原负责人已有有效指派，此次谁接单"
        chosen = "沿用原负责人"
        a.write_text(json.dumps({q: dict(target=str(self.output), expect=chosen)}))
        code = self.invoke("identify", str(self.output))["review_code"]
        cmd = ["check", str(self.output), "--questions", str(a), str(b)]
        def answer(at):
            b.write_text(json.dumps({q: dict(answer=chosen, at=at, version=code)}))
        answer("谁来接单？")
        self.assertIn("直接给出决定", self.invoke(*cmd, fail=True))
        answer("沿用原负责人")
        self.assertIn("直接给出决定", self.invoke(*cmd, "--recheck", fail=True))
        self.output.write_text("沿用原负责人。")
        code = self.invoke("identify", str(self.output))["review_code"]
        answer("沿用原负责人")
        pending = self.invoke(*cmd, "--next", "--peer")
        self.assertEqual(pending["status"], "peer_pending")
        self.assertIn("标准发生变化", self.invoke(*cmd, "--recheck", fail=True))
        self.assertEqual(self.invoke("status")["status"], "stale")
        self.event("SubagentStop", agent_id="reader", last_assistant_message=
                   "RR %s FAIL 第二句明确禁止沿用原负责人，原题所需的分支在这里缺失。" % pending["ticket"])
        self.assertEqual(self.invoke("status")["status"], "stale")  # the retired ticket cannot be reused

    def test_wait_for_purpose_and_resume_a_plain_answer_including_an_imperative(self):
        question = "是给学员找教室，还是给夜班前台处理已经签到的人？"
        for reply in ("供夜班前台处理已签到学员", "请画给夜班前台用的流程图"):
            self.env["CODEX_THREAD_ID"] = reply
            self.start("请绘制调课流程图，自审一轮")
            initial = self.invoke("status")
            self.invoke("clarify", question)
            self.assertNotIn("decision", self.stop(question))
            self.assertEqual(self.invoke("status")["retry"], 0)
            self.invoke("resume", fail=True)
            self.start(reply, "B")
            self.check(fail=True)
            self.assertEqual(self.stop("自审通过", turn="B")["decision"], "block")
            resumed = self.invoke("resume")
            self.assertEqual([resumed[k] for k in ("task", "limit", "round", "retry")],
                             [initial["task"], 1, 0, 0])
            self.assertTrue(resumed["require_questions"])
            self.assertEqual(self.stop(turn="B")["decision"], "block")
            self.invoke("resume", fail=True)

    def test_known_scope_reply_invalidates_prior_acceptance_and_unrelated_work_gets_own_budget(self):
        self.start()
        self.check()
        q = "读者要据此订票还是办理入住？"
        self.invoke("clarify", q)
        def response(question, text):
            return "<send_user_message_question_reply>" + json.dumps([dict(question=question,answer=text)]) + "</send_user_message_question_reply>"
        self.start(response("自审几轮？", "5"), "B")
        self.assertEqual(self.invoke("status")["status"], "clarifying")
        self.start(response(q, "办理入住"), "C")
        self.assertTrue(self.invoke("status")["reply_received"])
        self.assertEqual(self.invoke("resume")["status"], "stale")
        self.assertEqual(self.stop(turn="C")["decision"], "block")
        self.assertEqual(self.check("--recheck")["round"], 1)
        old = self.invoke("status")
        self.invoke("clarify", "办入住要带什么？")
        self.start("另外请写一份消防公告。", "D")
        new = self.invoke("resume", "--new-task")
        self.assertEqual(new, {"status": "inactive", "previous_task": old["task"]})
        self.assertEqual(self.stop(turn="D"), {})

    def test_desktop_scope_answer_reads_only_a_new_user_reply_to_the_registered_question(self):
        path = self.home / "sessions" / "local.jsonl"
        path.parent.mkdir()
        q = "给乘客看还是给站务员操作？"
        def item(role, question):
            wrapped = "<send_user_message_question_reply>" + json.dumps([dict(question=question, answer="站务员")]) + "</send_user_message_question_reply>"
            return json.dumps(dict(type="response_item", payload=dict(role=role,content=[dict(type="input_text",text=wrapped)]))) + "\n"
        path.write_text(json.dumps(dict(type="turn_context", payload=dict(turn_id="A"))) + "\n" + item("user",q))
        self.start(transcript_path=str(path))
        self.invoke("clarify", q)
        with path.open("a") as f:
            f.write(item("assistant",q) + item("user","另一个问题"))
        self.assertEqual(self.invoke("status")["status"], "clarifying")
        with path.open("a") as f:
            f.write(item("user",q))
        self.assertTrue(self.invoke("status")["reply_received"])
        result = self.invoke("resume")
        self.assertEqual((result["status"], result["round"], result["limit"]), ("ready",0,2))

    def test_unresolved_desktop_answer_cannot_resume_even_if_nonempty(self):
        q = "给队员找替换场地，还是给场馆值班人处理预约？"
        wait = "还没定，我先问场馆。请等我确认用途再验收。"
        def wrapped(answer):
            return "<send_user_message_question_reply>" + json.dumps([dict(question=q, answer=answer)]) + "</send_user_message_question_reply>"
        for channel in ("hook", "transcript"):
            self.env["CODEX_THREAD_ID"] = channel
            path = self.home / "sessions" / (channel + ".jsonl")
            path.parent.mkdir(exist_ok=True)
            path.write_text(json.dumps(dict(type="turn_context",payload=dict(turn_id="A"))) + "\n")
            def submit(answer):
                if channel == "hook":
                    self.start(wrapped(answer), "B")
                else:
                    with path.open("a") as f:
                        f.write(json.dumps(dict(type="event_msg", payload=dict(type="user_message",message=wrapped(answer)))) + "\n")
            self.start(transcript_path=str(path))
            self.invoke("clarify", q)
            submit(wait)
            result = self.invoke("status")
            self.assertEqual((result["status"], result["reply_received"], result["wait_requested"]), ("clarifying", True, True))
            self.assertIn("等待确认", self.invoke("resume", fail=True))
            self.check(fail=True)
            submit("给场馆值班人处理预约")
            self.assertFalse(self.invoke("status")["wait_requested"])
            self.assertEqual(self.invoke("resume")["status"], "ready")
            self.assertEqual(self.check()["round"], 1)
