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
from review_intent import Request, interpret
from review_questions import check_answers, questions
from review_turn import current

HOME = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex").expanduser().resolve()
ROOT = HOME / "review-and-refine" / "runs"
DAY = 86400
PROMPT = "UserPromptSubmit"
GUIDE = Path(__file__).resolve().parents[1] / "references" / "automatic-review.md"
ASK = "本次尚未选定自审轮数。请先询问 0 到 5 轮，等待用户答复，不要默认或代选。"



def sha(text):
    return digest(text.encode("utf-8"))


def receipt_code(file_digests):
    """Content only, in delivery order. A reviewer can compute this without the parent's state."""
    return sha("\n".join(file_digests))[:24]


def choice(prompt, waiting=False):
    return interpret(prompt, waiting).limit


def deliverable(prompt):
    return interpret(prompt).requested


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
    if state.get("receipt") and what in ("measured", "independent-review", "closed", "incomplete"):
        save(Path(state["receipt"]), summary(state))


def context(s, extra=""):
    msg = ASK if s["limit"] is None else "本次用户选了最多 %d 轮。不要重复询问。" % s["limit"]
    if s.get("require_questions"):
        msg += "先按接手者要做的事提问，再从指定成品取证，检查时使用 --questions。"
    msg += extra
    return {"hookSpecificOutput": {"hookEventName": PROMPT,
            "additionalContext": "交付自审。%s 交付前按 %s 运行本机检查。仅操作获准成品。" % (msg, GUIDE)}}


def new_task(folder, s, turn, request, origin="prompt_hook"):
    s.clear()
    s.update(task=secrets.token_hex(10), turn=turn, seen_turn=turn, origin=origin, start=int(time.time()),
             limit=request.limit, round=0, retry=0, require_peer=request.peer,
             require_questions=request.questions,
             status="waiting" if request.limit is None else ("ready" if request.limit else "skipped"))
    record(folder, s, "selection")


def scope_answer(text, question_id):
    try:
        data = json.loads(text.strip().split(">", 1)[1].rsplit("<", 1)[0])
        return next((v["answer"].strip() for v in data if isinstance(v, dict)
                     and isinstance(v.get("question"), str) and sha(v["question"].strip()) == question_id
                     and isinstance(v.get("answer"), str) and v["answer"].strip()), "")
    except (ValueError, IndexError, TypeError):
        return ""


def resume_scope(folder, s, turn):
    s.update(turn=turn, status="stale" if s["round"] else "ready")
    for key in ("scope_question", "scope_reply", "scope_offset", "scope_warned", "scope_active"):
        s.pop(key, None)
    record(folder, s, "scope-resumed")


def pending_input(folder, s, text, turn):
    if text.strip().startswith("<send_user_message_question_reply>"):
        text = scope_answer(text, s["scope_question"])
    if not text.strip() or text.lstrip().startswith("<environment_context>"):
        return {}
    request = interpret(text)
    deferred = bool(re.search(r"(?:等|待)我.{0,16}(?:确认|定下|决定|答复|回复).{0,12}再(?:审|验|做|继续|交)|"
                              r"^\s*(?:还没定|尚未确定|还没决定|待定|暂不决定)(?:[，。,!.！\s]|$)|"
                              r"\b(?:not decided yet|wait for my confirmation)\b", text, re.I))
    s["scope_reply"] = {"turn": turn, "request": request._asdict(), "deferred": deferred}
    return context(s, "上一项用途问题在等答复。若这条已明确回答该问题，运行 resume 沿用原任务；"
                   "若明确另有成品委托，运行 resume --new-task。普通插问可直接答。")


def start(folder, s, event):
    text, turn = event.get("prompt", ""), event.get("turn_id")
    if not turn or not isinstance(text, str):
        return {}
    if s.get("status") == "clarifying":
        return pending_input(folder, s, text, turn)
    if s.get("turn") == turn and s.get("status") not in ("waiting", "idle"):
        return {}
    waiting = s.get("status") == "waiting" and time.time() - s["start"] < DAY
    request = interpret(text, waiting)
    limit = request.limit
    if waiting and request.answer:
        s.update(turn=turn, limit=limit, status="ready" if limit else "skipped", retry=0,
                 require_peer=s.get("require_peer", False) or request.peer)
        record(folder, s, "selection")
    elif request.requested:
        new_task(folder, s, turn, request)
    else:
        return {}
    # Keep only the path to this session's own local transcript, if present.
    s["transcript"] = event.get("transcript_path")
    return {} if limit == 0 else context(s)


