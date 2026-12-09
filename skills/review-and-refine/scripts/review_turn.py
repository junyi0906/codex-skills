"""Read only the current turn and matched desktop answers from this chat's own transcript."""
import json
import mmap
from pathlib import Path
import re
from typing import NamedTuple, Optional

from review_intent import Request, WRAPPER, interpret, user_answer


class Turn(NamedTuple):
    id: str
    active: bool
    request: Request
    choice: Optional[int]
    path: Path
    diagram_question: bool
    continues_waiting: bool


# The desktop writes JSONL. Locate real top-level boundary records before parsing user inputs.
# Search backwards by blocks: a long tool response cannot push a choice out of a fixed tail.
BOUNDARY = re.compile(br'"type"\s*:\s*"(?:task_started|turn_context|task_complete|turn_aborted)"')
RELEVANT = re.compile(br'"(?:role"\s*:\s*"user|type"\s*:\s*"user_message|name"\s*:\s*"(?:functions\.)?request_user_input(?:_async)?)"')
BLOCK = 256 * 1024
QUESTION_TOOLS = {"request_user_input_async", "request_user_input"}


def bounds(log, end=None, previous=None):
    end = len(log) if end is None else end
    latest, beginning = None, None
    while end:
        start = max(end - BLOCK, 0)
        # Cover a marker that straddles two blocks. Only the block owning its start yields it.
        matches = BOUNDARY.finditer(log, start, min(end + 40, len(log)))
        for m in reversed([m for m in matches if m.start() < end]):
            pos = log.rfind(b"\n", 0, m.start()) + 1
            stop = log.find(b"\n", m.end())
            if stop < 0:
                continue  # the host may still be appending this line
            try:
                row = json.loads(log[pos:stop])
            except ValueError:
                continue
            p = row.get("payload", {})
            kind = p.get("type") if row.get("type") == "event_msg" else row.get("type")
            if kind not in ("task_started", "task_complete", "turn_aborted", "turn_context"):
                continue
            turn = p.get("turn_id")
            if not turn:
                continue
            if latest is None:
                latest = turn
                if previous and previous != turn:
                    return None
                if kind in ("task_complete", "turn_aborted") and not previous:
                    return turn, False, stop + 1
            if turn != latest:
                return latest, True, beginning
            if kind in ("task_started", "turn_context"):
                beginning = pos
            if kind == "task_started":
                return latest, True, beginning
        end = start
    return (latest, True, beginning) if beginning is not None else None


def transcript(home, session, hint):
    root = home / "sessions"
    if not root.is_dir():
        return None
    # Never open arbitrary paths supplied with a check command or search other chats for a choice.
    if hint:
        path = Path(hint).resolve()
        if path.is_relative_to(root) and path.is_file():
            return path
    if re.fullmatch(r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}", session):
        paths = list(root.glob("*/*/*/rollout-*-" + session + ".jsonl"))
        if len(paths) == 1 and paths[0].resolve().is_relative_to(root):
            return paths[0]
    return None


def matched_answer(message, calls):
    if not message.endswith("</send_user_message_question_reply>"):
        return None, ""
    try:
        fields = json.loads(message[len(WRAPPER):message.rindex("</send_user_message_question_reply>")])
        confirmed = []
        for item in fields:
            if not isinstance(item, dict):
                continue
            key = item.get("questionItemId")
            if not isinstance(key, str):
                continue
            link = json.loads(key)
            if not isinstance(link, list) or len(link) != 3:
                continue
            tool, call_id, index = link
            if not isinstance(tool, str) or not isinstance(call_id, str) or type(index) != int or index < 0:
                continue
            question = item.get("question")
            if not isinstance(question, str) or not question or calls.get((tool, call_id, index)) != question:
                continue
            answer = user_answer(WRAPPER + json.dumps([item]) + "</send_user_message_question_reply>")
            if answer is not None:
                confirmed.append((answer, question))
        return confirmed[0] if len(confirmed) == 1 else (None, "")
    except (ValueError, TypeError, KeyError, AttributeError):
        return None, ""


def task_text(message):
    # Client environment blocks, tool outputs, quoted questions and delegated messages are not user requests.
    if message.startswith("# Files mentioned by the user:") and "## My request:" in message:
        return message.split("## My request:", 1)[1].strip()
    if message.startswith(("<", "# AGENTS.md instructions")):
        return ""
    return message


def remember_question(p, calls):
    tool = p.get("name", "").rsplit(".", 1)[-1]
    if p.get("type") != "function_call" or tool not in QUESTION_TOOLS or not isinstance(p.get("call_id"), str):
        return
    try:
        items = json.loads(p.get("arguments", ""))["questions"]
    except (ValueError, TypeError, KeyError):
        return
    if isinstance(items, list):
        for i, item in enumerate(items):
            if isinstance(item, dict):
                calls[(tool, p["call_id"], i)] = item.get("title", item.get("question"))


def current(home, session, hint=None, waiting_turn=None):
    path = transcript(home, session, hint)
    if not path:
        return None
    try:
        with path.open("rb") as fp:
            header = json.loads(fp.readline())
            if header.get("type") != "session_meta" or header.get("payload", {}).get("id") != session:
                return None
            with mmap.mmap(fp.fileno(), 0, access=mmap.ACCESS_READ) as log:
                window = bounds(log)
                if not window:
                    return None
                turn, active, offset = window
                request, answer, question = Request(), None, ""
                outstanding, carried = None, False
                if active:
                    calls = {}
                    log.seek(offset)
                    while log.tell() < len(log):
                        line = log.readline()
                        if not line.endswith(b"\n") or not RELEVANT.search(line):
                            continue
                        try:
                            event = json.loads(line)
                        except ValueError:
                            continue
                        kind = event.get("type")
                        p = event.get("payload", {})
                        owner = p.get("internal_chat_message_metadata_passthrough", {}).get("turn_id")
                        if owner and owner != turn:
                            continue
                        if kind == "response_item" and p.get("type") == "function_call":
                            remember_question(p, calls)
                            continue
                        if kind == "response_item" and p.get("role") == "user":
                            text = "".join(x.get("text", "") for x in p.get("content", []) if x.get("type") == "input_text")
                        elif kind == "event_msg" and p.get("type") == "user_message":
                            text = p.get("message", "")
                        else:
                            continue
                        if not isinstance(text, str):
                            continue
                        text = text.strip()
                        if text.startswith(WRAPPER):
                            picked, q = matched_answer(text, calls)
                            if picked is not None:
                                answer, question = picked, q
                            else:
                                outstanding = text
                        else:
                            directive = interpret(task_text(text))
                            if directive.requested:
                                request = directive
                    # Some app versions send a choice as a separate user turn. Only the
                    # immediately preceding still-waiting task can own that exact question.
                    if outstanding and answer is None and not request.requested and waiting_turn and waiting_turn != turn:
                        prior = bounds(log, offset, previous=waiting_turn)
                        if prior:
                            calls = {}
                            log.seek(prior[2])
                            while log.tell() < offset:
                                line = log.readline()
                                if b"request_user_input" not in line:
                                    continue
                                row = json.loads(line)
                                if row.get("type") == "response_item":
                                    remember_question(row.get("payload", {}), calls)
                            answer, question = matched_answer(outstanding, calls)
                            carried = answer is not None
                diagram_question = bool(re.search(r"(?:架构图|思维导图|流程图|时序图|工程交接)", question))
                return Turn(turn, active, request, answer, path, diagram_question, carried)
    except (OSError, ValueError, AttributeError, TypeError):
        return None

