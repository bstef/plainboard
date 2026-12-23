"""Build servers (#299): machines that only build, who may use them, and which build runs next and where.

A server's builder connects out with a token of its own (orchestration/build_servers.py); check runs of the
projects that switched it on run there (orchestration/builds.py). Two rights are needed, both looked at again
when a build is handed out: the server's (``BuildServer.share``: all projects, those the named people own, or
named projects) and the project's switch (``Project.build_settings``, off by default).

``choose`` decides alone, without the database or a clock of its own: from what waits, what runs, what the
servers have free and how long each project built lately. It never looks at a number of builds, only at
memory and CPU. Every build it leaves waiting gets a reason a person understands."""

from __future__ import annotations

import hashlib
import json
import re
import shlex
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from plainboard_protocol.builds import BuilderLimits
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import ACTIVE_BUILDS, Agent, Build, BuildServer, BuildStatus, Project, Repository, Task, User, utcnow
from ..schemas import BuildOut, BuildServerCreated, BuildServerIn, BuildServerName, BuildServerOut, BuildServerUpdate, BuildSettingsIn, BuildSettingsOut
from . import permissions
from . import runners as runner_service
from .errors import NotFound, ServiceError

TOKEN_PREFIX = "pbb_"  # never a runner's (pbr_): neither token opens the other's socket
ARM = ("aarch64", "arm64")
# What a build is expected to need until the same command ran in the same repository.
DEFAULT_MEMORY_MB, DEFAULT_CPUS = 4096, 2.0
MIN_MEMORY_MB = 512
MEMORY_MARGIN = 1.2  # over the highest of the last runs
LAST_RUNS = 5
RESERVE_MB, RESERVE_SHARE = 512, 0.05  # of a machine without a memory limit, left to its system
HALF_LIFE = 3600.0  # seconds after which build time counts half towards a project's share
USAGE_WINDOW = timedelta(hours=6)
RANK_STEP = 600.0  # a build that waited this much longer goes before one of the next more urgent kind
HOLD_AFTER = 600.0  # a build too big for what is free: after this no other takes the room it waits for
PLACED = 60.0  # counted for each build just started, so projects take turns

# Kinds, the most urgent first. ``AGENT``: what an agent starts itself (orchestration/agent_builds.py).
REPAIR, CHECK, PROMOTION, QUICK, AGENT = "repair", "check", "promotion", "quick_check", "agent"
RANK = {REPAIR: 0, CHECK: 1, PROMOTION: 1, QUICK: 1, AGENT: 2}

CANCELLED, LIMIT = "cancelled", "limit"  # Build.stop


# --- the project's side ---------------------------------------------------------------------


def settings_of(project: Project) -> BuildSettingsIn:
    return BuildSettingsIn.model_validate(project.build_settings or {})


def enabled(project: Project) -> bool:
    """The project's switch. Costs no query: whoever asks has the project."""
    return bool((project.build_settings or {}).get("enabled"))


def may_use(server: BuildServer, project: Project) -> bool:
    """Whether the server is shared with the project. ``people``: the projects those people own."""
    if server.share == "people":
        return project.owner_id is not None and project.owner_id in (server.user_ids or [])
    if server.share == "projects":
        return project.id in (server.project_ids or [])
    return server.share == "all"


def fingerprint(project: Project, server: BuildServer) -> str:
    """What the environment of the project's builds on this server is made from: where it failed, the server
    is used again once one of these changed."""
    image = settings_of(project).image
    return hashlib.sha256(json.dumps([image, project.setup_script, server.version]).encode()).hexdigest()[:16]


def broken(project: Project, server: BuildServer) -> bool:
    return (server.broken or {}).get(str(project.id)) == fingerprint(project, server)


def arch_ok(project: Project, server: BuildServer) -> bool:
    return (server.machine or {}).get("arch", "") not in ARM or settings_of(project).arm


