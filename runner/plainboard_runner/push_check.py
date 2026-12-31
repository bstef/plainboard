"""An agent's ``git push`` is refused before anything leaves the machine when its commits hold the value of a secret.

The agents' ``git`` is a small wrapper on their PATH: only for a push it points ``core.hooksPath``, for that one command
and by its environment, at hooks that ask the runner and then run the repository's own hook. Nothing is written into the
repository, and tools that install or look for hooks see it as it is. The values stay in the runner's memory: a turn's
or job's environment only has a token that stands for them (``environment``), and the answer has names, commits and files."""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import hmac
import json
import logging
import os
import secrets
import shutil
import sys
import tempfile
from collections import OrderedDict
from pathlib import Path
from typing import Any

from plainboard_protocol import Credentials
from plainboard_protocol.secret_findings import listed

from . import secret_scan

log = logging.getLogger(__name__)

TOKEN, SOCKET = "PLAINBOARD_PUSH_CHECK", "PLAINBOARD_PUSH_SOCKET"
MARK = "# Of PlainBoard, written anew at each start"
KEPT = 1000  # sets of values: one per project and state of its secrets
LINE = 16 * 1024 * 1024
# Client hooks git may run during a command that pushes: with core.hooksPath set, each has to lead to the repository's own.
HOOKS = (
    "applypatch-msg", "pre-applypatch", "post-applypatch", "pre-commit", "pre-merge-commit", "prepare-commit-msg", "commit-msg", "post-commit",
    "pre-rebase", "post-checkout", "post-merge", "pre-push", "reference-transaction", "pre-auto-gc", "post-rewrite", "post-index-change",
)  # fmt: skip

WRAPPER = r"""#!/bin/sh
@MARK@: git, with a check for secrets before a push (push_check.py).
if [ -z "$PLAINBOARD_PUSH_CHECK" ] || [ ! -x '@HOOKS@/pre-push' ]; then exec '@GIT@' "$@"; fi
name=
skip=
for word; do
  if [ -n "$skip" ]; then skip=; continue; fi
  case "$word" in
    -C|-c|--git-dir|--work-tree|--namespace|--config-env|--attr-source) skip=1 ;;
    -*) ;;
    *) name=$word; break ;;
  esac
done
case "$name" in
  push) ;;
  submodule|subtree|rebase|bisect)
    case "$*" in *push*) ;; *) exec '@GIT@' "$@" ;; esac ;;
  ''|add|apply|branch|cat-file|checkout|cherry-pick|clean|clone|commit|config|describe|diff|diff-index|diff-tree|fetch|for-each-ref|grep|hash-object|init|log|ls-files|ls-remote|ls-tree|merge|merge-base|pull|remote|reset|restore|rev-list|rev-parse|show|show-ref|stash|status|switch|symbolic-ref|tag|update-index|update-ref|version|worktree)
    exec '@GIT@' "$@" ;;
  *)
    case "$('@GIT@' config --get "alias.$name" 2>/dev/null)" in *push*) ;; *) exec '@GIT@' "$@" ;; esac ;;
esac
n=${GIT_CONFIG_COUNT:-0}
export "GIT_CONFIG_KEY_$n=core.hooksPath" "GIT_CONFIG_VALUE_$n=@HOOKS@" "GIT_CONFIG_COUNT=$((n + 1))" "PLAINBOARD_PUSH_CONFIG=$n"
exec '@GIT@' "$@"
"""

HOOK = r"""#!/bin/sh
@MARK@: the check before a push, then the repository's own hook.
name=${0##*/}
n=$PLAINBOARD_PUSH_CONFIG
if [ -n "$n" ]; then
  unset "GIT_CONFIG_KEY_$n" "GIT_CONFIG_VALUE_$n" PLAINBOARD_PUSH_CONFIG
  if [ "$n" = 0 ]; then unset GIT_CONFIG_COUNT; else export "GIT_CONFIG_COUNT=$n"; fi
fi
own=$('@GIT@' rev-parse --git-path hooks)/$name
if [ ! -x "$own" ] || [ "$own" -ef "$0" ]; then own=; fi
if [ "$name" = pre-push ]; then
  refs=$(cat; echo .)
  refs=${refs%.}
  printf '%s' "$refs" | '@PYTHON@' -I -S '@SCRIPT@' "$@" || exit 1
  if [ -z "$own" ]; then exit 0; fi
  printf '%s' "$refs" | "$own" "$@"
  exit $?
fi
if [ -n "$own" ]; then exec "$own" "$@"; fi
exit 0
"""

_known: OrderedDict[str, dict[str, str]] = OrderedDict()
_salt = secrets.token_bytes(32)
_socket: str = ""
_server: asyncio.Server | None = None
_scans: asyncio.Semaphore | None = None


def _write(path: Path, text: str) -> None:
    fresh = path.with_name(f".{path.name}.{os.getpid()}")
    fresh.write_text(text)
    fresh.chmod(0o755)
    os.replace(fresh, path)