def resolve_reply(folder, s):
    """Optional fallback for a desktop choice delivered as steering within the same turn."""
    clarifying = s.get("status") == "clarifying"
    if not (clarifying or s.get("status") == "waiting") or not s.get("transcript"):
        return
    if clarifying and s.get("scope_reply", {}).get("turn", s["turn"]) != s["turn"]:
        return
    try:
        path = Path(s["transcript"]).resolve()
        if not path.is_relative_to(HOME / "sessions") or not path.is_file():
            return
        with path.open("rb") as fp:
            # Current desktop recordings have a session header. Their budget reply must match
            # the question actually asked in the same turn, even in a very long conversation.
            if not clarifying and b'"session_meta"' in fp.readline():
                return
            offset = s.get("scope_offset", 0) if clarifying else 0
            begin = max(offset, path.stat().st_size - 4_000_000, 0)
            fp.seek(begin)
            active = bool(clarifying and begin == offset and s.get("scope_active", bool(offset)))
            for line in fp:
                try:
                    item = json.loads(line)
                except ValueError:
                    continue
                p = item.get("payload", {})
                if item.get("type") == "turn_context" or (item.get("type") == "event_msg"
                                                         and p.get("type") == "task_started"):
                    active = p.get("turn_id") == s["turn"]
                if clarifying:
                    s.update(scope_offset=fp.tell(), scope_active=active)
                if not active:
                    continue
                if item.get("type") == "event_msg" and p.get("type") == "user_message":
                    msg = p.get("message", "")
                elif item.get("type") == "response_item" and p.get("role") == "user":
                    msg = "".join(x.get("text", "") for x in p.get("content", [])
                                  if x.get("type") == "input_text")
                else:
                    continue
                if not isinstance(msg, str):
                    continue
                if clarifying:
                    if msg.strip().startswith("<send_user_message_question_reply>") or (offset and not msg.lstrip().startswith("<")):
                        pending_input(folder, s, msg, s["turn"])
                    continue
                if not msg.strip().startswith("<send_user_message_question_reply>"):
                    continue
                limit = choice(msg, True)
                if limit is not None:
                    s.update(limit=limit, status="ready" if limit else "skipped", retry=0)
                    record(folder, s, "user-reply")
                    break
    except (OSError, TypeError, AttributeError):
        return


def sync_current(folder, s, session, *, event=None, recover=False):
    """Bind only a live, host-recorded turn. Recovery accepts no caller-supplied ID or budget."""
    event = event or {}
    hint = event.get("transcript_path") or s.get("seen_transcript") or s.get("transcript")
    waiting_turn = s.get("turn") if s.get("status") == "waiting" and time.time() - s["start"] < DAY else None
    view = current(HOME, session, hint, waiting_turn)
    if not view or not view.active or (event.get("turn_id") and event["turn_id"] != view.id):
        return view
    if s.get("status") == "clarifying":
        return view
    if s.get("turn") == view.id or view.continues_waiting:
        if s.get("status") == "waiting" and view.choice is not None:
            s.update(turn=view.id, seen_turn=view.id, limit=view.choice, status="ready" if view.choice else "skipped", retry=0)
            record(folder, s, "user-reply")
        return view
    # A missed trigger in an already running turn is repaired from the user's own request.
    # Ordinary status queries only adopt a turn that the live hook has observed.
    if not (event.get("turn_id") == view.id or s.get("seen_turn") == view.id or recover):
        return view
    request = view.request
    if not request.requested and view.choice is None:
        return view
    request = Request(True, view.choice if view.choice is not None else request.limit,
                      False, request.peer, request.questions or view.diagram_question)
    source = "current_turn_recovery" if recover else ("desktop_reply" if view.choice is not None else "prompt_hook")
    new_task(folder, s, view.id, request, source)
    s.update(transcript=str(view.path), seen_turn=view.id, seen_transcript=str(view.path))
    return view


def observed_now(s, view):
    # An outstanding purpose question remains visible across side questions. Checks are
    # explicitly blocked while it is outstanding; it cannot be used as an acceptance.
    if s.get("status") == "clarifying":
        return True
    if not view:
        return bool(s.get("turn") and s.get("turn") == s.get("seen_turn"))
    return s.get("turn") == view.id