def memory_of(server: BuildServer) -> int:
    """What builds may use together: the limit, or the machine less a small reserve."""
    machine = int((server.machine or {}).get("memory_mb") or 0)
    limit = (server.limits or {}).get("memory_mb")
    most = max(machine - max(RESERVE_MB, int(machine * RESERVE_SHARE)), 0)
    return min(limit, most) if limit and machine else limit or most


def cpus_of(server: BuildServer) -> float:
    machine = float((server.machine or {}).get("cpus") or 0)
    limit = (server.limits or {}).get("cpus")
    return min(limit, machine) if limit and machine else limit or machine or 1.0


async def settings_out(session: AsyncSession, hub, project: Project) -> BuildSettingsOut:
    """``hub``: the app's ``BuildServers``."""
    servers = [s for s in await _all(session) if may_use(s, project)]
    states = {s.id: hub.state(s)[0] for s in servers}
    reason = ""
    if not hub.runner_ready(project.id):
        reason = "The runner of this project is not connected or too old for builds on build servers. Its checks run on it as before."
    elif not servers:
        reason = "No build server is shared with this project. An admin adds and shares them."
    elif not (fitting := [s for s in servers if arch_ok(project, s)]):
        reason = "Only ARM servers are shared with this project, and it does not allow them."
    elif all(broken(project, s) for s in fitting):
        reason = "The image or setup script of this project fails on the build servers. They are used again once one of them changes."
    elif all(states[s.id] != "connected" for s in fitting):
        reason = "None of its build servers is ready right now."
    return BuildSettingsOut(**settings_of(project).model_dump(), servers=[BuildServerName(id=s.id, name=s.name, state=states[s.id]) for s in servers], servers_reason=reason)


async def save_settings(session: AsyncSession, project: Project, data: BuildSettingsIn) -> None:
    names = list(dict.fromkeys(data.secrets))
    known = {s.name for s in await permissions.secrets(session, project)}
    stored = set(settings_of(project).secrets)  # one deleted since is dropped without a word, only new ones are refused
    if unknown := [n for n in names if n not in known and n not in stored]:
        raise ServiceError(f"This project has no secret named {unknown[0]}.")
    project.build_settings = data.model_copy(update={"secrets": [n for n in names if n in known]}).model_dump()
    await session.commit()


# --- servers --------------------------------------------------------------------------------


async def _all(session: AsyncSession) -> list[BuildServer]:
    return list(await session.scalars(select(BuildServer).order_by(BuildServer.name, BuildServer.id)))


async def get(session: AsyncSession, server_id: int) -> BuildServer:
    server = await session.get(BuildServer, server_id)
    if server is None:
        raise NotFound("Build server not found")
    return server


async def authenticate(session: AsyncSession, token: str) -> BuildServer | None:
    if not token.startswith(TOKEN_PREFIX):
        return None
    return await session.scalar(select(BuildServer).where(BuildServer.token_hash == runner_service._hash(token)))


def _new_token() -> str:
    return TOKEN_PREFIX + runner_service.new_token().removeprefix(runner_service.TOKEN_PREFIX)


async def _shared_with(session: AsyncSession, table: type, ids: list[int], stored: Iterable[int] = ()) -> list[int]:
    ids = list(dict.fromkeys(ids))
    known = set(await session.scalars(select(table.id).where(table.id.in_(ids)))) if ids else set()
    if unknown := [i for i in ids if i not in known and i not in stored]:
        raise NotFound(f"Not found: {unknown[0]}")
    return [i for i in ids if i in known]


async def create(session: AsyncSession, data: BuildServerIn) -> tuple[BuildServer, str]:
    token = _new_token()
    server = BuildServer(
        name=data.name.strip(), token_hash=runner_service._hash(token), share=data.share, limits=data.limits.model_dump(), machine={}, broken={}, forget=[],
        user_ids=await _shared_with(session, User, data.user_ids), project_ids=await _shared_with(session, Project, data.project_ids),
    )  # fmt: skip
    session.add(server)
    await session.commit()
    return server, token


