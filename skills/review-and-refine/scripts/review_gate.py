#!/usr/bin/env python3
"""Local review receipts. Hooks never run project code or accept shell commands."""
import argparse
from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
import secrets
import sys
import tempfile
import time

# Hook commands use Python's isolated mode. Import only the installed sibling modules.
sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
from artifact_checks import Invalid, digest, fingerprint, fingerprints, require, validate

HOME = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex").expanduser().resolve()
ROOT = HOME / "review-and-refine" / "runs"
DAY = 86400
PROMPT = "UserPromptSubmit"
GUIDE = Path(__file__).resolve().parents[1] / "references" / "automatic-review.md"
ASK = "本次尚未选定自审轮数。请先询问 0 到 5 轮，等待用户答复，不要默认或代选。"
NUMBER = dict(zip("零一二三四五", range(6)), **{"两": 2})


def sha(text):
    return digest(text.encode("utf-8"))


def receipt_code(file_digests):
    """Content only, in delivery order. A reviewer can compute this without the parent's state."""
    return sha("\n".join(file_digests))[:24]


def choice(prompt, waiting=False):
    """Interpret only explicit choices, never the option list in a question."""
    p = prompt.strip()
    if p.startswith("<send_user_message_question_reply>"):
        try:
            data = json.loads(p.split(">", 1)[1].rsplit("<", 1)[0])
            answers = [s["answer"] for s in data if "自审" in s["question"] and "轮" in s["question"]
                       and isinstance(s.get("answer"), str)]
            return choice(answers[0], True) if len(answers) == 1 else None
        except (TypeError, KeyError, ValueError, IndexError):
            return None
    if re.search(r"[?？]|(?:几|多少)轮|(?:待定|未定|没决定|不确定|是否|尚未选择)|"
                 r"(?:以前|之前|上次|上回|上一|原来|举例|例如|假设|如果|默认).{0,30}自审|"
                 r"(?:不|别|取消|禁止|不能|请勿)(?:要|再)?(?:跳过|不做|不用|无需|不必)自审|"
                 r"[0-9零一二三四五]\s*(?:至|到|或|~|[-–—])\s*[0-9零一二三四五]\s*轮", p):
        return None
    if len(re.findall(r"[0-9零一二两三四五六七八九十]+\s*轮", p)) > 1:
        return None
    if re.search(r"(?:^|[\s，。！、,;；]|本次|这次|请)(?:不用|无需|不要|跳过|不做|不必)(?:本次|这次|自动)?自审", p):
        if re.search(r"[1-9一二两三四五六七八九十]\s*轮", p):
            return None
        return 0
    digit = r"([0-5零一二两三四五])"
    if waiting:
        match = re.fullmatch(r"(?:选|最多|就)?\s*" + digit + r"\s*(?:轮|次)?(?:[，, ]*跳过自审)?[。！]?", p)
        if match:
            return NUMBER.get(match[1], int(match[1]) if match[1].isdigit() else None)
    values = re.findall(r"(?:自审(?:上限|最多|不超过|为|跑|选|做)?|(?:最多|本次|这次)自审)\s*[:：]?\s*"
                        + digit + r"\s*轮", p)
    if not values and (waiting or deliverable(p)):
        values = re.findall(r"(?:^|[，,。；;]\s*)(?:这次|本次)?最多\s*" + digit + r"\s*轮[。！! ]*$", p)
    if len(values) == 1:
        return int(values[0]) if values[0].isdigit() else NUMBER[values[0]]
    return None


