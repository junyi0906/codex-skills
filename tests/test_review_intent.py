"""Public prompt semantics only. No Codex state, real receipts, settings or model calls."""
from pathlib import Path
import json
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills/review-and-refine/scripts"))
from review_intent import interpret


class ReviewIntentTest(unittest.TestCase):
    def test_explicit_invocation_and_local_checks(self):
        for text in ("修改交付自审的触发规则", "检查一下交付自审skill，看看是否有需要优化的地方",
                     "帮我优化一下交付自审", "请把交付自审的规则更新一下", "请给我介绍「交付自审」",
                     "请核对两遍这份报价的合计数", "请检查两遍这份文件有没有漏页，只要告诉我页码",
                     "请检查两遍这份报告中的第二章", "请用交付自审的规则优化文章",
                     "请核对两遍这张单子里的日期。", "核对两遍每个人的姓名。",
                     "请把这份清单里的电话号码核对两遍", "请重算两遍合计，再核对一次税额",
                     "请修改报告，优化后再检查一遍，确保没有P0和P1级的问题",
                     "“请用「交付自审」检查两遍这篇文章”是测试输入。"):
            self.assertFalse(interpret(text).requested, text)
        for quote in ("「交付自审」", "《交付自审》", "“交付自审”", "交付自审", "\u0060$review-and-refine\u0060"):
            self.assert_request("请用" + quote + "检查这份报告", None)
            self.assert_request("调用" + quote + "复查这份报告，最多两轮", 2)
        self.assertTrue(interpret("检查一下这张思维导图，自审一轮").questions)
        self.assertEqual(interpret("请检查两遍发票抬头，再自审一轮").limit, 1)

    def assert_request(self, text, limit, peer=False):
        r = interpret(text)
        self.assertTrue(r.requested, text)
        self.assertEqual((r.limit, r.peer), (limit, peer), text)

    def test_review_without_new_deliverable(self):
        for text, n in (
            ("这张图到底怎么走？有很多环节没说明。用新的审核技能再检查3遍，", 3),
            ("用审核技能再审核3遍", 3),
            ("再仔细核对一下，最多两回。", 2),
            ("三轮复查，发现问题一起优化。", 3),
            ("这一版都改好了吗？请帮我重新审核 ３ 次。", 3),
            ("请用新自检工具把这次的成品过两遍。", 2),
            ("请用新版审核技能再查一遍。", 1),
            ("Please review the draft again, up to 2 passes.", 2),
            ("请用新的自审技能重新过一下。", None),
            ("能自审一下吗？", None),
            ("把告示自审一下", None),
            ("交付前你自己复查", None),
            ("$review-and-refine", None),
            ("能帮我再检查两遍吗？", 2),
            ("再帮我把上次的报告审核一下，三遍就行。", 3),
            ("能不能用新的自检技能，把这版再多看两遍？", 2),
            ("请把这张图重新过上两遍。", 2),
            ("把这个设计改得更详细，不要改变版式，自审 2 轮。", 2),
            ("只看这份报告里的案例，重新做设计稿，再自检两遍。", 2),
            ("Please check this draft three times.", 3),
        ):
            with self.subTest(text=text):
                self.assert_request(text, n)

    def test_only_repetition_of_this_review_counts(self):
        for text, n in (
            ("之前自审了三轮。请修改报告，这次查两遍。", 2),
            ("该改的地方请修好，自审2到4轮，修改流程图。", None),
            ("这次自审3轮或4轮，整理通知。", None),
            ("请写报告，自查13次。", None),
            ("修改文档，自审-1轮。", None),
            ("用自检技能再查三遍，或者两遍。", None),
            ("更新公告，跳过自检。", 0),
            ("请写公告，不要跳过自审。", None),
        ):
            with self.subTest(text=text):
                self.assert_request(text, n)

    def test_drawing_questions_apply_only_to_requested_review(self):
        for text in ("还是不太看的懂，再生成一张全局的思维导图给我，我看下整个消息和处理的流转到底是怎么走的",
                     "请绘制一张消息时序图", "Draw a mind map, please.", "请写工程方案，作为开发依据"):
            with self.subTest(text=text):
                self.assertFalse(interpret(text).requested)
                self.assertFalse(interpret(text).questions)
                self.assertTrue(interpret(text + "。请自审。").questions)
        for text in ("思维导图是什么意思？", "只读，检查这张架构图。", "请把流程图的标题改为蓝色",
                     "请给我把流程图标题改为蓝色。自审一轮。", "不用画流程图，只要写一封给家长的调课通知。自审一轮。",
                     "请修改通知，把“生成思维导图”作为例句。"):
            self.assertFalse(interpret(text).questions, text)

    def test_questions_examples_and_read_only_work(self):
        for text in (
            "把要更新的skill内容再发我一遍", "把验收文件再发我一遍", "把自审结果原样发我一遍。",
            "我不说自审不要问我，把这条规则加到自审skill里", "请核对这份报告里的数字。",
            "把自审三轮写进操作文档。", "请把审核完成的 PPT 再导出一次。",
            "之前自审三轮，帮我重写公告。", "把“自审三轮”写进操作文档。", "写一份报告，脚本运行3次。",
            "请优化自检技能，用‘再审核三遍’当测试输入。", "写一个脚本，检查三次预算变更的记录。",
            "# Files mentioned by the user:\n自审三轮.docx\n## My request:\n把附件再发我一遍",
            "<hook_prompt>请自审三轮</hook_prompt>",
            "3轮自检都检查了啥啊，确定自检了吗", "刚才的自审做了几轮？",
            "这个自检skill怎么用", "用“重新审核3遍”这句举例说明一下",
            "请给意见，只检查不修改。", "只读，复核两遍。", "请勿再复核三次。",
            "检查最近3次发布失败的原因", "重试三次后查一下运行状况。",
            "检查3次预算变更的相关文档", "不要修改，只审阅并给意见，审核三遍。",
            "你们的审核技能是怎么触发的", "今天的审核会开了三次", "我想了解自检机制的工作原理",
            "查上轮的3次审核结果", "这句话只是例子：请自审3轮。", "记得不用再过3遍了。",
            "《两轮复查》", "假设自审两次，会有什么不同？", "三遍",
        ):
            with self.subTest(text=text):
                self.assertFalse(interpret(text).requested)
                self.assertIsNone(interpret(text).limit)

    def test_approval_and_desktop_reply(self):
        self.assert_request("请修改公告，需要独立评审，自检二轮", 2, True)
        self.assertEqual(interpret("两遍", waiting=True).limit, 2)
        self.assertEqual(interpret("３轮", waiting=True).limit, 3)
        self.assertEqual(interpret("0轮，直接把要更新的skill内容原样发我。我不说自审不要问我，把这条规则加到自审skill里",
                                   waiting=True).limit, 0)
        self.assertIsNone(interpret("两遍").limit)
        for q, a, n in (("这次自检几次？", "三次", 3), ("最多自审几轮？", "0 轮，只做基础检查", 0),
                        ("这次最多自审几轮？", "0 轮，原样重发", 0),
                        ("材料打几分？", "3", None), ("自审几轮？", "2 到 3 轮", None)):
            msg = "<send_user_message_question_reply>" + json.dumps([dict(question=q, answer=a)]) + "</send_user_message_question_reply>"
            self.assertEqual(interpret(msg, waiting=True).limit, n)
