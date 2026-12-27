"""What each running turn does or waits for right now, and since when (#329): from the runner's ``PhaseEvent`` before the
model's first step and where only the runner knows, from the turn's other events after that (so a runner from before the
phases still shows its steps). In memory: a restart of the app ends the turns too. Only the tool's name goes out, never
its input."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from plainboard_protocol import RunEvent

from ..models import utcnow

# While a step runs, these are about its sub-agents, not about the turn.
_BELOW_A_STEP = ("retry", "helpers", "compact")


@dataclass
class _Now:
    name: str = ""  # "": nothing known
    detail: str = ""
    since: datetime = field(default_factory=utcnow)


@dataclass
class _Turn:
    now: _Now = field(default_factory=_Now)
    n: int = 0  # counts the changes: a client that hears of them in two ways keeps the later one
    steps: dict[str, _Now] = field(default_factory=dict)  # tool calls without a result yet
    model: str = ""  # who answers, where the runner is certain
    reads: str = ""
    before: _Now | None = None  # what went on when the line to the runner broke


_turns: dict[int, _Turn] = {}


def of(run_id: int) -> dict[str, Any] | None:
    turn = _turns.get(run_id)
    if turn is None:
        return None
    return {"name": turn.now.name, "detail": turn.now.detail, "since": turn.now.since.isoformat() + "Z", "n": turn.n, "reads": turn.reads}


def end(run_id: int) -> None:
    _turns.pop(run_id, None)


def _next(turn: _Turn, event: RunEvent) -> _Now | None:
    now = turn.now
    if event.type == "phase":
        turn.reads = event.reads or turn.reads
        if event.phase == "line_back":
            before, turn.before = turn.before, None
            return before
        if event.phase == "line_lost":
            turn.before = turn.before or now
            return _Now("runner")
        if event.phase == "model":
            turn.model = event.detail
            turn.steps.clear()
        elif turn.steps and event.phase in _BELOW_A_STEP:
            return None
        at = datetime.fromtimestamp(event.at, UTC).replace(tzinfo=None)  # an external runner's clock may be off
        return _Now(event.phase, event.detail, max(now.since, min(at, utcnow())) if now.name else min(at, utcnow()))
    if event.type == "tool_use":
        turn.steps[event.id] = _Now("step", event.name)
        return next(iter(turn.steps.values()))
    if event.type == "tool_result":
        if turn.steps.pop(event.tool_use_id, None) is None:
            return None
        return next(iter(turn.steps.values())) if turn.steps else _Now("model", turn.model)
    if event.type == "text_delta" and not turn.steps:
        return _Now("writing")
    if event.type == "assistant_text" and not turn.steps:
        return _Now("model", turn.model)
    if event.type == "result":
        return _Now("finish")
    if event.type == "session" and now.name in ("runner", "finish"):  # the turn runs again on a runner without phases
        return _Now()
    return None


def _set(turn: _Turn, new: _Now | None) -> bool:
    if new is None or new is turn.now or (new.name != "step" and (new.name, new.detail) == (turn.now.name, turn.now.detail)):
        return False
    turn.now = new
    turn.n += 1
    return True


def see(run_id: int, event: RunEvent) -> bool:
    """Whether the event changed what the turn shows."""
    turn = _turns.setdefault(run_id, _Turn())
    return _set(turn, _next(turn, event))


def waits_for_runner(run_id: int) -> bool:
    return _set(_turns.setdefault(run_id, _Turn()), _Now("runner"))