def deliverable(p):
    if re.search(r"只(?:读|看|评审|给意见|检查|解释)|不要改|不修改|什么意思|如何使用|有什么区别|"
                 r"^(?:请问|为什么|有没有|如何|怎么|请?解释|请?介绍|能否说明)|(?:是什么意思|怎么样|吗)[？?]?$", p.strip()):
        return False
    return bool(re.search(
        r"\$review-and-refine|(?:写|做|改|整理|优化|实现|设计|制作|开发|修复|生成|更新|新建|创建|调整|润色|给我|"
        r"重写|完善|帮我出|补充|导出|重构|重排|搭建|美化).{0,60}"
        r"(?:文章|文稿|界面|页面|原型|文案|方案|报告|表格|产品|网页|应用|系统|脚本|技能|工具|功能|程序|"
        r"代码|文档|通知|公告|邮件|幻灯片|演示稿|稿件|新稿|文件|网站|海报|图表|简历|PPT|skill|html|pdf|docx)|"
        r"(?:文章|界面|页面|功能|公告|通知|代码|文档|PPT|skill).{0,16}(?:改好|修好|改一下|调整一下|重新做)|"
        r"(?:write|create|build|fix|implement|edit|update|design)\b.{0,60}"
        r"\b(?:page|app|document|report|article|feature|skill|deck|website|script|file)\b", p, re.I))


def private_dir(p):
    p.mkdir(mode=0o700, parents=True, exist_ok=True)
    require(not p.is_symlink() and p.is_dir(), "记录目录无效")
    p.chmod(0o700)
    return p


def save(path, obj):
    tmp = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, encoding="utf-8", delete=False) as stream:
            tmp = Path(stream.name)
            json.dump(obj, stream, ensure_ascii=False, separators=(",", ":"))
        tmp.replace(path)
    finally:
        if tmp:
            tmp.unlink(missing_ok=True)


