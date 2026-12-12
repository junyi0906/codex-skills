"""Check decisions against each named artifact. Only evidence hashes go into gate state."""
import json
from pathlib import Path
import re
from typing import NamedTuple

from artifact_checks import markdown_body, require
from check_cases import has_content, load, unique_object
from review_scope import seal, source_id


class Question(NamedTuple):
    target: str
    expect: str
    source: str
    route: tuple
    aliases: tuple


def text_value(value):
    return isinstance(value, str) and has_content(value)


def questions(path, targets):
    rows, seals = {}, set()
    for number, (name, spec) in enumerate(load(path).items(), 1):
        require(isinstance(spec, dict) and {"target", "expect"} <= set(spec) <=
                {"target", "expect", "source", "route", "accept"}
                and all(text_value(spec[k]) for k in ("target", "expect"))
                and ("source" not in spec or text_value(spec["source"]))
                and not re.fullmatch(r"@\d+", name), f"第 {number} 题需要指定成品和预期决定")
        route, aliases = spec.get("route", []), spec.get("accept", [])
        require(isinstance(route, list) and isinstance(aliases, list)
                and all(text_value(v) for v in route + aliases) and (not route or len(set(route)) >= 2),
                f"第 {number} 题的 route 要列出相连节点，accept 只能列出事先确认的等义答案")
        target = spec["target"]
        target = target if target == "@chat" else str(Path(target).resolve())
        require(target in targets, f"第 {number} 题指向的成品未列在本次交付中")
        source = source_id(spec["source"]) if "source" in spec else ""
        rows[name] = Question(target, spec["expect"], source, tuple(route), tuple(aliases))
        value = [name, target, spec["expect"]]
        if source or route or aliases:
            value.extend([source, route, aliases])
        seals.add(seal(json.dumps(value, ensure_ascii=False)))
    return rows, seals


def check_coverage(scope, files, rows, args):
    require((len(files) or int(args.chat)) >= scope.get("minimum", 1),
            "本次成品数量少于原始要求，请补齐全部交付物")
    sources = {q.source for q in rows.values() if q.source}
    roles = {name: Path(p).resolve() for name, p in args.role}
    require(len(roles) == len(args.role) and set(roles.values()) <= {p.resolve() for p in files},
            "每个用途只能指定一份已登记的成品")
    for n, expected in enumerate(scope.get("sources", []), 1):
        require(expected in sources, f"原始清单第 {n} 项未对应到问题。用 outline 查看分项，逐题填 source")
        if len(files) < 2:
            continue
        for role in scope.get("owners", {}).get(expected, []):
            possible = [p.resolve() for p in files if role in p.stem]
            if len(possible) == 1:
                target = possible[0]
                require(roles.get(role, target) == target, "文件用途与已识别的名称冲突")
            else:
                target = roles.get(role)
                require(target and (not possible or target in possible), f"请用 --role {role} 文件名 指定对应成品")
            require(any(q.source == expected and q.target == str(target) for q in rows.values()),
                    f"原始清单第 {n} 项必须在{role}中核对，不能移到其他成品")
    targets = {q.target for q in rows.values()}
    if scope.get("diagram"):
        require(files and str(files[0].resolve()) in targets, "请先登记指定主图，并从主图回答问题")
        main = str(files[0].resolve())
        kind = files[0].suffix.lower()
        require(kind in {".svg", ".html", ".htm", ".pptx", ".pdf", ".jpg", ".jpeg", ".png", ".webp"},
                "请提供可查看的指定主图，说明文字不能代替主图")
        routes = [q for q in rows.values() if q.target == main and q.route]
        diagram_items = {key for key in scope.get("sources", [])
                         if not scope.get("owners", {}).get(key) or any("图" in r for r in scope["owners"][key])}
        require(routes and diagram_items <= {q.source for q in routes},
                "主图必须逐项提供 route，请从图上沿连线核对每条关键路径")
        require(len({q.route for q in routes}) == len(routes), "相同路径重复登记，未区分不同情形")
        require(kind == ".svg" or args.peer, "非 SVG 主图需 --peer 逐条核实渲染图上的走向")
    for i, file in enumerate(files):
        if i == 0 and args.need:
            continue
        targeted = any(Path(p).absolute() == file for p, _ in args.need_in)
        program = file.suffix.lower() in {".py", ".js", ".ts", ".sh", ".json", ".yaml", ".yml"}
        require(targeted or str(file.resolve()) in targets or args.peer or
                (program and (args.suite or args.cases)) or (len(files) == 1 and (args.suite or args.cases)),
                f"第 {i+1} 份成品缺少专属检查。请用 --need-in、--questions 或 --peer")


