"""Run from the repository root with python3 -m unittest discover -s tests."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / "skills/review-and-refine/scripts/check_cases.py"


class CheckCasesTest(unittest.TestCase):
    def compare(self, expected, observed, code):
        with tempfile.TemporaryDirectory() as folder:
            paths = [Path(folder) / name for name in ("expected.json", "observed.json")]
            # Exercise both JSON escapes and literal UTF-8, including a real file BOM.
            paths[0].write_text(json.dumps(expected), encoding="utf-8")
            paths[1].write_text(json.dumps(observed, ensure_ascii=False), encoding="utf-8-sig")
            result = subprocess.run([sys.executable, str(SCRIPT), *paths],
                                    text=True, capture_output=True)
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)
        self.assertNotIn("Traceback", result.stderr)

    def test_invisible_only_values_are_missing_even_when_equal(self):
        for value in ("", " \t\n", "\u200b", "\ufeff", "\u200c\u200d", " \u200b\u3000\ufeff",
                      "\u2060", "\u200e\u202e", "\x00", "\u034f", "\ufe0f", "\U000e0100",
                      "\u180b", "\u3164", "\u2800"):
            with self.subTest(value=ascii(value)):
                data = {"结果": [{"字幕": value}]}
                self.compare(data, data, 1)

    def test_invisible_field_names_are_invalid_at_every_level(self):
        for key in ("\u200b", "\ufeff", "\u200d\u2060 ", "\ufe0f"):
            with self.subTest(key=ascii(key)):
                self.compare({key: 3}, {key: 3}, 2)
                self.compare({"清单": [{"柜号": 3}]}, {"清单": [{key: 3}]}, 2)

    def test_visible_text_and_legitimate_empty_results(self):
        data = {"👩\u200d💻": ["甲\u200b乙", "می\u200cروم", "✈\ufe0f", "e\u0301"],
                "未签到": [], "条数": 0, "启用": False}
        self.compare(data, data, 0)

    def test_formatting_characters_remain_significant(self):
        self.compare({"姓名": "甲\u200b乙"}, {"姓名": "甲乙"}, 1)
        self.compare({"标记": "✈\ufe0f"}, {"标记": "✈"}, 1)
        self.compare({"甲": 1}, {"甲\u200b": 1}, 1)

    def test_check_the_decision_even_when_totals_match(self):
        expected = {"正式": ["B", "C"], "候补": ["A"]}
        self.compare(expected, expected, 0)
        self.compare(expected, {"正式": ["A", "B"], "候补": ["C"]}, 1)
        self.compare(expected, {"正式": ["C", "B"], "候补": ["A"]}, 1)
        self.compare({"发出数": 1}, {"发出数": True}, 1)


if __name__ == "__main__":
    unittest.main()