@contextmanager
def locked(session):
    import fcntl
    require(bool(session), "当前进程没有可识别的 Codex 会话")
    folder = private_dir(ROOT / sha(session))
    with (folder / ".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        path = folder / "current.json"
        state = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        before = state.copy()
        yield folder, state
        if state != before:
            save(path, state)


def record(folder, state, what):
    # No prompts, answer bodies, file contents, test values or tool stdout in the log.
    row = {k: state[k] for k in ("task", "limit", "round", "retry", "phase", "status",
                                 "version", "proof", "peer", "counts") if k in state}
    row.update(event=what, time=int(time.time()))
    with (folder / "events.jsonl").open("a", encoding="utf-8") as fp:
        fp.write(json.dumps(row, ensure_ascii=False) + "\n")


def context(s):
    msg = ASK if s["limit"] is None else "本次用户选了最多 %d 轮。不要重复询问。" % s["limit"]
    return {"hookSpecificOutput": {"hookEventName": PROMPT,
            "additionalContext": "交付自审。%s 交付前按 %s 运行本机检查。仅操作获准成品。" % (msg, GUIDE)}}


def start(folder, s, event):
    text, turn = event.get("prompt", ""), event.get("turn_id")
    if not turn or not isinstance(text, str):
        return {}
    if s.get("turn") == turn and s.get("status") not in ("waiting", "idle"):
        return {}
    waiting = s.get("status") == "waiting" and time.time() - s["start"] < DAY
    limit = choice(text, waiting)
    if waiting and limit is not None and not deliverable(text):
        s.update(turn=turn, limit=limit, status="ready" if limit else "skipped", retry=0)
    elif deliverable(text) or (limit is not None and "自审" in text
                               and not re.search(r"只给意见|不要改|只读|不修改|怎么用", text)):
        s.clear()
        s.update(task=secrets.token_hex(10), turn=turn, start=int(time.time()),
                 limit=limit, round=0, retry=0, require_peer=bool(re.search(r"请独立审查|需要独立评审|必须盲审", text)),
                 status="waiting" if limit is None
                 else ("ready" if limit else "skipped"))
    else:
        return {}
    # Keep only the path to this session's own local transcript, if present.
    s["transcript"] = event.get("transcript_path")
    record(folder, s, "selection")
    return {} if limit == 0 else context(s)


def resolve_reply(folder, s):
    """Optional fallback for a desktop choice delivered as steering within the same turn."""
    if s.get("status") != "waiting" or not s.get("transcript"):
        return
    try:
        path = Path(s["transcript"]).resolve()
        if not path.is_relative_to(HOME / "sessions") or not path.is_file():
            return
        with path.open("rb") as fp:
            fp.seek(max(0, path.stat().st_size - 4_000_000))
            active = False
            for line in fp:
                try:
                    item = json.loads(line)
                except ValueError:
                    continue
                p = item.get("payload", {})
                if item.get("type") == "turn_context" or (item.get("type") == "event_msg"
                                                         and p.get("type") == "task_started"):
                    active = p.get("turn_id") == s["turn"]
                if not active:
                    continue
                if item.get("type") == "event_msg" and p.get("type") == "user_message":
                    msg = p.get("message", "")
                elif item.get("type") == "response_item" and p.get("role") == "user":
                    msg = "".join(x.get("text", "") for x in p.get("content", [])
                                  if x.get("type") == "input_text")
                else:
                    continue
                if not isinstance(msg, str) or not msg.strip().startswith("<send_user_message_question_reply>"):
                    continue
                limit = choice(msg, True)
                if limit is not None:
                    s.update(limit=limit, status="ready" if limit else "skipped", retry=0)
                    record(folder, s, "user-reply")
                    break
    except (OSError, TypeError, AttributeError):
        return


def freshness(s):
    try:
        if not (s.get("hashes") or s.get("chat")) or fingerprints(s["hashes"]) != s["hashes"]:
            return False
        if s.get("suite") and sorted(str(p) for p in Path(s["suite"]).rglob("*.py")) != s["tests"]:
            return False
        return all(fingerprint(p) == h for p, h in s.get("screens", {}).items())
    except (OSError, Invalid):
        return False


def peer_result(folder, s, event):
    if s.get("status") != "peer_pending" or not event.get("agent_id"):
        return {}
    if event["agent_id"] == event["session_id"]:
        return {}
    message = (event.get("last_assistant_message") or "").strip()
    match = re.fullmatch(r"RR ([a-f0-9]{24}) (PASS|FAIL|BLOCKED)\s+(.+)", message, re.S)
    if not match or match[1] != s.get("ticket") or len(match[3].strip()) < 12:
        return {}
    if match[2] == "PASS":
        code, _, finding = match[3].partition(" ")
        if code != s.get("review_code") or len(finding.strip()) < 12:
            return {}
    verdict = {"PASS": "verified", "FAIL": "failed", "BLOCKED": "blocked"}[match[2]]
    s.update(peer=sha(event["agent_id"]), proof=sha(message),
             status=verdict if freshness(s) else "stale", ticket=None)
    record(folder, s, "independent-review")
    return {}


def stop(folder, s, event):
    if not s or not event.get("turn_id") or s.get("turn") != event["turn_id"]:
        return {}
    resolve_reply(folder, s)
    if s["status"] in ("skipped", "closed", "incomplete"):
        return {}
    reply = event.get("last_assistant_message") or ""
    if s["status"] == "waiting":
        if re.search(r"几轮|[0零]\s*(?:到|至|[-–—~])\s*[5五]|等待.*(?:选择|确认)|请选择", reply):
            return {}
        if s.get("asked"):
            return {"systemMessage": "交付自审未启动，尚无本次轮数选择。"}
        s["asked"] = True
        return {"decision": "block", "reason": ASK}
    if s["status"] == "verified":
        chat = s.get("chat")
        if not freshness(s) or (chat and chat not in (sha(reply.strip()),
                                                       sha(reply.rsplit("\n---\n", 1)[0].strip()))):
            s["status"] = "stale"
        else:
            s.update(status="closed", ticket=None)
            record(folder, s, "closed")
            scope = "、".join(s["counts"] + (["独立回执"] if s.get("peer") else []))
            return {"systemMessage": "第 %d 轮核验记录有效，版本 %s。已核对%s，仅覆盖登记项目。"
                    % (s["round"], s["version"][:10], scope)}
    why = {"ready": "没有本次实测记录", "checking": "检查未结束", "peer_pending": "没有收到匹配这版成品的独立审查回执",
           "stale": "成品、聊天正文或证据发生改变", "failed": "检查未通过",
           "blocked": "检查受阻"}.get(s["status"], "记录无效")
    spent = s.get("phase") == "recheck" and s["round"] >= s["limit"]
    disclosed = re.search(r"缺少.{0,16}(?:权限|环境|资料|授权)|无法验证|自审受阻|未能核验|"
                          r"轮数已用尽|已达上限|两种改法均无改善", reply)
    if (s["retry"] >= s["limit"] or spent or s.get("stalled")
            or (disclosed and not re.search(r"全部通过|整体通过|已通过验收", reply))):
        s.update(status="incomplete", ticket=None)
        record(folder, s, "incomplete")
        return {"systemMessage": "交付未验证。%s。已停止自动继续，请勿按通过处理。" % why}
    s["retry"] += 1
    record(folder, s, "continue")
    return {"decision": "block", "reason": (
        "交付自审尚未通过，%s。按 %s 查询 status，核对本次最终版本并补验。"
        "本次上限 %d 轮，已用 %d 轮。本提示不增加轮数或操作授权。"
        "受阻或已用尽时请明确说明未通过及影响，不要重复提交原结论。"
        % (why, GUIDE, s["limit"], s["round"]))}


def hook(event):
    name, session = event.get("hook_event_name"), event.get("session_id")
    if name not in (PROMPT, "SubagentStop", "Stop") or not session:
        return {}
    if not (ROOT / sha(session) / "current.json").exists():
        if name != PROMPT or not (deliverable(event.get("prompt", "")) or "自审" in event.get("prompt", "")):
            return {}
    with locked(session) as (folder, state):
        return {PROMPT: start, "SubagentStop": peer_result, "Stop": stop}[name](folder, state, event)


def plan(args):
    files = [Path(p).absolute() for p in args.files]
    require(bool(files) != args.chat, "请选择成品文件或 --chat 之一")
    require(len(set(files)) == len(files), "不可重复登记同一文件")
    pairs = [(Path(a).absolute(), Path(b).absolute()) for a, b in args.cases]
    suite = Path(args.suite).absolute() if args.suite else None
    require(args.need or pairs or suite or args.peer, "请按原始要求指定 --need、--cases、--suite 或 --peer")
    evidence = [p for pair in pairs for p in pair]
    tests = sorted(suite.rglob("*.py")) if suite else []
    require(not suite or tests, "未找到测试代码")
    require(not set(files) & set(tests), "测试代码与成品请分开登记")
    fixed = fingerprints([a for a, _ in pairs] + tests)
    spec = [list(map(str, files)), args.chat, args.peer, args.need, args.reject,
            list(map(str, evidence)), str(suite), fixed]
    identity = sha(json.dumps(spec, sort_keys=True))
    return files, pairs, suite, evidence + tests, identity


def summary(s):
    return {key: s[key] for key in ("task", "limit", "round", "phase", "retry", "status", "version", "require_peer",
            "counts", "ticket", "stalled") if key in s}


def inspect(session, args):
    files, pairs, suite, support, identity = plan(args)
    chat = sys.stdin.read().strip() if args.chat else None
    with locked(session) as (folder, s):
        resolve_reply(folder, s)
        require(s and s.get("limit") and s["status"] not in ("closed", "incomplete"),
                "尚未收到本任务的轮数选择、已跳过或已结束。请先查 status")
        require(not s.get("stalled"), "同一问题连续未改善，保留未通过结论")
        require(not s.get("require_peer") or args.peer, "本任务要求独立评审，需加入 --peer")
        require(not s.get("plan") or s["plan"] == identity, "验收范围、预期或标准发生变化，不能沿用旧任务放宽条件")
        first = not s["round"]
        if first:
            require(not args.recheck and not args.next, "请先进行初查")
        elif args.next:
            require(s["phase"] == "recheck" and s["round"] < s["limit"], "尚未复验或轮数已用完")
        else:
            require(args.recheck and s["phase"] == "check", "已初查请用 --recheck，复验后仍要修再用 --next")
        if first or args.next:
            s["round"] += 1
        attempt = secrets.token_hex(12)
        directory = private_dir(folder / s["task"] / attempt)
        s.update(plan=identity, attempt=attempt, phase="recheck" if args.recheck else "check",
                 status="checking", ticket=None, peer=None, proof=None, counts=[], hashes={}, screens={},
                 suite=str(suite) if suite else None,
                 tests=sorted(str(p) for p in suite.rglob("*.py")) if suite else [])
        record(folder, s, "begin")
    try:
        paths = files + support
        before = fingerprints(paths)
        target_hashes = [sha(chat)] if chat is not None else [before[str(p)] for p in files]
        if pairs:
            newest = max([p.stat().st_mtime_ns for p in files] or [0])
            require(all(b.stat().st_mtime_ns >= newest for _, b in pairs),
                    "实测结果早于本次成品，请重新取得实测")
        dependencies = {}
        facts, images = validate(files, args.need, args.reject, pairs, suite, directory, chat, dependencies)
        require(fingerprints(paths) == before, "检查期间成品或输入变化，需要复验")
        require(fingerprints(dependencies) == dependencies, "检查期间页面依赖已改变")
        before.update(dependencies)
        require(plan(args)[-1] == identity, "检查期间预期发生变化")
        screens = fingerprints(images)
        chat_hash = sha(chat) if chat is not None else None
        stamp = sha(json.dumps([before, chat_hash, identity], sort_keys=True))
    except Exception as exc:
        with locked(session) as (folder, s):
            if s.get("attempt") == attempt:
                code = str(exc) if isinstance(exc, Invalid) else type(exc).__name__
                if args.recheck:
                    issue = sha(code + str([fingerprint(p) for p in files if p.is_file()]) + (chat or ""))
                    s["stalled"] = s.get("last_issue") == issue
                    s["last_issue"] = issue
                s.update(status="failed")
                record(folder, s, "failed")
        raise
    with locked(session) as (folder, s):
        require(s.get("attempt") == attempt and s.get("status") == "checking", "任务已变化，旧证据不能复用")
        s.update(status="peer_pending" if args.peer else "verified", hashes=before,
                 version=stamp, screens=screens, chat=chat_hash, counts=facts,
                 ticket=attempt if args.peer else None,
                 review_code=receipt_code(target_hashes) if args.peer else None)
        record(folder, s, "measured")
        return dict(summary(s), pictures=images)


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    subs = parser.add_subparsers(dest="action", required=True)
    subs.add_parser("hook")
    subs.add_parser("status")
    identify = subs.add_parser("identify", help="从独立审阅的原件计算回执指纹，不读写验收状态")
    identify.add_argument("files", nargs="*")
    identify.add_argument("--chat", action="store_true")
    check = subs.add_parser("check")
    check.add_argument("files", nargs="*")
    check.add_argument("--chat", action="store_true")
    check.add_argument("--peer", action="store_true")
    check.add_argument("--need", action="append", default=[])
    check.add_argument("--reject", action="append", default=[])
    check.add_argument("--cases", nargs=2, action="append", default=[])
    check.add_argument("--suite")
    mode = check.add_mutually_exclusive_group()
    mode.add_argument("--recheck", action="store_true")
    mode.add_argument("--next", action="store_true")
    args = parser.parse_args()
    try:
        if args.action == "hook":
            result = hook(json.load(sys.stdin))
        elif args.action == "identify":
            require(bool(args.files) != args.chat, "按交付顺序给出全部文件，或用 --chat 传入原文")
            values = [sha(sys.stdin.read().strip())] if args.chat else [fingerprint(p) for p in args.files]
            result = {"review_code": receipt_code(values)}
        else:
            session = os.getenv("CODEX_THREAD_ID") or os.getenv("CODEX_SESSION_ID")
            require(session, "需要在当前 Codex 会话运行")
            if args.action == "status":
                with locked(session) as (folder, s):
                    resolve_reply(folder, s)
                    result = summary(s) if s else {"status": "inactive"}
                    if s.get("status") in ("verified", "closed") and not freshness(s):
                        result["status"] = "stale"
            else:
                result = inspect(session, args)
        print(json.dumps(result, ensure_ascii=False))
        return 0
    except Exception as exc:
        if args.action == "hook":
            print(json.dumps({"systemMessage": "交付自审记录异常，未验证。请检查本机配置。"}, ensure_ascii=False))
            return 0
        if isinstance(exc, ModuleNotFoundError):
            print("缺少检查依赖 " + str(exc.name), file=sys.stderr)
        else:
            print(str(exc) if isinstance(exc, Invalid) else "检查受阻：" + type(exc).__name__, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
