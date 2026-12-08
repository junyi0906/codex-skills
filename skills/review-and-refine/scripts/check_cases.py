#!/usr/bin/env python3
"""逐项比对可以确定的结果。只使用脱敏的检查名称，输出不含取值。

用法  python3 check_cases.py 预期.json 实测.json
例如  预期文件为 {"经办人各自收到的通知数":[1,1],"审批前通知数":0}
      实测文件为 {"经办人各自收到的通知数":[2,0],"审批前通知数":0}
先按原始要求独立确定预期，再从成品或实际记录提取同名各项。列表按顺序比较。
未取到的结果用 null 或省略。空对象、空白或仅含零宽格式符的字符串也视为缺值。
字段名须有内容。文字中的格式符原样比较。确认没有记录时可比对条数 0 或空列表 []。
脚本不能判断依据是否独立、事实含义和验收范围是否充分，也不能替代实际渲染。
退出码  0 全部相符，1 有差异或漏项，2 文件或数据格式无效。
"""

import argparse
import json
import sys
import unicodedata
from decimal import Decimal, InvalidOperation
from pathlib import Path


def has_content(text):
    """只判空，不改写原文。保留有内容的组合表情、异体字和语言连接符。"""
    for char in text:
        if char.isspace() or unicodedata.category(char) in {"Cc", "Cf"}:
            continue
        # 部分填充符、组合字素连接符和变体选择符不属于格式控制字符。
        if char in "\u034f\u115f\u1160\u2800\u3164\uffa0":
            continue
        if ("\u180b" <= char <= "\u180f" or "\ufe00" <= char <= "\ufe0f"
                or "\U000e0100" <= char <= "\U000e01ef"):
            continue
        return True
    return False


def unique_object(pairs):
    obj = {}
    for key, value in pairs:
        if not has_content(key) or key in obj:
            raise ValueError("检查名称或字段为空或重复")
        obj[key] = value
    return obj


def reject_constant(value):
    raise ValueError("非有限数值")


def load(path):
    data = json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=unique_object,
                      parse_int=Decimal, parse_float=Decimal, parse_constant=reject_constant)
    if not isinstance(data, dict) or not data:
        raise ValueError("文件顶层应是至少有一项的 JSON 对象")
    # JSON 转义能绕过读文件时的 UTF-8 解码。漏项或值不同时也要查完整份输入。
    pending = [data]
    while pending:
        item = pending.pop()
        if isinstance(item, dict):
            pending.extend(item.keys())
            pending.extend(item.values())
        elif isinstance(item, list):
            pending.extend(item)
        elif isinstance(item, str):
            item.encode("utf-8")
    return data


def matches(a, b):
    # Python 中 True == 1，不能让“已发出”替代实际发送数。
    if a is None or type(a) is not type(b) or (isinstance(a, str) and not has_content(a)):
        return False
    if isinstance(a, dict):
        return bool(a) and a.keys() == b.keys() and all(matches(a[k], b[k]) for k in a)
    if isinstance(a, list):
        return len(a) == len(b) and all(matches(x, y) for x, y in zip(a, b))
    return a == b


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("expected", type=Path)
    parser.add_argument("observed", type=Path)
    args = parser.parse_args()
    try:
        if args.expected.samefile(args.observed):
            raise ValueError("预期和实测指向同一文件")
        expected, observed = load(args.expected), load(args.observed)
    except UnicodeError:
        print("不能完成比对。文件、字段名或取值包含无效字符", file=sys.stderr)
        return 2
    except OSError:
        print("不能完成比对。请检查两个输入文件是否存在、可读", file=sys.stderr)
        return 2
    except (ValueError, InvalidOperation, RecursionError) as exc:
        print(f"不能完成比对。{exc}", file=sys.stderr)
        return 2

    failures = 0
    for name in sorted(expected.keys() | observed.keys()):
        if name not in expected:
            issue = "未列入预期"
        elif name not in observed:
            issue = "缺少实测"
        else:
            try:
                if matches(expected[name], observed[name]):
                    continue
            except RecursionError:
                print("不能完成比对。数据嵌套过深", file=sys.stderr)
                return 2
            issue = "结果不符或缺值"
        print(f"{issue}  {json.dumps(name, ensure_ascii=False)}")
        failures += 1
    print(f"仅比对列出的值。预期 {len(expected)} 项，实测 {len(observed)} 项，差异 {failures} 项。")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
