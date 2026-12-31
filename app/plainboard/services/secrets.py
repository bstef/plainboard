"""Secrets for agents: environment variables in their runs, jobs and setup script (e.g. CLI tokens).

Global secrets apply to every project; a project secret with the same name replaces the global one.
Values are encrypted at rest and never leave the app except towards the runner.

Each goes to all agents or to those a person chose (``Secret.all_agents``/``agent_ids``, only in the UI and API): what
runs for an agent, or was written by one (an action, a dashboard's source), gets only what that agent gets
(``permissions.credentials(agent_id=...)``). A global secret goes to all: projects have different agents, so to limit
one in a project, a project secret of the same name replaces it, also for the agents that do not get that one.
"""

from __future__ import annotations

import re
from collections.abc import Callable

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..events import bus
from ..models import Action, Agent, Dashboard, Secret
from ..schemas import SecretCreate, SecretOut, SecretUpdate
from ..security import decrypt, encrypt
from .errors import NotFound, ServiceError

# Variables the platform sets itself: a secret must not replace them.
RESERVED = {"PATH", "HOME", "USER", "SHELL", "PWD", "LANG", "TERM", "GH_TOKEN", "GITHUB_TOKEN", "OPENAI_API_KEY"}
RESERVED_PREFIXES = ("ANTHROPIC_", "CLAUDE_", "GIT_", "PLAINBOARD_")
MIN_REDACT_LENGTH = 6  # shorter values would hide ordinary text


def _check_name(name: str) -> None:
    if name in RESERVED or name.startswith(RESERVED_PREFIXES):
        raise ServiceError(f"{name} is set by PlainBoard and can't be a secret")


async def list_secrets(session: AsyncSession, project_id: int | None) -> list[Secret]:
    """The secrets of exactly this scope (None = global)."""
    scope = Secret.project_id.is_(None) if project_id is None else Secret.project_id == project_id
    return list((await session.scalars(select(Secret).where(scope).order_by(Secret.name))).all())


async def get(session: AsyncSession, secret_id: int) -> Secret:
    secret = await session.get(Secret, secret_id)
    if secret is None:
        raise NotFound("Secret not found")
    return secret


async def _chosen(session: AsyncSession, project_id: int | None, ids: list[int]) -> list[int]:
    if project_id is None:
        raise ServiceError("A secret for all projects goes to all agents. To limit it in a project, add a secret with the same name there.")
    known = set(await session.scalars(select(Agent.id).where(Agent.project_id == project_id)))
    if unknown := [i for i in ids if i not in known]:
        raise NotFound(f"No agent {unknown[0]} in this project")
    return list(dict.fromkeys(ids))


async def forget_agent(session: AsyncSession, agent: Agent) -> None:
    """Before an agent is deleted (not committed): it leaves the selections, and what it wrote gets only what all agents
    get. Its id may be a new agent's one day (SQLite)."""
    for secret in await session.scalars(select(Secret).where(Secret.project_id == agent.project_id)):
        if agent.id in (secret.agent_ids or []):
            secret.agent_ids = [i for i in secret.agent_ids if i != agent.id]
    for action in await session.scalars(select(Action).where(Action.project_id == agent.project_id, Action.writer_id == agent.id)):
        action.writer_id = 0
    for dashboard in await session.scalars(select(Dashboard).where(Dashboard.project_id == agent.project_id)):
        if agent.id in (dashboard.source_writers or {}).values():
            dashboard.source_writers = {key: 0 if i == agent.id else i for key, i in dashboard.source_writers.items()}


async def create(session: AsyncSession, project_id: int | None, data: SecretCreate) -> Secret:
    _check_name(data.name)
    chosen = [] if data.all_agents else await _chosen(session, project_id, data.agent_ids)
    if any(s.name == data.name for s in await list_secrets(session, project_id)):
        raise ServiceError(f"Secret {data.name} exists already", 409)
    secret = Secret(project_id=project_id, name=data.name, value_enc=encrypt(data.value), description=data.description, all_agents=data.all_agents, agent_ids=chosen)
    session.add(secret)
    await session.commit()
    _publish(secret)
    return secret


async def update(session: AsyncSession, secret: Secret, data: SecretUpdate) -> Secret:
    if data.value:
        secret.value_enc = encrypt(data.value)
    if data.description is not None:
        secret.description = data.description
    if data.agent_ids is not None or data.all_agents is False:
        ids = await _chosen(session, secret.project_id, data.agent_ids if data.agent_ids is not None else secret.agent_ids or [])
        secret.agent_ids = ids
    if data.all_agents is not None:
        secret.all_agents = data.all_agents
    await session.commit()
    _publish(secret)
    return secret


async def delete(session: AsyncSession, secret: Secret) -> None:
    await session.delete(secret)
    await session.commit()
    _publish(secret)


def _publish(secret: Secret) -> None:
    if secret.project_id is not None:
        bus.publish(secret.project_id, "secret.changed", {"id": secret.id})


def to_out(secret: Secret) -> SecretOut:
    return SecretOut.model_validate(secret)


async def effective(session: AsyncSession, project_id: int, *, shared: bool) -> list[Secret]:
    """Global (``shared``: ``permissions.shared``) and project secrets for a project; the project wins on equal names.
    Use ``permissions.secrets``."""
    scope = or_(Secret.project_id.is_(None), Secret.project_id == project_id) if shared else Secret.project_id == project_id
    rows = (await session.scalars(select(Secret).where(scope))).all()
    by_name: dict[str, Secret] = {}
    for secret in sorted(rows, key=lambda s: s.project_id is not None):
        by_name[secret.name] = secret
    return sorted(by_name.values(), key=lambda s: s.name)


def goes_to(secret: Secret, agent_id: int | None) -> bool:
    """``agent_id`` None: work without an agent, which gets all; 0: of an agent that is gone."""
    return agent_id is None or secret.all_agents or agent_id in (secret.agent_ids or [])


def env(secrets: list[Secret]) -> dict[str, str]:
    return {s.name: value for s in secrets if (value := decrypt(s.value_enc))}


def redactor(values: dict[str, str]) -> Callable[[str], str]:
    """Replaces secret values in text (tool output, messages) with their name."""
    pairs = sorted(((v, k) for k, v in values.items() if len(v) >= MIN_REDACT_LENGTH), key=lambda p: -len(p[0]))
    if not pairs:
        return lambda text: text
    pattern = re.compile("|".join(re.escape(v) for v, _ in pairs))
    names = dict(pairs)
    return lambda text: pattern.sub(lambda m: f"[secret {names[m.group(0)]}]", text) if text else text
