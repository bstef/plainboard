"""Decisions: the manager asks the user on a ticket; the user picks an option or answers freely.

The team waits for a normal decision, however long it takes. It doesn't wait for an optional one: if
the user doesn't choose, the manager decides, at the limit it set (``due``, looked at by
``orchestration/standstill.py``) or, without one, at the latest when the team rests
(``services/standstill.py``). PlainBoard itself never takes the recommended option: things may have
changed since it was asked.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from ..events import bus
from ..models import Agent, Attachment, Decision, DecisionStatus, Project, Task, utcnow
from ..schemas import DecisionOption, DecisionOut
from . import board as board_service
from . import mentions as mention_service
from .errors import NotFound, ServiceError
from .timing import duration


async def get(session: AsyncSession, decision_id: int) -> Decision:
    decision = await session.get(Decision, decision_id)
    if decision is None:
        raise NotFound("Decision not found")
    return decision


async def get_in_project(session: AsyncSession, project_id: int, decision_id: int) -> Decision:
    decision = await get(session, decision_id)
    if decision.project_id != project_id:
        raise NotFound("Decision not found")
    return decision


async def _publish(session: AsyncSession, decision: Decision, task: Task) -> None:
    bus.publish(decision.project_id, "decision.upserted", DecisionOut.model_validate(decision))
    await board_service.publish_task(session, task)


async def create(
    session: AsyncSession,
    task: Task,
    question: str,
    *,
    details: str = "",
    options: list[DecisionOption] | None = None,
    attachment_ids: list[int] | None = None,
    agent_id: int | None = None,
    optional: bool = False,
    recommended: int | None = None,
    decide_in_minutes: int | None = None,
) -> Decision:
    """``recommended``: index into options, what the manager would choose. ``decide_in_minutes``: then it decides."""
    options = options or []
    if not optional and (recommended is not None or decide_in_minutes is not None):
        raise ServiceError("Only an optional decision has a recommendation and a time limit: the team waits for a normal one")
    if optional and options and recommended is None:
        raise ServiceError("An optional decision with options needs the recommended one: what you would choose")
    if recommended is not None and not 0 <= recommended < len(options):
        raise ServiceError("The recommended option is not one of the options")
    attachment_ids = attachment_ids or []
    wanted = set(attachment_ids) | {i for option in options for i in option.attachment_ids}
    if wanted:
        known = set((await session.scalars(select(Attachment.id).where(Attachment.task_id == task.id, Attachment.id.in_(wanted)))).all())
        if missing := sorted(wanted - known):
            raise ServiceError(f"Attachments not on ticket #{task.number}: {', '.join(map(str, missing))}")
    decision = Decision(
        project_id=task.project_id,
        task_id=task.id,
        requested_by_agent_id=agent_id,
        question=question,
        details=details,
        options=[option.model_dump() for option in options],
        attachment_ids=attachment_ids,
        optional=optional,
        recommended_option=recommended,
        decide_by=utcnow() + timedelta(minutes=decide_in_minutes) if decide_in_minutes is not None else None,
    )
    session.add(decision)
    await session.commit()
    await _publish(session, decision, task)
    text = "\n\n".join([question, details, *(f"{o.label}: {o.description}" for o in options)])
    await mention_service.record(session, task.project_id, text, kind="decision", author=await mention_service.agent_name(session, agent_id), task_id=task.id)
    return decision


def answer_summary(decision: Decision) -> str:
    """The answer in words, for comments and agent updates."""
    parts = []
    if decision.answer_option is not None:
        parts.append(decision.options[decision.answer_option]["label"])
    if decision.answer_text:
        parts.append(decision.answer_text)
    return " — ".join(parts)


def line(decision: Decision, number: int | None = None) -> str:
    """An open decision as agents read it. They have no clock: a limit is said as the time that is left."""
    notes = [f"{i}. {o['label']}" for i, o in enumerate(decision.options, 1)]
    if decision.recommended_option is not None:
        notes.append(f"recommended: {decision.recommended_option + 1}")
    if decision.decide_by:
        left = (decision.decide_by - utcnow()).total_seconds()
        notes.append(f"limit in {duration(left)}" if left > 0 else "limit passed")
    return f"- Decision {decision.id}{f' on #{number}' if number else ''}: {decision.question}" + (f" ({'; '.join(notes)})" if notes else "")


async def open_optional(session: AsyncSession, project_id: int) -> list[tuple[Decision, int]]:
    """The project's open optional decisions with their ticket's number."""
    q = select(Decision, Task.number).join(Task, Task.id == Decision.task_id)
    q = q.where(Decision.project_id == project_id, Decision.status == DecisionStatus.OPEN, Decision.optional)
    return [(d, number) for d, number in (await session.execute(q.order_by(Decision.id))).all()]


def notes(optional: list[tuple[Decision, int]]) -> dict[int, str]:
    """For lists of tickets that could go on: ticket id -> which optional decisions are open on it."""
    out: dict[int, str] = {}
    for d, _ in optional:
        limit = f", limit in {duration((d.decide_by - utcnow()).total_seconds())}" if d.decide_by and d.decide_by > utcnow() else ""
        out[d.task_id] = out.get(d.task_id, "") + f" (optional decision {d.id} open{limit})"
    return out


async def due(session: AsyncSession, project: Project, now: datetime) -> tuple[Agent, list[tuple[Decision, int]]] | None:
    """Optional decisions whose limit has passed and that nobody has told the manager of yet, and that manager."""
    passed = [(d, number) for d, number in await open_optional(session, project.id) if d.decide_by and d.decide_by <= now and d.reminded_at is None]
    if not passed:
        return None
    manager = await session.scalar(select(Agent).where(Agent.project_id == project.id, Agent.is_manager, Agent.enabled))
    return (manager, passed) if manager else None


HOW_TO_DECIDE = "resolve_decision with decided_myself and the reason in note; withdraw what no longer matters. The recommendation is from when it was asked: check that it still fits."


def due_text(passed: list[tuple[Decision, int]]) -> str:
    return "PlainBoard: the user has not answered these optional decisions and their time limit has passed. Decide now and go on with the work: " + HOW_TO_DECIDE + "\n" + "\n".join(line(d, number) for d, number in passed)


async def _close(session: AsyncSession, decision: Decision, status: DecisionStatus, **values: object) -> None:
    """Whoever closes it first wins: the user and the manager may answer at the same moment."""
    closed = await session.execute(update(Decision).where(Decision.id == decision.id, Decision.status == DecisionStatus.OPEN).values(status=status, **values))
    if not closed.rowcount:
        await session.rollback()
        raise ServiceError("This decision is already closed", 409)
    await session.commit()
    await session.refresh(decision)


async def answer(
    session: AsyncSession, decision: Decision, *, option_index: int | None = None, text: str = "", by: str = "user", agent_id: int | None = None,
    author_name: str | None = None,
) -> Decision:  # fmt: skip
    """``author_name``: the person who answered, where several work in the project (``users.author``).
    ``by``: "user", "agent" (the manager records what the user said) or "manager" (it decided itself: optional ones only)."""
    text = text.strip()
    if decision.status != DecisionStatus.OPEN:
        raise ServiceError("This decision is already closed", 409)
    if option_index is None and not text:
        raise ServiceError("Pick an option or write an answer")
    if option_index is not None and option_index >= len(decision.options):
        raise ServiceError("Unknown option")
    if by == "manager" and not decision.optional:
        raise ServiceError("This is a normal decision: only the user decides it. Wait for their answer and go on with other work")
    if by == "manager" and not text:
        raise ServiceError("Say in note why you decided so")
    await _close(session, decision, DecisionStatus.ANSWERED, answer_option=option_index, answer_text=text, answered_by=by, answered_at=utcnow())
    task = await board_service.get_task(session, decision.task_id)
    # The comment keeps the outcome in the ticket history that agents read.
    said = answer_summary(decision)
    outcome = f"The manager decided for the user: {said}" if by == "manager" else said
    await board_service.add_comment(session, task, f"**Decision:** {decision.question}\n\n{outcome}", author_kind="user" if by == "user" else "agent", agent_id=agent_id, author_name=author_name, mention_text=said)
    await _publish(session, decision, task)
    return decision


async def withdraw(session: AsyncSession, decision: Decision) -> Decision:
    await _close(session, decision, DecisionStatus.WITHDRAWN)
    await _publish(session, decision, await board_service.get_task(session, decision.task_id))
    return decision
