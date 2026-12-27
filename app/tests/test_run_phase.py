"""What the chat shows a running turn to do or wait for (#329)."""

from plainboard_protocol import AssistantTextEvent, PhaseEvent, ResultEvent, SessionEvent, TextDeltaEvent, ToolResultEvent, ToolUseEvent

from plainboard.services import run_phase


def shown(run_id: int, *events) -> list[tuple[str, str]]:
    out = []
    for event in events:
        if run_phase.see(run_id, event):
            phase = run_phase.of(run_id)
            out.append((phase["name"], phase["detail"]))
    return out


def test_a_turn_from_its_setup_to_its_end():
    try:
        assert shown(-1, PhaseEvent(phase="prepare", reads="step"), PhaseEvent(phase="setup"), PhaseEvent(phase="start"), PhaseEvent(phase="model", detail="Anthropic")) == [
            ("prepare", ""), ("setup", ""), ("start", ""), ("model", "Anthropic"),
        ]  # fmt: skip
        secret = ToolUseEvent(id="1", name="Bash", input={"command": "curl -H 'Authorization: abc'"})
        # Two tools at once: the one that still runs stays; a retry below a step is not the turn's.
        assert shown(-1, secret, ToolUseEvent(id="2", name="Read"), PhaseEvent(phase="retry"), ToolResultEvent(tool_use_id="1"), ToolResultEvent(tool_use_id="2")) == [
            ("step", "Bash"), ("step", "Read"), ("model", "Anthropic"),
        ]  # fmt: skip
        since = run_phase.of(-1)["since"]
        assert shown(-1, PhaseEvent(phase="retry")) == [("retry", "")] and shown(-1, PhaseEvent(phase="retry")) == []
        assert run_phase.of(-1)["since"] >= since and run_phase.of(-1)["reads"] == "step"
        assert shown(-1, ToolUseEvent(id="3", name="Bash"), PhaseEvent(phase="line_lost"), PhaseEvent(phase="line_back")) == [("step", "Bash"), ("runner", ""), ("step", "Bash")]
        assert shown(-1, ToolResultEvent(tool_use_id="3"), TextDeltaEvent(text="a"), TextDeltaEvent(text="b"), ResultEvent()) == [("model", "Anthropic"), ("writing", ""), ("finish", "")]
    finally:
        run_phase.end(-1)
    assert run_phase.of(-1) is None


def test_a_runner_from_before_the_phases_shows_its_steps():
    try:
        assert shown(-2, SessionEvent(session_id="s"), ToolUseEvent(id="1", name="Bash"), ToolResultEvent(tool_use_id="1"), AssistantTextEvent(text="x")) == [("step", "Bash"), ("model", "")]
        assert run_phase.of(-2)["reads"] == ""
    finally:
        run_phase.end(-2)