def scope_command(folder, s, args):
    if args.action == "clarify":
        q = args.question.strip()
        if s.get("status") == "clarifying" and s.get("scope_question") == sha(q):
            return summary(s)
        require(q and s.get("limit") and s["status"] in {"ready", "stale", "failed", "verified", "peer_pending"},
                "只能在已选轮数、尚未结束的任务中登记一个具体问题")
        path = Path(s["transcript"]).resolve() if s.get("transcript") else None
        offset = path.stat().st_size if path and path.is_relative_to(HOME / "sessions") and path.is_file() else 0
        s.update(status="clarifying", scope_question=sha(q), scope_offset=offset,
                 scope_warned=False, ticket=None, attempt=None, proof=None, peer=None)
        record(folder, s, "scope-question")
        return summary(s)
    candidate = s.get("scope_reply")
    require(s.get("status") == "clarifying" and candidate, "尚无可接续的用户答复")
    if args.new_task:
        req = Request(**candidate["request"])
        require(req.requested, "当前答复未识别为新的成品委托")
        transcript = s.get("transcript")
        new_task(folder, s, candidate["turn"], req)
        s["transcript"] = transcript
    else:
        require(not candidate.get("deferred"), "用户要求等待确认，请保留待答状态")
        resume_scope(folder, s, candidate["turn"])
    return summary(s)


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
    turn = event.get("turn_id")
    if not s or not turn:
        return {}
    resolve_reply(folder, s)
    if s.get("status") == "clarifying":
        if turn in (s.get("turn"), s.get("scope_reply", {}).get("turn")):
            reply = event.get("last_assistant_message") or ""
            if not s.get("scope_warned") and re.search(r"全部通过|整体通过|已通过验收|自审通过|已完成自审", reply):
                s["scope_warned"] = True
                return {"decision": "block", "reason": "关键用途尚待答复或接续，不能按已验收交付。"}
            return {"systemMessage": "用途待确认，原任务和轮数已保留，当前交付未验收。"}
        return {}
    if s.get("turn") != turn:
        return {}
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
        if name == "SubagentStop" or (not event.get("transcript_path") and
                                     (name != PROMPT or not deliverable(event.get("prompt", "")))):
            return {}
    with locked(session) as (folder, state):
        if name == PROMPT:
            text = event.get("prompt", "")
            structured = isinstance(text, str) and text.lstrip().startswith("<send_user_message_question_reply>") and "questionItemId" in text
            result = {} if structured and state.get("status") != "clarifying" else start(folder, state, event)
            if event.get("turn_id") and (event.get("transcript_path") or state.get("task") or state.get("seen_transcript")):
                state["seen_turn"] = event["turn_id"]
                if event.get("transcript_path"):
                    state["seen_transcript"] = event["transcript_path"]
            if structured and state.get("status") != "clarifying":
                sync_current(folder, state, session, event=event)
                if state.get("turn") == event.get("turn_id") and state.get("status") == "ready":
                    result = context(state)
            return result
        if name == "Stop":
            sync_current(folder, state, session, event=event)
            return stop(folder, state, event)
        return peer_result(folder, state, event)


def plan(args, *, peer=None):
    files = [Path(p).absolute() for p in args.files]
    require(bool(files) != args.chat, "请选择成品文件或 --chat 之一")
    require(len(set(files)) == len(files), "不可重复登记同一文件")
    pairs = [(Path(a).absolute(), Path(b).absolute()) for a, b in args.cases]
    suite = Path(args.suite).absolute() if args.suite else None
    require(args.need or pairs or suite or args.peer or args.questions,
            "请按原始要求指定 --need、--cases、--suite、--questions 或 --peer")
    evidence = [p for pair in pairs for p in pair]
    tests = sorted(suite.rglob("*.py")) if suite else []
    require(not suite or tests, "未找到测试代码")
    require(not set(files) & set(tests), "测试代码与成品请分开登记")
    fixed = fingerprints([a for a, _ in pairs] + tests)
    spec = [list(map(str, files)), args.chat, args.peer if peer is None else peer, args.need, args.reject,
            list(map(str, evidence)), str(suite), fixed]
    identity = sha(json.dumps(spec, sort_keys=True))
    return files, pairs, suite, evidence + tests, identity


