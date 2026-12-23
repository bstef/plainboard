"""Builds on build servers: what the app says to the project's runner (pack the code, mirror a job)
and to the builder on a build server, which connected out like an external runner (tunnel.py).

A build is one command on one exact code state. The code travels as git packs: the builder says which
commits it has, the runner packs the rest. ``BuildEnd`` keeps apart what the code did and what the
machine did: only ``exited`` says something about the code."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, Field

BUILD_ID = r"^[0-9a-f]{8,32}$"
SHA = r"^[0-9a-f]{40,64}$"
NAME = r"^[A-Za-z0-9_][A-Za-z0-9._-]{0,99}$"  # one folder name, never a path

MIRROR_FEATURE = "builds"  # in a runner's hello (FEATURES): it can pack code and mirror a build as a job
BUILDER_ROLE = "builder"  # in the hello of a build server ("role"); a runner says none

BuildEnd = Literal[
    "exited",  # the command ended by itself: exit_code counts
    "stopped",  # PlainBoard stopped it: cancelled, or the time limit
    "lost",  # the server went away, or no longer knows it
    "disk",  # stopped because the server's disk limit was reached
    "memory",  # killed for want of memory
    "environment",  # the image or the project's setup script failed on this server
]


class BuildSource(BaseModel):
    """The code state of one repository. ``folder`` is its name in the build's working folder."""

    repository: int
    folder: str = Field(pattern=NAME)
    commit: str = Field(pattern=SHA)


class BuildHeadsSpec(BaseModel):
    """To the builder: which of these commits does it have already?"""

    project: int
    repository: int
    commits: list[Annotated[str, Field(pattern=SHA)]] = Field(default_factory=list, max_length=500)


class BuildHeads(BaseModel):
    have: list[str] = Field(default_factory=list)  # the asked ones it has, and the newest it built


class BuildPackSpec(BaseModel):
    """To the project's runner: the commit as a git pack without what the builder has. Exactly one place:
    ``workspace`` with ``folder`` (an agent's clone) or ``train`` (the runner's own clone)."""

    commit: str = Field(pattern=SHA)
    have: list[Annotated[str, Field(pattern=SHA)]] = Field(default_factory=list, max_length=500)
    workspace: str | None = None
    folder: str | None = Field(default=None, pattern=NAME)
    train: str | None = Field(default=None, max_length=100)


class BuildEnvironment(BaseModel):
    """What a project's builds run in. The builder prepares it once and again when it changes."""

    image: str = Field(default="", max_length=300)  # empty: PlainBoard's own
    setup_script: str = ""


class BuildSpec(BaseModel):
    """To the builder: run it. Its sources were sent before."""

    id: str = Field(pattern=BUILD_ID)
    project: int
    slot: str = Field(pattern=NAME)  # whose folder: "checks", "agent-12"
    sources: list[BuildSource] = Field(min_length=1, max_length=20)
    cwd: str = Field(pattern=NAME)  # the folder of one of the sources
    command: str
    environment: BuildEnvironment = Field(default_factory=BuildEnvironment)
    env: dict[str, str] = Field(default_factory=dict)  # only secrets the project released for builds
    memory_mb: int = Field(ge=256)
    cpu_weight: int = Field(default=100, ge=1, le=10000)
    cpus: float | None = Field(default=None, gt=0)  # a hard limit; None: shared by weight
    disk_mb: int = Field(default=0, ge=0)  # expected growth; made free before it starts
    seconds: int | None = Field(default=None, gt=0)  # time limit from the command's start


class BuildState(BaseModel):
    phase: Literal["preparing", "running", "ended"]
    detail: str = ""  # e.g. what is being prepared, or why it ended
    end: BuildEnd | None = None
    exit_code: int | None = None
    output_bytes: int = 0  # length of the output so far
    started_at: float | None = None  # the command, not its preparation (unix time)
    finished_at: float | None = None
    peak_memory_mb: int = 0
    cpu_seconds: float = 0
    disk_mb: int = 0  # how much its folder grew


class BuildsKnown(BaseModel):
    """Every build the builder knows, running or ended and not yet forgotten."""

    builds: dict[str, BuildState] = Field(default_factory=dict)


class BuilderLimits(BaseModel):
    """What the build server may use. None: all of the machine (less a small reserve)."""

    cpus: float | None = Field(default=None, gt=0)
    memory_mb: int | None = Field(default=None, ge=512)
    disk_max_gb: float | None = Field(default=None, gt=0)
    disk_free_gb: float = Field(default=20, ge=0)


class BuilderStatus(BaseModel):
    ready: bool  # the self-test passed
    problem: str = ""  # why not
    arch: str = ""  # x86_64, aarch64
    cpus: int = 0
    memory_mb: int = 0
    disk_total_gb: float = 0
    disk_free_gb: float = 0
    disk_used_gb: float = 0  # everything the builder caused
    warm: dict[int, list[str]] = Field(default_factory=dict)  # project -> slots with a kept folder


class MirrorJobSpec(BaseModel):
    """To the project's runner: a job without a process, which shows a build that runs elsewhere."""

    id: str = Field(pattern=BUILD_ID)


class MirrorJobLength(BaseModel):
    length: int  # bytes of output it has now


class MirrorJobEnd(BaseModel):
    exit_code: int
    hide: list[str] = Field(default_factory=list)  # secret values that must not show in the preview
