"""Looks for the values of secrets in commits before they are pushed: in every new object (files of any kind, file
names, commit messages), so also in what a later commit of the same push removed again. Only names, commits and files
leave this module, never a value."""

from __future__ import annotations

import os
import subprocess
import tempfile
import time
from pathlib import Path

from plainboard_protocol import Credentials, SecretFinding

MIN_LENGTH = 6  # as the app's secrets.MIN_REDACT_LENGTH: shorter values are ordinary text
PIECE = 4 * 1024 * 1024
MOST_FOUND = 10  # per secret
SECONDS = 300.0


class ScanError(RuntimeError):
    pass


def values_of(creds: Credentials) -> dict[str, str]:
    """All a push of this work is checked for."""
    found = {**creds.secrets, **creds.guarded, "GH_TOKEN": creds.github_token or ""}
    return {name: value.strip() for name, value in found.items() if len(value.strip()) >= MIN_LENGTH}


def _env(env: dict[str, str] | None) -> dict[str, str]:
    return {**os.environ, "GIT_NO_LAZY_FETCH": "1", "GIT_OPTIONAL_LOCKS": "0", **(env or {})}


def git(cwd: Path, env: dict[str, str] | None, *args: str, stdin: bytes = b"") -> tuple[int, bytes]:
    try:
        done = subprocess.run(["git", *args], cwd=cwd, env=_env(env), input=stdin, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=SECONDS)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ScanError(f"git {args[0]}: {type(exc).__name__}") from exc
    return done.returncode, done.stdout


def commit_of(cwd: Path, env: dict[str, str] | None, name: str) -> str:
    """The commit a name stands for here; empty: none."""
    code, out = git(cwd, env, "rev-parse", "--verify", "-q", f"{name}^{{commit}}")
    return out.decode().strip() if code == 0 else ""


def scan(cwd: Path, values: dict[str, str], tips: list[str], known: list[str], base: list[str], env: dict[str, str] | None = None) -> list[SecretFinding]:
    """The values in what ``tips`` have and ``known`` (revisions, or ``--remotes=<name>``) lack. One that a branch of
    ``base`` holds already does not count: every change of that file would be refused."""
    if not values or not tips:
        return []
    span = [*tips, "--not", *known]
    hits = _hits(cwd, env, {name: value.encode() for name, value in values.items()}, span)
    if not hits:
        return []
    trees = [c for c in (commit_of(cwd, env, b) for b in base) if c]
    for tip in tips:
        trees += [out.decode().split()[0] for b in trees[: len(base)] if (out := git(cwd, env, "merge-base", b, tip)[1]).strip()]
    there = {name for name in {n for n, *_ in hits} if any(_holds(cwd, env, tree, values[name]) for tree in dict.fromkeys(trees))}
    found = []
    for name, sha, kind, path in hits:
        if name in there:
            continue
        for value in values.values():
            path = path.replace(value, "[secret]")
        if kind in ("commit", "tag"):
            commit, where = sha, "in its message"
        else:
            commit, where = _brought_by(cwd, env, sha, span) or tips[0], f"a file name in {path or 'the top folder'}" if kind == "tree" else f"file {path}"
        finding = SecretFinding(name=name, commit=commit, path=where)
        if finding not in found:
            found.append(finding)
    return found


def _hits(cwd: Path, env: dict[str, str] | None, values: dict[str, bytes], span: list[str]) -> list[tuple[str, str, str, str]]:
    """(secret, object, its kind, its path) for every new object with a value in it."""
    deadline = time.monotonic() + SECONDS
    overlap = max(map(len, values.values())) - 1
    hits: list[tuple[str, str, str, str]] = []
    wanted = dict(values)
    with tempfile.TemporaryFile() as errors:
        lister = subprocess.Popen(["git", "rev-list", "--objects", *span, "--"], cwd=cwd, env=_env(env), stdout=subprocess.PIPE, stderr=errors)
        reader = subprocess.Popen(
            ["git", "cat-file", "--buffer", "--batch=%(objectname) %(objecttype) %(objectsize) %(rest)"], cwd=cwd, env=_env(env), stdin=lister.stdout, stdout=subprocess.PIPE, stderr=errors
        )
        assert lister.stdout and reader.stdout
        lister.stdout.close()
        try:
            while header := reader.stdout.readline():
                sha, kind, size, path = (header.decode(errors="replace").rstrip("\n").split(" ", 3) + ["", "", ""])[:4]
                if not size.isdigit():
                    continue  # missing here (a partial clone): then it is not new either
                left, before, seen = int(size), b"", set()
                while left:
                    piece = reader.stdout.read(min(left, PIECE))
                    if not piece:
                        raise ScanError("git cat-file ended early")
                    left -= len(piece)
                    data = before + piece if before else piece
                    seen |= {name for name, value in wanted.items() if name not in seen and value in data}
                    before = data[-overlap:] if left and overlap else b""
                    if time.monotonic() > deadline:
                        raise ScanError(f"it took longer than {int(SECONDS)} s")
                reader.stdout.read(1)
                hits += [(name, sha, kind, path) for name in sorted(seen)]
                for name in seen:
                    if sum(h[0] == name for h in hits) >= MOST_FOUND:
                        del wanted[name]
                if not wanted:
                    return hits
            if lister.wait() or reader.wait():
                errors.seek(0)
                raise ScanError(errors.read().decode(errors="replace").strip()[-300:] or "git failed")
        finally:
            for proc in (reader, lister):
                if proc.poll() is None:
                    proc.kill()
                proc.wait()
            reader.stdout.close()
    return hits


def _holds(cwd: Path, env: dict[str, str] | None, tree: str, value: str) -> bool:
    lines = [line for line in value.splitlines() if line.strip()]
    code, out = git(cwd, env, "grep", "-l", "-z", "-a", "-F", "-f", "-", tree, stdin=max(lines, key=len).encode() + b"\n")  # by stdin: a command line is seen by all
    if code or len(lines) == 1:
        return code == 0
    return any(value.encode() in git(cwd, env, "cat-file", "blob", name.decode())[1] for name in out.split(b"\0") if name)


def _brought_by(cwd: Path, env: dict[str, str] | None, sha: str, span: list[str]) -> str:
    """The first of the new commits that has the object."""
    for line in git(cwd, env, "log", "--reverse", "--format=%H %T", *span, "--")[1].decode().splitlines():
        if line.endswith(f" {sha}"):  # its top folder: no diff names that
            return line.split()[0]
    out = git(cwd, env, "-c", "log.showRoot=true", "log", "--reverse", "--format=%H", "-m", "-t", "-s", f"--find-object={sha}", *span, "--")[1]
    return (out.decode().split() or [""])[0]