async def change(session: AsyncSession, server: BuildServer, data: BuildServerUpdate) -> BuildServer:
    if data.name is not None:
        server.name = data.name.strip()
    if data.limits is not None:
        server.limits = data.limits.model_dump()
    if data.share is not None:
        server.share = data.share
    if data.user_ids is not None:
        server.user_ids = await _shared_with(session, User, data.user_ids, server.user_ids or [])
    if data.project_ids is not None:
        server.project_ids = await _shared_with(session, Project, data.project_ids, server.project_ids or [])
    if data.enabled is not None:
        server.enabled = data.enabled
        if data.enabled:
            server.paused_until, server.paused_reason, server.pauses = None, "", 0
    await session.commit()
    return server


async def new_secret(session: AsyncSession, server: BuildServer) -> str:
    token = _new_token()
    server.token_hash = runner_service._hash(token)
    await session.commit()
    return token


async def remove(session: AsyncSession, server: BuildServer) -> None:
    """What waits or runs there goes elsewhere: the queue finds its builds without a server."""
    await session.delete(server)
    await session.commit()


def compose(url: str, token: str) -> str:
    return (
        "services:\n"
        "  plainboard-builder:\n"
        f"    image: {runner_service.IMAGE}:${{RUNNER_TAG:-{runner_service.tag()}}}\n"
        "    container_name: plainboard-builder\n"
        "    user: root\n"
        "    restart: unless-stopped\n"
        "    command: python -I /usr/local/lib/plainboard/launcher.py uvicorn plainboard_runner.builder.main:app --host 127.0.0.1 --port 8090 --timeout-keep-alive 75\n"
        "    environment:\n"
        f"      PLAINBOARD_URL: {url}\n"
        f"      PLAINBOARD_BUILDER_TOKEN: {token}\n"
        "    volumes:\n"
        "      - /var/run/docker.sock:/var/run/docker.sock\n"
        "      - /var/lib/plainboard-builder:/var/lib/plainboard-builder\n"
    )


async def listing(session: AsyncSession, hub) -> list[BuildServerOut]:
    servers = await _all(session)
    if not servers:
        return []
    running = dict((await session.execute(select(Build.server_id, func.count(Build.id)).where(Build.server_id.is_not(None), Build.status.in_(ACTIVE_BUILDS)).group_by(Build.server_id))).all())
    queued = dict((await session.execute(select(Build.project_id, func.count(Build.id)).where(Build.status == BuildStatus.QUEUED).group_by(Build.project_id))).all())
    projects = list(await session.scalars(select(Project).where(Project.id.in_(queued)))) if queued else []
    return [
        _out(s, hub, running.get(s.id, 0), sum(queued[p.id] for p in projects if enabled(p) and may_use(s, p) and arch_ok(p, s)))
        for s in servers
    ]


def _out(server: BuildServer, hub, running: int, waiting: int) -> BuildServerOut:
    state, detail = hub.state(server)
    connected = hub.connected(server.id)
    machine = server.machine or {}
    return BuildServerOut(
        id=server.id, name=server.name, state=state, state_detail=detail, enabled=server.enabled, connected=connected,
        last_seen_at=utcnow() if connected else server.last_seen_at, version=runner_service.short(server.version), arch=machine.get("arch", ""),
        cpus=machine.get("cpus", 0), memory_mb=machine.get("memory_mb", 0), disk_total_gb=machine.get("disk_total_gb", 0),
        disk_used_gb=machine.get("disk_used_gb", 0), disk_free_gb=machine.get("disk_free_gb", 0), limits=BuilderLimits.model_validate(server.limits or {}),
        share=server.share, user_ids=server.user_ids or [], project_ids=server.project_ids or [], running=running, waiting=waiting,
    )  # fmt: skip


async def out(session: AsyncSession, hub, server_id: int) -> BuildServerOut:
    return next(s for s in await listing(session, hub) if s.id == server_id)


async def created(session: AsyncSession, hub, server: BuildServer, token: str, url: str) -> BuildServerCreated:
    return BuildServerCreated(server=await out(session, hub, server.id), token=token, compose=compose(url, token))


