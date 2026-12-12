"""Adversarial and positive controls. Temporary files and private, simulated hook events only."""
import json
from pathlib import Path
import sys
import unittest

import test_review_gate as base

sys.path.insert(0, str(base.SCRIPTS))


class EvidenceTest(unittest.TestCase):
    setUp = base.GateTest.setUp
    invoke = base.GateTest.invoke
    event = base.GateTest.event
    stop = base.GateTest.stop
    check = base.GateTest.check
    start = base.GateTest.start

    def questions(self, expected, observed):
        a, b = self.root / "q.json", self.root / "a.json"
        a.write_text(json.dumps(expected))
        b.write_text(json.dumps(observed))
        return ["--questions", str(a), str(b)]

    def test_add_targets_and_requirements_without_moving_the_original_goal(self):
        self.start()
        first = self.check()
        extra = self.root / "操作卡.md"
        extra.write_text("前台在 A201 核对")
        cmd = ["check", str(self.output), str(extra), "--need", "16:30", "--need-in", str(extra), "A201"]
        got = self.invoke(*cmd, "--recheck")
        self.assertEqual((got["status"], got["round"], len(got["artifacts"])), ("verified", 1, 2))
        self.assertEqual(json.loads(Path(first["receipt"]).read_text())["status"], "stale")
        self.invoke("check", str(extra), "--need", "A201", "--next", fail=True)
        self.assertNotEqual(self.invoke("status")["status"], "verified")
        self.invoke(*cmd, "--next", "--reject", "周日")
        self.invoke(*cmd, "--recheck", fail=True)
        self.assertNotEqual(self.invoke("status")["status"], "verified")
        self.invoke(*cmd, "--recheck", "--reject", "周日")
        self.stop()
        self.assertEqual(self.invoke("status")["status"], "closed")

    def test_rejected_expansion_does_not_retain_or_restore_old_pass(self):
        self.start()
        first = self.check()
        self.invoke("check", str(self.output), "missing.md", "--need", "16:30", "--recheck", fail=True)
        self.assertNotEqual(self.invoke("status")["status"], "verified")
        self.assertEqual(json.loads(Path(first["receipt"]).read_text())["status"], "stale")
        self.check("--recheck", fail=True)
        self.stop()
        self.assertNotEqual(self.invoke("status")["status"], "closed")

    def test_new_need_cannot_be_satisfied_by_an_appendix(self):
        self.start()
        self.check()
        extra = self.root / "说明.md"
        extra.write_text("地址是 A201")
        cmd = ["check", str(self.output), str(extra), "--need", "16:30", "--need", "A201",
               "--need-in", str(extra), "地址"]
        self.assertIn("必含内容缺失", self.invoke(*cmd, "--recheck", fail=True))
        self.output.write_text("东门 16:30 开放，去 A201")
        self.assertEqual(self.invoke(*cmd, "--next")["status"], "verified")

    def test_requirements_from_task_apply_before_using_authors_checklist(self):
        self.start("写两份文件，给员工的通知、给前台的操作卡，交付前自审两轮。")
        self.check(fail=True)
        self.assertEqual(self.invoke("status")["round"], 0)
        extra = self.root / "操作卡.md"
        extra.write_text("核对预约号")
        cmd = ["check", str(self.output), str(extra), "--need", "16:30"]
        self.invoke(*cmd, fail=True)
        self.assertEqual(self.invoke(*cmd, "--need-in", str(extra), "预约号")["status"], "verified")

    def test_scope_is_derived_from_explicit_list_and_covered_item_by_item(self):
        self.start("写一份通知，必须包含开门时间、入口和退票方式。自审一轮。")
        self.output.write_text("十六时开放。东门进场。请到前台退票。")
        self.invoke("check", str(self.output), "--need", "十六时", fail=True)
        v = self.invoke("identify", str(self.output))["review_code"]
        rows, answers = {}, {}
        for source, sentence in (("开门时间", "十六时开放"), ("入口", "东门进场"), ("退票方式", "请到前台退票")):
            rows[source] = dict(target=str(self.output), expect=sentence, source=source)
            answers[source] = dict(answer=sentence, at=sentence, version=v)
            if len(rows) == 2:
                self.invoke("check", str(self.output), *self.questions(rows, answers), fail=True)
        self.assertEqual(self.invoke("check", str(self.output), *self.questions(rows, answers))["status"], "verified")

    def test_deferral_and_side_questions_do_not_count_as_answers(self):
        self.start()
        self.invoke("clarify", "这份通知是给员工还是给前台？")
        for i, text in enumerate(("还没定，等我确认。", "你之前查了什么资料？", "前台有多少人？", "谢谢", "先等等", "我问一下前台", "前台下班了", "通知现在的进度", "我没有确认前台")):
            self.start(text, f"side{i}")
            self.invoke("resume", fail=True)
            self.assertTrue(self.invoke("status")["wait_requested"])
        self.start("给前台使用。", "next")
        self.assertEqual(self.invoke("resume")["status"], "ready")
        self.invoke("clarify", "使用哪一份数据？")
        self.start("这件事你自己决定。", "another")
        self.assertEqual(self.invoke("resume")["status"], "ready")
        self.invoke("clarify", "选择哪一项？")
        self.start("不用自审了，直接发我。", "cancel")
        self.assertEqual(self.invoke("status")["status"], "skipped")
        self.assertEqual(self.stop(turn="cancel"), {})

    def test_same_turn_user_cancellation_and_no_negated_cancellation(self):
        self.start()
        self.check()
        self.start("不要取消自审")
        self.assertEqual(self.invoke("status")["status"], "verified")
        self.start("不用自审了，直接发我。")
        self.assertEqual(self.invoke("status")["status"], "skipped")
        self.assertEqual(self.stop(), {})

    def peer_case(self):
        self.start("请修改通知，自审两轮，需要独立评审")
        self.output.write_text("教室在东楼。报名截止到周五。")
        code = self.invoke("identify", str(self.output))["review_code"]
        content = {"教室在哪": "教室在东楼", "何时截止": "报名截止到周五"}
        rows = {k:dict(target=str(self.output), expect=v) for k,v in content.items()}
        observed = {k:dict(at=v, answer=v, version=code) for k,v in content.items()}
        pending = self.invoke("check", str(self.output), *self.questions(rows, observed), "--peer")
        prefix = "RR %s PASS %s " % (pending["ticket"], code)
        receipt = {k:dict(at=v, answer=v, basis="原始安排与通知一致，" + v, verdict="PASS") for k,v in content.items()}
        return prefix, receipt

    def test_peer_accepts_only_complete_independent_evidence(self):
        prefix, receipt = self.peer_case()
        def send(value):
            self.event("SubagentStop", agent_id="second", last_assistant_message=prefix + value)
            return self.invoke("status")["status"]
        self.assertNotEqual(send("我只核对了第一项，教室在东楼，第二项报名时间没有核实。"), "verified")
        self.assertNotEqual(send(json.dumps(dict(list(receipt.items())[:1]))), "verified")
        self.assertNotEqual(send(json.dumps(receipt).replace('"basis"', '"extra"')), "verified")
        self.assertEqual(send(json.dumps(receipt)), "verified")
        self.stop()
        self.assertEqual(self.invoke("status")["status"], "closed")

    def test_peer_cannot_pass_wrong_answer_or_unchecked_item(self):
        for i, change in enumerate((dict(answer="周六"),dict(at="周日"), dict(verdict="BLOCKED"), dict(basis="未核实"))):
            self.env["CODEX_THREAD_ID"] = "agent-test-" + str(i)
            prefix, receipt = self.peer_case()
            receipt["何时截止"].update(change)
            self.event("SubagentStop", agent_id="second", last_assistant_message=prefix + json.dumps(receipt))
            self.assertNotEqual(self.invoke("status")["status"], "verified")
            self.assertEqual(self.stop()["decision"], "block")

    def test_diagram_cannot_be_proved_by_a_note_or_a_single_label(self):
        self.start("请画一张接单流程图，图上必须画出超时转主管的分支和复核失败的退回连线。交付前自审一轮。")
        self.output.write_text("接单人是员工")
        v = self.invoke("identify", str(self.output))["review_code"]
        q = {"接单人是谁": dict(target=str(self.output), expect="接单人是员工")}
        a = {"接单人是谁": dict(answer="接单人是员工", at="接单人是员工", version=v)}
        self.invoke("check", str(self.output), *self.questions(q, a), fail=True)
        self.assertEqual(self.invoke("status")["round"], 0)
        self.assertEqual(self.stop()["decision"], "block")


    def test_rendered_routes_hidden_covered_missing_reversed_and_complete(self):
        path = self.root / "接单.svg"
        label = '<text x="248" y="42">超时转给主管</text>'
        line = '<line x1="85" y1="77" x2="230" y2="37" stroke="black" stroke-width="2" marker-end="url(#head)"/>'
        svg = ('<svg xmlns="http://www.w3.org/2000/svg" width="460" height="160">'
               '<defs><marker id="head" markerWidth="8" markerHeight="8" orient="auto" refX="8" refY="4">'
               '<path d="M0,0 L8,4 L0,8 Z" /></marker></defs>'
               '<text x="25" y="82">接单</text>' + label + '<text x="248" y="123">退回到申请人</text>' +
               line + '<line x1="85" y1="77" x2="230" y2="118" stroke="black" stroke-width="2" marker-end="url(#head)"/></svg>')
        for i, copy in enumerate((svg.replace(line, ""), svg.replace("<line ", '<line opacity="0" '),
                                   svg.replace(line, line+'<rect x="110" width="100" height="80" fill="white"/>'),
                                   svg.replace(label, label.replace("<text ", '<text display="none" ')),
                                   svg.replace(label, ""), svg.replace(label, label + '<rect x="240" y="0" width="200" height="60" fill="white"/>'),
                                   svg.replace(line, line.replace('x1="85" y1="77" x2="230" y2="37"', 'x1="230" y1="37" x2="85" y2="77"')),
                                   svg)):
            self.env["CODEX_THREAD_ID"] = f"chart{i}"
            self.start("请画一张接单流程图，图上必须画出超时转主管的分支和复核失败的退回连线。交付前自审一轮。")
            path.write_text(copy)
            version = self.invoke("identify", str(path))["review_code"]
            q, a = {}, {}
            for source, answer in (("超时转主管的分支", "超时转给主管"), ("复核失败的退回连线", "退回到申请人")):
                q[source] = dict(target=str(path), expect=answer, source=source, route=["接单", answer])
                a[source] = dict(answer=answer, at=answer, version=version)
            args = ("check", str(path), *self.questions(q, a))
            if copy != svg:
                self.assertIn("指定成品", self.invoke(*args, fail=True), i)
                self.assertEqual(self.stop()["decision"], "block")
            else:
                got = self.invoke(*args)
                self.assertEqual(got["status"], "verified")
                self.assertTrue(Path(got["pictures"][0]).is_file())
                self.stop()
                self.assertEqual(self.invoke("status")["status"], "closed")

    def test_peer_is_not_a_substitute_for_the_fact_in_the_quote(self):
        self.start()
        self.output.write_text("报名时间待定。")
        v = self.invoke("identify", str(self.output))["review_code"]
        q = {"何时截止": dict(target=str(self.output), expect="报名截止到周五")}
        a = {"何时截止": dict(at="报名时间待定", answer="报名截止到周五", version=v)}
        self.assertIn("直接给出决定", self.invoke("check", str(self.output), "--peer", *self.questions(q,a), fail=True))

    def test_preapproved_synonym_requires_independent_check(self):
        self.start()
        self.output.write_text("来宾请从东门进场。")
        v = self.invoke("identify", str(self.output))["review_code"]
        q = {"入口": dict(target=str(self.output), expect="入口为东门", accept=["来宾请从东门进场"])}
        a = {"入口": dict(at="来宾请从东门进场", answer="来宾请从东门进场", version=v)}
        cmd = ["check", str(self.output), *self.questions(q, a)]
        self.invoke(*cmd, fail=True)
        ticket = self.invoke(*cmd, "--recheck", "--peer")["ticket"]
        payload = {"入口":dict(answer="来宾请从东门进场", at="来宾请从东门进场", verdict="PASS", basis="原通知指定的入口是东门，指向一致")}
        self.event("SubagentStop", agent_id="reader", last_assistant_message=f"RR {ticket} PASS {v} " + json.dumps(payload))
        self.assertEqual(self.invoke("status")["status"],"verified")

    def test_extra_file_must_be_distinct(self):
        self.start("交付两份文件，自审一轮。")
        extra = self.root / "其他.md"
        extra.symlink_to(self.output)
        self.assertIn("同一文件", self.invoke("check", str(self.output), str(extra), "--need", "东门",
                        "--need-in", str(extra), "东门", fail=True))

    def test_anchored_list_allows_visible_markdown_not_comment_or_wrong_file(self):
        self.start("这次请根据以下信息交付两份文件，通知和操作卡。通知必须包含新的地点，签到时间和退费方式。自审一轮。")
        status = self.invoke("status")
        self.assertEqual((status["minimum_files"], status["required_items"]), (2,3))
        notice, manual = self.root / "通知.md", self.root / "前台操作卡.md"
        notice.write_text("- 签到时间为 9:10。\n1. 地点为图书馆 201。\n<!--\n退费到前台办理。\n-->")
        manual.write_text("退费到前台办理。\n2. 核对学号。")
        def cmd(target):
            q, a = {}, {}
            for name, text, file in (("新的地点", "地点为图书馆 201", notice), ("签到时间", "签到时间为 9:10", notice),
                                     ("退费方式", "退费到前台办理", target), ("前台操作", "核对学号", manual)):
                q[name] = dict(source=name, target=str(file), expect=text)
                a[name] = dict(answer=text, at=text, version=self.invoke("identify", str(file))["review_code"])
            return ["check", str(notice), str(manual), *self.questions(q, a)]
        self.assertIn("在通知中", self.invoke(*cmd(manual), fail=True))
        self.assertIn("指定成品", self.invoke(*cmd(notice), fail=True))
        notice.write_text("1. 签到时间为 9:10。\n2. 地点为图书馆 201。\n- 退费到前台办理。")
        done = self.invoke(*cmd(notice), "--recheck")
        self.assertEqual((done["status"], done["round"]), ("verified", 1))

    def test_role_mapping_and_comment_in_keyword_assertion(self):
        self.start("交付两份文件。通知必须写明地点。自审两轮")
        f = self.root / "a.md"
        f.write_text("文字\n<!--\n东楼\n-->")
        def cmd():
            q = {"地点":dict(target=str(f), expect="东楼", source="地点")}
            a = {"地点":dict(at="东楼", answer="东楼", version=self.invoke("identify", str(f))["review_code"])}
            return ["check", str(f), str(self.output), "--need", "东楼", "--need-in", str(self.output), "16:30",
                    *self.questions(q, a)]
        self.assertIn("--role", self.invoke(*cmd(), fail=True))
        role = ["--role", "通知", str(f)]
        self.assertIn("必含内容缺失", self.invoke(*cmd(), *role, fail=True))
        f.write_text("东楼。")
        self.assertEqual(self.invoke(*cmd(), *role, "--recheck")["status"],"verified")

    def test_single_answer_cannot_cover_two_different_source_items(self):
        self.start("请写通知，必须包含地点和退费方式。自审一轮。")
        v = self.invoke("identify", str(self.output))["review_code"]
        q, a = {}, {}
        for name in ("地点","退费方式"):
            q[name] = dict(target=str(self.output), source=name, expect="东门 16:30 开放")
            a[name] = dict(version=v, at="东门 16:30 开放", answer="东门 16:30 开放")
        self.assertIn("重复使用", self.invoke("check", str(self.output), *self.questions(q, a), fail=True))
        self.assertEqual(self.stop()["decision"], "block")