def readable_text(target, chat, views):
    if target == "@chat":
        return markdown_body(chat)
    path = Path(target)
    if path.suffix.lower() in {".md", ".markdown"}:
        return markdown_body(path.read_text(encoding="utf-8-sig"))
    if path.suffix.lower() == ".txt":
        return path.read_text(encoding="utf-8-sig")
    if path.suffix.lower() == ".svg":
        return views[target]["text"]
    return None


def statements(text):
    parts = set()
    for s in re.findall(r"[^。！？!?；;\n]+[。！？!?]?", text):
        value = s.strip().rstrip(".。").strip()
        parts.add(value)
        parts.add(re.sub(r"^(?:[-*+]|\d+[.)]|[0-9一二三四五六七八九十]+、)\s+", "", value))
    return parts


def check_answers(rows, observed, versions, chat, views, peer=False):
    answers = load(observed)
    require(answers.keys() == rows.keys(), "接手问题的实测有漏项或多项，请逐题核对")
    texts, evidence = {}, {}
    for number, (name, q) in enumerate(rows.items(), 1):
        result = answers[name]
        require(isinstance(result, dict) and set(result) == {"answer", "at", "version"}
                and all(text_value(v) for v in result.values()),
                f"第 {number} 题缺少本版的实际答复、位置或版本")
        require(result["version"] == versions[q.target], f"第 {number} 题依据的成品版本不符")
        if q.target not in texts:
            texts[q.target] = readable_text(q.target, chat, views)
        text = texts[q.target]
        if text is not None:
            require(result["at"] in text, f"第 {number} 题的引文在指定成品中找不到或不可见")
        require(result["answer"] == q.expect or (peer and result["answer"] in q.aliases),
                f"第 {number} 题从成品得到的决定与预期不符")
        if q.source and not peer:
            key = (q.target, q.route, result["answer"].strip().rstrip("。."), result["at"].strip().rstrip("。."))
            require(evidence.setdefault(key, q.source) == q.source,
                    "不同原始要求重复使用完全相同的答复和证据。请分项实测或独立核验")
        if q.route:
            if q.target in views:
                edges = views[q.target]["edges"]
                for start, end in zip(q.route, q.route[1:]):
                    require((start, end) in edges, f"第 {number} 题在指定成品中找不到可见的相邻连线或方向不符")
            else:
                require(peer, "该图形需要独立审查确认具体连线")
        if not peer or (text is not None and q.target not in views):
            statement = result["answer"].strip().rstrip(".。").strip()
            require(text is not None and statement in statements(result["at"])
                    and statement in statements(text) and not statement.endswith(("?", "？")),
                    f"第 {number} 题缺少直接给出决定的原句。等义表达须预先登记 accept 并用 --peer 独立核验")
    return answers


def peer_checks(rows, answers, files):
    """One result per question and per uncovered file. Do not persist answers or excerpts."""
    checks = {}
    for name, q in rows.items():
        answer = answers[name]
        checks[seal(name)] = dict(answer=seal(answer["answer"]),
            at=seal(answer["at"]) if q.target == "@chat" or Path(q.target).suffix.lower() in {".txt", ".md", ".markdown", ".svg"} else None,
            route=[seal(node) for node in q.route])
    for i, target in enumerate([str(p.resolve()) for p in files] or ["@chat"], 1):
        if not any(q.target == target for q in rows.values()):
            checks[seal(f"@{i}")] = {}
    return checks


def validate_peer(raw, checks):
    data = json.loads(raw, object_pairs_hook=unique_object)
    require(isinstance(data, dict) and {seal(k) for k in data} == set(checks), "逐题回执缺项或多项")
    for name, item in data.items():
        evidence = checks[seal(name)]
        fields = {"at", "answer", "basis", "verdict"}
        require(isinstance(item, dict) and set(item) == fields | ({"route"} if evidence.get("route") else set())
                and item["verdict"] == "PASS" and all(text_value(item[k]) for k in fields),
                "缺少逐题位置、实测、判断依据或通过结论")
        if evidence.get("route"):
            require(isinstance(item["route"], list) and all(text_value(t) for t in item["route"])
                    and [seal(t) for t in item["route"]] == evidence["route"], "实际路线与验收条件不符")
        require(item["basis"].strip() not in {item["at"].strip(), item["answer"].strip()}
                and len(item["basis"].strip()) >= 6 and not re.search(
                    r"未(?:能)?(?:核实|核对|确认|检查|验证|看到)|无法(?:核实|确认|判断)|待核|不确定|没(?:有)?核实|"
                    r"没(?:有)?检查|未通过|未检验|未完成|未覆盖|not (?:checked|verified|reviewed)",
                    item["basis"], re.I), "逐题依据存在未核项")
        require(not evidence or (evidence["answer"] == seal(item["answer"])
                                 and (not evidence["at"] or evidence["at"] == seal(item["at"]))),
                "两次实测或位置不一致，请回到原件复核")