# --- what goes, goes everywhere ---------------------------------------------------------------


async def project_goes(session: AsyncSession, project_id: int) -> None:
    """A project is deleted: no server names it any longer, and each deletes its folders (when it is there again).
    Not committed."""
    for server in await _all(session):
        server.project_ids = [i for i in server.project_ids or [] if i != project_id]
        server.broken = {k: v for k, v in (server.broken or {}).items() if k != str(project_id)}
        server.forget = [*(i for i in server.forget or [] if i != project_id), project_id]


async def user_goes(session: AsyncSession, user_id: int) -> None:
    """A person is deleted: no server is shared with them any longer. Not committed."""
    for server in await _all(session):
        if user_id in (server.user_ids or []):
            server.user_ids = [i for i in server.user_ids if i != user_id]


# --- builds ---------------------------------------------------------------------------------


async def list_out(session: AsyncSession, project_id: int, offset: int = 0, limit: int = 50) -> list[BuildOut]:
    """What waits and runs first, then what ended last."""
    q = (
        select(Build, Repository.name, Agent.name, Task.number)
        .join(Repository, Repository.id == Build.repository_id).outerjoin(Agent, Agent.id == Build.agent_id).outerjoin(Task, Task.id == Build.task_id)
        .where(Build.project_id == project_id)
        .order_by(Build.status == BuildStatus.DONE, Build.finished_at.desc(), Build.id.desc()).offset(offset).limit(limit)
    )  # fmt: skip
    return [_build_out(b, repo, agent, number) for b, repo, agent, number in (await session.execute(q)).all()]


def _build_out(b: Build, repository: str, agent: str | None, ticket: int | None) -> BuildOut:
    return BuildOut(
        id=b.id, kind=b.kind, status=b.status, end=b.end, exit_code=b.exit_code, command=b.command, repository=repository, agent=agent, ticket_number=ticket,
        server=b.server_name or None, attempts=b.attempts, reason=b.reason, queued_at=b.created_at, started_at=b.started_at, finished_at=b.finished_at,
    )  # fmt: skip


async def one_out(session: AsyncSession, build: Build) -> BuildOut:
    repo = await session.scalar(select(Repository.name).where(Repository.id == build.repository_id))
    agent = await session.scalar(select(Agent.name).where(Agent.id == build.agent_id)) if build.agent_id else None
    ticket = await session.scalar(select(Task.number).where(Task.id == build.task_id)) if build.task_id else None
    return _build_out(build, repo or "", agent, ticket)


async def get_build(session: AsyncSession, project_id: int, build_id: int) -> Build:
    build = await session.get(Build, build_id)
    if build is None or build.project_id != project_id:
        raise NotFound("Build not found")
    return build


async def by_key(session: AsyncSession, key: str | None) -> Build | None:
    return await session.scalar(select(Build).where(Build.key == key)) if key else None


async def alive(session: AsyncSession, keys: Iterable[str]) -> set[str]:
    """Which of these jobs are builds that have no result yet."""
    keys = [k for k in keys if k]
    return set(await session.scalars(select(Build.key).where(Build.key.in_(keys), Build.status.in_(ACTIVE_BUILDS)))) if keys else set()


def no_result(build: Build | None) -> bool:
    """It is over and says nothing about the code: cancelled, over its time limit, or no machine could run it."""
    return build is not None and build.status == BuildStatus.DONE and build.end != "exited"


WORD = re.compile(r"[A-Za-z][\w:-]*")
STARTERS = ("env", "time", "nice", "exec", "command", "sudo", "npx", "bunx", "pnpx", "uvx", "corepack")


