"""The agents' side of the check before a push: hands the refs git is about to push to the runner (push_check.py),
which knows the secrets, and prints its answer. Only the standard library: it must start fast."""

import json
import os
import socket
import sys

SECONDS = 900.0
GIT = ("GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_OBJECT_DIRECTORY", "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_NAMESPACE")


def main() -> int:
    refs = sys.stdin.read()
    if not refs.strip():
        return 0
    ask = {
        "token": os.environ.get("PLAINBOARD_PUSH_CHECK", ""),
        "remote": sys.argv[1] if len(sys.argv) > 1 else "",
        "url": sys.argv[2] if len(sys.argv) > 2 else "",
        "refs": refs,
        "cwd": os.getcwd(),
        "env": {k: os.environ[k] for k in GIT if k in os.environ},
    }
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as line:
            line.settimeout(SECONDS)
            line.connect(os.environ.get("PLAINBOARD_PUSH_SOCKET", ""))
            line.sendall(json.dumps(ask).encode() + b"\n")
            with line.makefile("rb") as answer:
                said = json.loads(answer.readline())
    except (OSError, ValueError) as exc:
        print(f"PlainBoard could not check this push for secrets ({exc}), so nothing was uploaded. Push again in a new command.", file=sys.stderr)
        return 1
    if said.get("text"):
        print(said["text"], file=sys.stderr)
    return 0 if said.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
