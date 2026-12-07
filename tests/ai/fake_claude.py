#!/usr/bin/env python3
"""Stand-in for the real `claude` program, driven by FAKE_CLAUDE_MODE."""
from __future__ import annotations

import json
import os
import sys
import time

mode = os.environ.get("FAKE_CLAUDE_MODE", "ok")
args = sys.argv[1:]

ANSWER = '```json\n{"ok": true, "assistant": "Fake", "greeting": "hi"}\n```'


def main() -> int:
    if mode == "hang":
        time.sleep(60)
        return 0
    if args[:2] == ["auth", "status"]:
        if mode == "logged_out":
            print('{"loggedIn": false}')
            return 1
        if mode == "error":
            sys.stderr.write("boom\n")
            return 2
        if mode == "garbage":
            print("this is not json")
            return 0
        print(json.dumps({"loggedIn": True, "authMethod": "claude.ai"}))
        return 0
    if "-p" in args:
        stdin = sys.stdin.read()
        if mode == "logged_out":
            sys.stderr.write("Not logged in. Please run claude auth login.\n")
            return 1
        if mode == "error":
            sys.stderr.write("boom\n")
            return 2
        if mode == "garbage":
            print("this is not json")
            return 0
        if mode == "badresult":
            print(json.dumps({"result": 5}))
            return 0
        if mode == "echo":
            info = {"stdin_len": len(stdin), "argv": args}
            print(json.dumps({"result": json.dumps(info)}))
            return 0
        print(json.dumps({"result": ANSWER}))
        return 0
    return 3


if __name__ == "__main__":
    sys.exit(main())
