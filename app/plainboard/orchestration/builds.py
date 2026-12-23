"""The builds of projects that use build servers (#299): the queue, and what became of each build."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from plainboard_protocol.builds import BuilderLimits
from sqlalchemy.ext.asyncio import AsyncSession

from ..events import INSTALLATION, bus
from ..models import Build, BuildServer, BuildStatus, utcnow
from ..services import builds as build_service
from .build_servers import BuildServers
from .runner_client import RunnerError
from .tunnel import Tunnel

if TYPE_CHECKING:
    from .run_manager import RunManager

log = logging.getLogger(__name__)


class Builds:
    def __init__(self, runs: RunManager) -> None:
        self._runs = runs
        self.servers = BuildServers(runs.runners)

    def changed(self) -> None:
        bus.publish(INSTALLATION, "build_servers.updated")

    async def send_limits(self, server: BuildServer) -> None:
        if self.servers.connected(server.id):
            try:
                await self.servers.client(server.id).set_limits(BuilderLimits.model_validate(server.limits or {}))
            except RunnerError as exc:
                log.info("Limits not sent to build server %s: %s", server.id, exc)

    async def connected(self, server_id: int, tunnel: Tunnel, hello: dict) -> None:
        self.servers.attach(server_id, tunnel, hello)
        async with self._runs._sm() as s:
            if (server := await s.get(BuildServer, server_id)) is not None:
                server.version, server.last_seen_at = str(hello.get("version") or "")[:64], utcnow()
                await s.commit()
        self.changed()

    async def gone(self, server_id: int, tunnel: Tunnel) -> None:
        if not self.servers.detach(server_id, tunnel):
            return
        async with self._runs._sm() as s:
            if (server := await s.get(BuildServer, server_id)) is not None:
                server.last_seen_at = utcnow()
                await s.commit()
        self.changed()

    async def server_goes(self, server_id: int) -> None:
        pass

    async def cancel(self, s: AsyncSession, build: Build, by: str = "") -> None:
        if build.status != BuildStatus.DONE:
            build.status, build.end, build.stop, build.finished_at = BuildStatus.DONE, "stopped", build_service.CANCELLED, utcnow()
            await s.commit()
            bus.publish(build.project_id, "build.updated", await build_service.one_out(s, build))