def install() -> None:
    """Put the wrapper on the agents' PATH, like ``pb-build`` (build_command.install), and its hooks beside the runner's data."""
    here = Path(__file__).absolute()
    folder = os.environ.get("PLAINBOARD_COMMANDS") or (str(Path.home() / ".local/bin") if here.is_relative_to("/opt/plainboard") else "")
    if not folder:
        return
    target = Path(folder) / "git"
    if target.exists() and MARK not in target.read_bytes()[:200].decode(errors="replace"):
        log.warning("%s is not PlainBoard's: pushes are only checked when a branch is handed over", target)
        return
    elsewhere = os.pathsep.join(p for p in os.environ.get("PATH", os.defpath).split(os.pathsep) if p and Path(p).absolute() != target.parent.absolute())
    real = shutil.which("git", path=elsewhere)
    if real is None:
        return
    hooks = Path.home() / ".plainboard" / "push-check" / "hooks"

    def filled(text: str) -> str:
        for name, value in {"MARK": MARK, "GIT": real, "HOOKS": str(hooks), "PYTHON": sys.executable, "SCRIPT": str(here.with_name("push_hook.py"))}.items():
            text = text.replace(f"@{name}@", value)
        return text

    hooks.mkdir(parents=True, exist_ok=True)
    for name in HOOKS:
        _write(hooks / name, filled(HOOK))
    target.parent.mkdir(parents=True, exist_ok=True)
    _write(target, filled(WRAPPER))


async def start() -> None:
    global _socket, _server, _scans
    folder = tempfile.mkdtemp(prefix="plainboard-push-")  # only for this user
    _scans = asyncio.Semaphore(4)
    _server = await asyncio.start_unix_server(_serve, path=f"{folder}/socket", limit=LINE)
    _socket = f"{folder}/socket"


async def stop() -> None:
    global _socket, _server
    folder, _socket = _socket, ""
    if _server is not None:
        _server.close()
        _server = None
    if folder:
        shutil.rmtree(Path(folder).parent, ignore_errors=True)


def environment(creds: Credentials) -> dict[str, str]:
    """What the shell of a turn or job needs for its pushes to be checked."""
    values = secret_scan.values_of(creds)
    if not _socket or not values:
        return {}
    token = hmac.new(_salt, json.dumps(values, sort_keys=True).encode(), hashlib.sha256).hexdigest()
    _known[token] = values
    _known.move_to_end(token)
    while len(_known) > KEPT:
        _known.popitem(last=False)
    return {TOKEN: token, SOCKET: _socket}


async def _serve(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    try:
        ask = json.loads(await reader.readline())
        values = _known.get(ask.get("token", ""))
        if values is None:
            answer = {"ok": False, "text": "PlainBoard could not check this push for secrets (its runner restarted), so nothing was uploaded. Push again in a new command."}
        else:
            assert _scans is not None
            async with _scans:
                answer = await asyncio.to_thread(check, ask, values)
        writer.write(json.dumps(answer).encode() + b"\n")
        await writer.drain()
    except (OSError, ValueError, AttributeError) as exc:
        log.info("A question about a push was not answered: %s", exc)
    finally:
        writer.close()
        with contextlib.suppress(OSError):
            await writer.wait_closed()


def check(ask: dict[str, Any], values: dict[str, str]) -> dict[str, Any]:
    """``ask``: what git gives a pre-push hook (push_hook.py)."""
    cwd, env = Path(ask["cwd"]), {str(k): str(v) for k, v in (ask.get("env") or {}).items() if str(k).startswith("GIT_")}
    try:
        lines = [line.split() for line in ask["refs"].splitlines()]
        tips = list(dict.fromkeys(line[1] for line in lines if len(line) == 4 and line[1].strip("0")))
        there = [line[3] for line in lines if len(line) == 4 and line[3].strip("0")]
        remote = _remote(cwd, env, ask.get("remote", ""), ask.get("url", ""))
        known = [c for c in (secret_scan.commit_of(cwd, env, sha) for sha in dict.fromkeys(there)) if c]
        base = next((ref for name in ("HEAD", "main", "master") if secret_scan.commit_of(cwd, env, ref := f"refs/remotes/{remote or 'origin'}/{name}")), "")
        found = secret_scan.scan(cwd, values, tips, known + ([f"--remotes={remote}"] if remote else []), [base] if base else [], env)
    except (secret_scan.ScanError, OSError) as exc:
        log.warning("A push from %s could not be checked: %s", cwd, exc)
        return {"ok": False, "text": f"PlainBoard could not check this push for secrets, so nothing was uploaded: {exc}. Push fewer commits at once, or say so in your report if it stays that way."}
    if not found:
        return {"ok": True}
    log.warning("Refused a push from %s: %s", cwd, "; ".join(f"{f.name} in {f.commit[:12]}, {f.path}" for f in found))
    text = (
        f"PlainBoard refused this push, nothing was uploaded: its commits hold the value of a secret of this project.\n{listed(found)}\n"
        "Take the value out of every commit that is not pushed yet; removing it in a new commit is not enough. In the last commit: change or `git rm --cached` the file, then "
        "`git commit --amend`. In an earlier one: `git reset --soft` to the commit before it and commit again. Then push. Code reads a secret from its environment variable. "
        "Do not go around this with --no-verify: PlainBoard checks again before it lands a branch. If the value is an ordinary word and no secret, tell the user."
    )
    return {"ok": False, "text": text}


def _remote(cwd: Path, env: dict[str, str], name: str, url: str) -> str:
    """The remote a push goes to, whose branches are known here; a push to an address may be one to a remote too."""
    listing = [line.split() for line in secret_scan.git(cwd, env, "remote", "-v")[1].decode(errors="replace").splitlines()]
    names = [line[0] for line in listing if len(line) >= 3]
    return name if name in names else next((line[0] for line in listing if len(line) >= 3 and line[1] == url and line[2] == "(push)"), "")
