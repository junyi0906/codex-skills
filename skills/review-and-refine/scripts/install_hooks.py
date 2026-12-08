#!/usr/bin/env python3
"""Merge or remove only this skill's local hooks. Trust is always a separate user action."""
import argparse
import json
import os
from pathlib import Path
import shlex
import sys
import tempfile

EVENTS = ("UserPromptSubmit", "SubagentStop", "Stop")
TAG = "交付自审 · review-and-refine"
HOME = Path(os.getenv("CODEX_HOME") or Path.home() / ".codex").expanduser().resolve()
TARGET = HOME / "hooks.json"


def unique(items):
    result = {}
    for name, value in items:
        if name in result:
            raise ValueError("配置存在同名字段，已保留原件")
        result[name] = value
    return result


def install(action):
    if os.name != "posix" or sys.version_info < (3, 9):
        raise ValueError("自动接入需要 macOS 或 Linux 及 Python 3.9+")
    if TARGET.is_symlink():
        raise ValueError("hooks.json 是符号链接，已保留原件")
    old = TARGET.read_bytes() if TARGET.exists() else None
    data = json.loads(old.decode("utf-8-sig"), object_pairs_hook=unique) if old is not None else {}
    if not isinstance(data, dict) or not isinstance(data.get("hooks", {}), dict):
        raise ValueError("现有配置结构无效")
    hooks = data.setdefault("hooks", {})
    script = Path(__file__).resolve().with_name("review_gate.py")
    command = shlex.join([sys.executable, "-I", str(script), "hook"])
    count = 0
    for event in EVENTS:
        groups = hooks.get(event, [])
        if not isinstance(groups, list):
            raise ValueError("现有事件配置无效")
        found = False
        kept = []
        for group in groups:
            handlers = group["hooks"]
            if not isinstance(handlers, list):
                raise ValueError("现有处理器配置无效")
            rest = []
            for handler in handlers:
                cmd = handler.get("command", "")
                ours = (handler.get("statusMessage") == TAG and handler.get("type") == "command"
                        and "review_gate.py" in cmd and cmd.endswith(" hook"))
                if ours:
                    found = True
                    count += 1
                else:
                    if action == "install" and cmd == command:
                        raise ValueError("已有相同命令，未重复注册")
                    rest.append(handler)
            if rest or not handlers:
                kept.append(dict(group, hooks=rest))
        if action == "install":
            kept.append({"hooks": [{"type": "command", "command": command, "timeout": 20,
                                      "statusMessage": TAG}]})
        if kept:
            hooks[event] = kept
        elif found:
            del hooks[event]
    print(str(TARGET), "原有本技能处理器", count)
    if action in ("status", "preview"):
        if action == "preview":
            print(command, *EVENTS, sep="\n")
        return
    if action == "remove" and not count:
        return
    if old is not None and json.loads(old.decode("utf-8-sig")) == data:
        print("配置无变化")
        return
    HOME.mkdir(parents=True, exist_ok=True)
    if old is not None:
        with tempfile.NamedTemporaryFile(dir=HOME, prefix="hooks.before-review-", suffix=".bak",
                                         delete=False) as backup:
            backup.write(old)
            print("本地备份", backup.name)
    with tempfile.NamedTemporaryFile(dir=HOME, delete=False) as fp:
        temp = Path(fp.name)
        fp.write((json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode())
    try:
        if TARGET.is_symlink() or (TARGET.read_bytes() if TARGET.exists() else None) != old:
            raise ValueError("原配置已变动，未覆盖")
        temp.replace(TARGET)
    finally:
        temp.unlink(missing_ok=True)
    print("已登记，请在 Codex 中审阅并信任上述三个 Hook" if action == "install" else "已移除本技能的 Hook")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["preview", "install", "status", "remove"])
    try:
        install(parser.parse_args().action)
    except (ValueError, KeyError, TypeError, AttributeError, OSError) as exc:
        sys.exit("未能更新配置：" + str(exc))
