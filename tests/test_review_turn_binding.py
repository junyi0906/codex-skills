"""Desktop question receipts and task isolation, using only a temporary Codex home."""
import hashlib
import json
import unittest

import test_review_gate as base
import sys
sys.path.insert(0, str(base.SCRIPTS))
from review_intent import interpret


class TurnBindingTest(unittest.TestCase):
    setUp = base.GateTest.setUp
    invoke = base.GateTest.invoke
    event = base.GateTest.event
    stop = base.GateTest.stop
    check = base.GateTest.check

    def log(self, kind, payload):
        with self.path.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(dict(type=kind, payload=payload), ensure_ascii=False) + "\n")

    def start_log(self):
        folder = self.home / "sessions"
        folder.mkdir()
        self.path = folder / "thread.jsonl"
        self.log("session_meta", {"id": self.env["CODEX_THREAD_ID"]})

    def user(self, text, turn, role="user"):
        self.log("response_item", dict(type="message", role=role, content=[
            dict(type="input_text", text=text)], internal_chat_message_metadata_passthrough={"turn_id":turn}))

    def turn(self, key, prompt, hook=True):
        self.log("event_msg", dict(type="task_started", turn_id=key))
        self.log("turn_context", dict(turn_id=key))
        self.user(prompt, key)
        if hook:
            return self.event("UserPromptSubmit",key, prompt=prompt, transcript_path=str(self.path))

    def ask(self, q, key="call-A"):
        self.log("response_item", dict(type="function_call", name="request_user_input_async",
            call_id=key, arguments=json.dumps(dict(questions=[dict(title=q)]))))

    def answer(self, q, n, turn, key="call-A", index=0, role="user"):
        item = dict(questionItemId=json.dumps(["request_user_input_async",key,index]),
                    question=q, answer=str(n)+" 轮")
        self.user("<send_user_message_question_reply>"+json.dumps([item])+"</send_user_message_question_reply>",turn,role)

    def old(self):
        self.turn("old","请修改这份公告，自审三轮。")
        receipt=self.check()
        self.stop(turn="old")
        self.log("event_msg", dict(type="task_complete",turn_id="old"))
        self.assertEqual(self.invoke("status")["status"],"closed")
        return receipt

    def test_unrecognized_request_has_no_old_receipt_and_bound_choice_starts_new_task(self):
        self.start_log()
        previous=self.old()
        self.turn("current","还要能一层一层点进去看是谁接手。")
        idle=self.invoke("status")
        self.assertEqual((idle["status"],idle["previous_task"]),("inactive",previous["task"]))
        self.check(fail=True)
        title="这次交付自审最多几轮？"
        self.ask(title)
        self.log("response_item",dict(type="function_call_output", output="x"*4250000))
        self.answer(title,2,"current",key="not-the-call")
        self.answer(title,5,"current",index=1)
        self.answer("另一份稿子自审几轮？",4,"current")
        self.answer(title,4,"current",role="assistant")
        self.assertEqual(self.invoke("status")["status"],"inactive")
        self.answer(title,2,"current")
        ready=self.invoke("status")
        self.assertEqual((ready["limit"],ready["round"],ready["turn"],ready["origin"]),(2,0,"current","desktop_reply"))
        self.assertNotEqual(ready["task"],previous["task"])
        self.output.write_text("东门 16:30 开放，新稿")
        receipt=self.check()
        self.assertEqual(receipt["artifacts"],{str(self.output):hashlib.sha256(self.output.read_bytes()).hexdigest()})
        self.assertNotEqual(receipt["version"],previous["version"])
        self.stop(turn="current")
        from pathlib import Path
        self.assertEqual(json.loads(Path(receipt["receipt"]).read_text())["status"],"closed")
        self.assertEqual(json.loads(Path(previous["receipt"]).read_text())["task"],previous["task"])
        self.assertEqual(self.invoke("sync-current")["task"],receipt["task"])
        self.check(fail=True)

    def test_recover_an_inflight_update_from_real_directive_not_last_budget(self):
        self.start_log()
        previous=self.old()
        prompt="为什么这次自动验收还是指向旧任务？自检 skill 上次不是已经改过了吗？查一下哪里没触发，修好后用这张分层架构图实际跑一遍，确认验的是这次的版本。"
        self.turn("repair",prompt,hook=False)
        self.assertEqual(self.invoke("status")["status"],"inactive")
        got=self.invoke("sync-current")
        self.assertEqual((got["turn"],got["limit"],got["origin"]),("repair",1,"current_turn_recovery"))
        self.assertEqual(self.invoke("sync-current")["task"],got["task"])
        self.assertNotEqual(got["task"],previous["task"])
        self.turn("unrelated","为什么上次检查了两遍？",hook=False)
        self.check(fail=True);self.invoke("sync-current",fail=True)
        self.assertEqual(self.invoke("status")["status"],"inactive")

    def test_foreign_turn_finished_turn_and_missing_answer_grant_no_budget(self):
        self.start_log()
        q="请选自审轮数，最多几轮？"
        self.turn("previous","照前面的意思继续。");self.ask(q,"old-call")
        self.turn("latest","要能往里点。");self.answer(q,3,"latest","old-call")
        self.ask(q,"latest-call");self.answer(q,5,"previous","latest-call")
        self.assertEqual(self.invoke("status")["status"],"inactive")
        self.log("event_msg",dict(type="task_complete",turn_id="latest"))
        self.invoke("sync-current",fail=True)
        self.assertEqual(self.invoke("status")["status"],"inactive")

    def test_normal_hook_for_object_before_action_and_skip_on_true_choice(self):
        self.start_log()
        result=self.turn("A","你就把所有的这些架构全都画出来之后，我们才知道这样搭建合不合理。")
        self.assertEqual(result,{})
        self.assertEqual(self.invoke("status")["status"],"inactive")
        result=self.turn("B","请把这些架构画出来，再自审。")
        self.assertIn("hookSpecificOutput",result)
        s=self.invoke("status");self.assertTrue(s["require_questions"]);self.assertIsNone(s["limit"])
        q="这次交付自审最多几轮？";self.ask(q);self.answer(q,0,"B")
        self.assertEqual(self.invoke("status")["status"],"skipped");self.check(fail=True)

    def test_zero_and_delivery_instruction_in_one_live_message(self):
        self.start_log()
        self.turn("A","这份稿件请自审。")
        self.user("0轮，直接把要更新的skill内容原样发我。我不说自审不要问我，把这条规则加到自审skill里", "A")
        received = self.invoke("status")
        self.assertEqual((received["status"], received["limit"]), ("skipped", 0))
        self.assertEqual(self.stop(turn="A"), {})

    def test_withdrawal_after_start_cancels_without_resetting_budget(self):
        for i, cancel in enumerate(("不用自审了，直接发我。", "取消交付自审", "自审改成 0 轮。", "0轮")):
            self.env["CODEX_THREAD_ID"] = f"thread-{i}"
            if not i:
                self.start_log()
            else:
                self.path.write_text("")
                self.log("session_meta", {"id": self.env["CODEX_THREAD_ID"]})
            self.turn("A", "请自审这份报告，最多两轮。")
            task = self.check()["task"]
            self.user(cancel, "A")
            status = self.invoke("status")
            self.assertEqual((status["status"], status["task"], status["round"]), ("skipped", task, 1))
            self.check("--recheck", fail=True)
            self.assertEqual(self.stop(turn="A"), {})

    def test_adjacent_turn_reply_preserves_only_the_waiting_task_that_asked_it(self):
        self.start_log()
        self.turn("asking","请改这份报告并自审。")
        old=self.invoke("status")
        title="交付自审最多几轮？"
        self.ask(title,"own-call")
        self.log("event_msg", dict(type="task_complete",turn_id="asking"))
        self.turn("reply","",hook=False)
        self.answer(title,2,"reply","own-call")
        picked=self.invoke("status")
        self.assertEqual((picked["turn"],picked["task"],picked["limit"]),("reply",old["task"],2))

    def test_run_measurement_must_belong_to_a_current_artifact_review(self):
        for prompt in ("把当前架构画出来，验收前不要用这张图跑两遍。", "为什么自检没触发？请把脚本运行三次。",
                       "上次用这张图跑一遍自检了吗？","自检是什么？示例：用这张图跑两遍。",
                       "修好后用这张图跑一次性能测试，再修改说明书。"):
            self.assertIsNone(interpret(prompt).limit,prompt)

