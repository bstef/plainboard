"""The code of a build that runs on a build server (plainboard_protocol/builds.py): a commit of a clone on
this runner as a git pack, without what the builder already has. Streamed: nothing is held in memory or on
disk, however large the repository is."""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import AsyncIterator
from pathlib import Path

from plainboard_protocol import WorkspaceSpec
from plainboard_protocol.builds import BuildPackSpec

from . import trains
from .workspace import WorkspaceError, resolve_workspace

CHUNK = 64 * 1024
FIRST_BYTES_SECONDS = 600  # git counts the objects before the pack begins


class NoCommit(WorkspaceError):
    """The clone or the commit is not here."""


def clone(spec: BuildPackSpec) -> Path:
    if (spec.train is None) == (spec.workspace is None):
        raise WorkspaceError("Name either a train or a workspace")
    if spec.train is not None:
        root = trains.trains_root().resolve()
        path = trains.folder(spec.train).resolve()
        if root not in path.parents:
            raise WorkspaceError("Not a train's clone")
    else:
        if not spec.folder:
            raise WorkspaceError("The clone's folder is missing")
        root = resolve_workspace(WorkspaceSpec(path=spec.workspace or ""))
        path = (root / spec.folder).resolve()
        if root not in path.parents:
            raise WorkspaceError("Not a folder of this workspace")
    if not (path / ".git").exists():
        raise NoCommit("There is no clone here")
    return path


async def _git(where: Path, *args: str, stdin: bytes | None = None) -> bytes:
    # No pipe without input: git may have ended before it is closed, which uvicorn's event loop takes as an error.
    proc = await asyncio.create_subprocess_exec("git", *args, cwd=str(where), stdin=asyncio.subprocess.DEVNULL if stdin is None else asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    out, err = await proc.communicate(stdin)
    if proc.returncode:
        raise WorkspaceError(f"git {args[0]} failed: {err.decode(errors='replace').strip()[-500:]}")
    return out


async def _known(where: Path, commits: list[str]) -> set[str]:
    """Which of these commits the clone has."""
    out = await _git(where, "cat-file", "--batch-check=%(objectname) %(objecttype)", stdin="".join(f"{c}\n" for c in commits).encode())
    return {name for name, _, kind in (line.partition(" ") for line in out.decode().splitlines()) if kind == "commit"}


async def pack(spec: BuildPackSpec) -> AsyncIterator[bytes]:
    """The pack, once its first bytes are there: what goes wrong before that is raised here, what goes wrong
    later breaks the stream off."""
    where = clone(spec)
    if (await _git(where, "rev-parse", "--is-shallow-repository")).strip() == b"true":
        raise NoCommit("The clone is shallow: its history is not complete")
    known = await _known(where, [spec.commit, *spec.have])
    if spec.commit not in known:
        raise NoCommit(f"The commit {spec.commit[:12]} is not in this clone")
    revs = "".join(f"{line}\n" for line in [spec.commit, *(f"^{c}" for c in dict.fromkeys(spec.have) if c in known)])
    proc = await asyncio.create_subprocess_exec(
        "git", "pack-objects", "--revs", "--thin", "--stdout", "--delta-base-offset", "-q",
        cwd=str(where),
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )  # fmt: skip
    assert proc.stdin and proc.stdout and proc.stderr
    errors = asyncio.create_task(proc.stderr.read())
    try:
        proc.stdin.write(revs.encode())
        await proc.stdin.drain()
        proc.stdin.close()
        first = await asyncio.wait_for(proc.stdout.read(CHUNK), FIRST_BYTES_SECONDS)
        if not first:
            await proc.wait()
            raise WorkspaceError(f"git pack-objects failed: {(await errors).decode(errors='replace').strip()[-500:]}")
    except BaseException as exc:
        _kill(proc)
        errors.cancel()
        if isinstance(exc, (TimeoutError, ConnectionError, RuntimeError)):
            raise WorkspaceError("git pack-objects did not begin") from exc
        raise

    async def stream() -> AsyncIterator[bytes]:
        chunk = first
        try:
            while chunk:
                yield chunk
                chunk = await proc.stdout.read(CHUNK)
            if await proc.wait():
                raise WorkspaceError(f"git pack-objects failed: {(await errors).decode(errors='replace').strip()[-500:]}")
        finally:
            _kill(proc)
            errors.cancel()

    return stream()


def _kill(proc: asyncio.subprocess.Process) -> None:
    if proc.returncode is None:
        with contextlib.suppress(ProcessLookupError):
            proc.kill()
