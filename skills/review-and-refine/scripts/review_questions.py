"""Check a recipient's decisions against the named deliverable and its reviewed version."""
import hashlib
import json
from pathlib import Path
import re
import xml.etree.ElementTree as ET

from artifact_checks import Invalid, require
from check_cases import has_content, load


def text_value(value):
    return isinstance(value, str) and has_content(value)


def questions(path, targets):
    """Bind each question to one deliverable. Keep only hashes in persistent state."""
    rows, seals = {}, set()
    for number, (name, spec) in enumerate(load(path).items(), 1):
        require(isinstance(spec, dict) and set(spec) == {"target", "expect"}
                and all(text_value(v) for v in spec.values()), f"第 {number} 题需要指定成品和预期决定")
        target = spec["target"]
        target = target if target == "@chat" else str(Path(target).resolve())
        require(target in targets, f"第 {number} 题指向的成品未列在本次交付中")
        rows[name] = (target, spec["expect"])
        value = json.dumps([name, target, spec["expect"]], ensure_ascii=False).encode()
        seals.add(hashlib.sha256(value).hexdigest())
    return rows, seals


def readable_text(target, chat):
    if target == "@chat":
        return chat
    path = Path(target)
    if path.suffix.lower() in {".md", ".txt"}:
        return path.read_text(encoding="utf-8-sig")
    if path.suffix.lower() == ".svg":
        # Check an actual label, excluding descriptions, metadata and definitions.
        # Visibility, layout and the meaning of a connected arrow require opening the image.
        labels = []
        def visit(node):
            kind = node.tag.rsplit("}", 1)[-1]
            if kind in {"defs", "metadata", "desc", "title", "style", "script", "symbol"}:
                return
            if kind == "text":
                labels.append("".join(node.itertext()))
            else:
                for child in node:
                    visit(child)
        try:
            visit(ET.parse(path).getroot())
        except ET.ParseError as exc:
            raise Invalid("无法读取指定 SVG 的文字") from exc
        return "\n".join(labels)
    # Images and office formats may have no extractable label (e.g. an arrow).
    return None


def statements(text):
    # Keep a whole statement and its qualifications. A substring of a negation or a
    # question containing the right words does not answer a direct factual question.
    return {s.strip().rstrip(".。").strip() for s in re.findall(r"[^。！？!?；;\n]+[。！？!?]?", text)}


def check_answers(rows, observed, versions, chat, peer=False):
    answers = load(observed)
    require(answers.keys() == rows.keys(), "接手问题的实测有漏项或多项，请逐题核对")
    texts = {}
    for number, (name, (target, expected)) in enumerate(rows.items(), 1):
        result = answers[name]
        require(isinstance(result, dict) and set(result) == {"answer", "at", "version"}
                and all(text_value(v) for v in result.values()),
                f"第 {number} 题缺少本版的实际答复、位置或版本")
        require(result["version"] == versions[target], f"第 {number} 题依据的成品版本不符")
        if target not in texts:
            texts[target] = readable_text(target, chat)
        if texts[target] is not None:
            require(result["at"] in texts[target], f"第 {number} 题的引文在指定成品中找不到")
        require(result["answer"] == expected, f"第 {number} 题从成品得到的决定与预期不符")
        if not peer:
            statement = expected.strip().rstrip(".。").strip()
            require(texts[target] is not None and statement in statements(result["at"])
                    and statement in statements(texts[target]) and not statement.endswith(("?", "？")),
                    f"第 {number} 题缺少直接给出决定的原句。需要理解图形、转述或推断时请用 --peer 独立核验")
    return f"从指定成品核对 {len(rows)} 个接手问题"