def family(command: str) -> str:
    """A command without what changes from call to call: program and subcommand (``cargo test``, ``npm run build``,
    ``python -m pytest``). Of a line with several, all of them."""
    found = []
    for part in re.split(r"&&|\|\||[;|\n]", command):
        try:
            words = shlex.split(part)
        except ValueError:
            words = part.split()
        while words and (re.match(r"\w+=", words[0]) or words[0] in STARTERS or words[0].startswith("-")):
            words = words[1:]
        if not words or words[0] in ("cd", "export", "set", "echo", "source", "."):
            continue
        name = words[0].rpartition("/")[2]
        rest = words[1:]
        if len(rest) > 1 and rest[0] == "-m":
            name = f"{name} -m {rest[1]}"
        elif plain := [w for w in rest if not w.startswith("-") and WORD.fullmatch(w)]:
            name += f" {' '.join(plain[: 2 if plain[0] in ('run', 'exec', 'x') else 1])}"
        if name not in found:
            found.append(name)
    return "; ".join(found)[:200]


async def needs(session: AsyncSession, repository_id: int, command: str) -> tuple[int, float, int]:
    """Memory (MB), CPUs and disk (MB) this command will need here: from its last runs, else from those of similar
    commands (``family``), else a default."""
    runs: list[Build] = []
    for same in (Build.command == command, Build.family == family(command)):
        q = select(Build).where(Build.repository_id == repository_id, same, Build.end == "exited", Build.on_runner.is_(False)).order_by(Build.id.desc()).limit(LAST_RUNS)
        if runs := list(await session.scalars(q)):
            break
    peak = max((b.peak_memory_mb for b in runs), default=0)
    memory = max(int(peak * MEMORY_MARGIN), MIN_MEMORY_MB) if peak else DEFAULT_MEMORY_MB
    used = [b.cpu_seconds / took for b in runs if b.cpu_seconds and (took := seconds(b))]
    return memory, max(round(max(used), 1), 0.5) if used else DEFAULT_CPUS, max((b.grew_mb for b in runs), default=0)


def seconds(build: Build) -> int:
    """How long the command ran."""
    return max(int((build.finished_at - build.started_at).total_seconds()), 0) if build.started_at and build.finished_at else 0


async def usage(session: AsyncSession, now: datetime) -> dict[int, float]:
    """Each project's build time lately, in seconds; an hour ago counts half."""
    q = select(Build.project_id, Build.started_at, Build.finished_at).where(Build.started_at.is_not(None), func.coalesce(Build.finished_at, now) >= now - USAGE_WINDOW)
    out: dict[int, float] = {}
    for project_id, started, finished in (await session.execute(q)).all():
        end = finished or now
        out[project_id] = out.get(project_id, 0.0) + max((end - started).total_seconds(), 0) * 0.5 ** (max((now - end).total_seconds(), 0) / HALF_LIFE)
    return out


# --- which build next, and where --------------------------------------------------------------


@dataclass(frozen=True)
class Waiting:
    id: int
    project: int
    kind: str
    waited: float  # seconds
    memory_mb: int
    cpus: float
    place: tuple[int, str]  # repository and slot: its folder on a server, one build at a time
    servers: frozenset[int]  # those it may run on that are ready now
    soon: bool = False  # a server it may use is about to be ready: no reason yet to fall back
    runner: str | None = None  # the project's runner, if it may run there as the last resort
    must: bool = False  # only the runner is left for it, whatever servers there are
    why: str = ""  # said when it waits for lack of a server


@dataclass(frozen=True)
class Running:
    project: int
    server: int
    memory_mb: int
    cpus: float
    place: tuple[int, str]


@dataclass(frozen=True)
class Server:
    id: int
    memory_mb: int
    cpus: float
    warm: dict[int, frozenset[str]] = field(default_factory=dict)  # project -> its slots with a kept folder


@dataclass(frozen=True)
class Choice:
    start: dict[int, int | None]  # build -> server, None: the project's runner
    reasons: dict[int, str]  # the others -> why they wait