def summary(s):
    result = {key: s[key] for key in ("task", "turn", "origin", "limit", "round", "phase", "retry", "status", "version", "require_peer",
              "require_questions", "counts", "ticket", "stalled", "artifacts", "receipt") if key in s}
    if s.get("status") == "clarifying":
        result.update(reply_received=bool(s.get("scope_reply")), wait_requested=bool(s.get("scope_reply", {}).get("deferred")))
    return result


def inspect(session, args):
    files, pairs, suite, support, identity = plan(args)
    chat = sys.stdin.read().strip() if args.chat else None
    targets = {"@chat"} if args.chat else {str(p.resolve()) for p in files}
    rows, seals = {}, set()
    if args.questions:
        expected, observed = (Path(p).absolute() for p in args.questions)
        require(not expected.samefile(observed)
                and not any(p.samefile(f) for p in (expected, observed) for f in files),
                "接手问题、实测与成品必须分开")
        rows, seals = questions(expected, targets)
        support += [expected, observed]
    with locked(session) as (folder, s):
        view = sync_current(folder, s, session)
        require(observed_now(s, view), "当前轮次没有这份验收任务，不能沿用前一项的选择或凭据")
        resolve_reply(folder, s)
        require(s and s.get("limit") and s["status"] not in ("closed", "incomplete"),
                "尚未收到本任务的轮数选择、已跳过或已结束。请先查 status")
        require(s["status"] != "clarifying", "用途待确认，请先取得并接续用户答复")
        require(not s.get("stalled"), "同一问题连续未改善，保留未通过结论")
        require(not s.get("require_peer") or args.peer, "本任务要求独立评审，需加入 --peer")
        require(not s.get("require_questions") or rows, "请用 --questions 核对接手者能从指定成品作出的决定")
        require(set(s.get("question_seals", ())) <= seals, "新问题可以追加，原问题、目标成品和预期须保留")
        if s.get("plan") and s["plan"] != identity:
            require(args.peer and s["plan"] == plan(args, peer=False)[-1],
                    "验收范围、预期或标准发生变化，不能沿用旧任务放宽条件")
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
        s.update(plan=identity, question_seals=sorted(seals), attempt=attempt, phase="recheck" if args.recheck else "check",
                 status="checking", ticket=None, peer=None, proof=None, counts=[], hashes={}, screens={}, receipt=None, artifacts={},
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
        if rows:
            require(questions(expected, targets)[1] == seals, "检查期间接手问题或预期已变")
            versions = ({"@chat": receipt_code(target_hashes)} if args.chat else
                        {str(p.resolve()): receipt_code([before[str(p)]]) for p in files})
            facts.append(check_answers(rows, observed, versions, chat, peer=args.peer))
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
                 artifacts={str(p): before[str(p)] for p in files},
                 receipt=str(directory / "receipt.json"),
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
    subs.add_parser("sync-current", help="从本聊天当前正在进行的真实委托或已答选择题恢复登记")
    clarify = subs.add_parser("clarify", help="登记将要问用户的用途问题，保留本次轮数")
    clarify.add_argument("question")
    resume = subs.add_parser("resume", help="接续已实际收到的自由文字答复")
    resume.add_argument("--new-task", action="store_true", help="按用户当前这条新的成品委托重新询问轮数")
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
    check.add_argument("--questions", nargs=2, metavar=("EXPECTED", "OBSERVED"),
                       help="从指定成品回答接手问题，逐题校验预期、版本与位置。问题可追加")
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
            if args.action in ("status", "sync-current", "clarify", "resume"):
                with locked(session) as (folder, s):
                    if args.action == "sync-current":
                        require(s.get("transcript") or s.get("seen_transcript"), "当前聊天缺少宿主记录的 Hook 绑定")
                    view = sync_current(folder, s, session, recover=args.action == "sync-current")
                    resolve_reply(folder, s)
                    if args.action in ("status", "sync-current"):
                        if args.action == "sync-current":
                            require(view and view.active and s.get("turn") == view.id, "没有可恢复的当前委托或本轮已答的轮数问题")
                        result = summary(s) if s.get("task") and observed_now(s, view) else {"status": "inactive"}
                        if result["status"] == "inactive" and (view or s.get("task")):
                            result["turn"] = view.id if view else s.get("seen_turn")
                            if s.get("task"):
                                result["previous_task"] = s["task"]
                        if result["status"] in ("verified", "closed") and not freshness(s):
                            result["status"] = "stale"
                    else:
                        result = scope_command(folder, s, args)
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