NO_SERVER = "Waits for a build server: none that this project may use is ready."
SOON = "Waits for a build server that is just connecting."
FULL = "Waits for free memory on a build server."
BUSY = "Waits for free CPU on a build server: other builds of this project are running."
SAME_PLACE = "Waits for another build that uses the same folder."
RUNNER_TURN = "Waits for a free place on the project's runner."
RUNNER_FULL = "Waits for a free place on the project's runner, because no build server is ready."


def choose(waiting: list[Waiting], servers: list[Server], running: list[Running], usage: dict[int, float], runner_free: dict[str, int]) -> Choice:
    """Which builds start now, and where.

    - Next is the project with the least build time lately, so fifty builds of one project don't hold up another.
      Within a project the more urgent kind, and among these the one that waits longest (``RANK_STEP``).
    - The first build of a project on a server starts as soon as its memory is free; CPU is then shared. A further
      one only while CPU is free too: alone, a project may fill the whole server.
    - Of several servers the one with its warm folder, unless that one is much busier.
    - A build that waits long for more memory than is free (``HOLD_AFTER``) keeps others from taking it away.
    - The project's runner only when no server it may use is ready, and only its free places (``runner_free``)."""
    machines = {s.id: s for s in servers}
    memory = {s.id: s.memory_mb for s in servers}
    load = {s.id: 0.0 for s in servers}
    places: set[tuple[int, int, str]] = set()
    here: dict[tuple[int, int], int] = {}  # (server, project) -> builds
    for r in running:
        if r.server in machines:
            memory[r.server] -= r.memory_mb
            load[r.server] += r.cpus
            places.add((r.server, *r.place))
            here[r.server, r.project] = here.get((r.server, r.project), 0) + 1
    spent = dict(usage)
    free = dict(runner_free)
    held: set[int] = set()  # servers whose room a big build waits for
    start: dict[int, int | None] = {}
    reasons: dict[int, str] = {}
    left: dict[int, list[Waiting]] = {}
    for w in sorted(waiting, key=lambda w: (RANK.get(w.kind, 2) - w.waited / RANK_STEP, w.id)):
        left.setdefault(w.project, []).append(w)

    def need(w: Waiting, server: int) -> int:
        return min(w.memory_mb, machines[server].memory_mb)  # more than the machine has: all of it

    def slower(w: Waiting, server: int) -> float:
        slots = machines[server].warm.get(w.project)
        cold = 2.0 if slots is None else 1.0 if w.place[1] in slots else 1.4
        return cold * max(1.0, (load[server] + w.cpus) / max(machines[server].cpus, 0.1))

    while left:
        project = min(left, key=lambda p: (spent.get(p, 0.0), -max(w.waited for w in left[p]), p))
        w = left[project].pop(0)
        if not left[project]:
            del left[project]
        usable = [i for i in sorted(w.servers) if i in machines and not w.must]
        if not usable:
            if w.runner is None:
                reasons[w.id] = w.why or NO_SERVER
            elif w.soon and not w.must:
                reasons[w.id] = SOON
            elif free.get(w.runner, 0) > 0:
                free[w.runner] -= 1
                start[w.id] = None
                spent[project] = spent.get(project, 0.0) + PLACED
            else:
                reasons[w.id] = RUNNER_TURN if w.must else RUNNER_FULL
            continue
        open_places = [i for i in usable if (i, *w.place) not in places]
        fits = [i for i in open_places if i not in held and need(w, i) <= memory[i]]
        now = [i for i in fits if not here.get((i, project)) or load[i] + w.cpus <= machines[i].cpus]
        if now:
            server = min(now, key=lambda i: (slower(w, i), -memory[i], i))
            start[w.id] = server
            memory[server] -= need(w, server)
            load[server] += w.cpus
            places.add((server, *w.place))
            here[server, project] = here.get((server, project), 0) + 1
            spent[project] = spent.get(project, 0.0) + PLACED
            continue
        reasons[w.id] = SAME_PLACE if not open_places else BUSY if fits else FULL
        if open_places and not fits and w.waited >= HOLD_AFTER:
            held.add(max(open_places, key=lambda i: (memory[i], i)))
    return Choice(start, reasons)
