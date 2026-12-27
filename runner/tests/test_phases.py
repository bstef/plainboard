"""What a turn waits for before the model's first step, and setup scripts that don't hold each other up (#329)."""

import asyncio
import os
import subprocess
import time

import pytest
from plainboard_protocol import Credentials, RunSpec, WorkspaceSpec, parse_event

from plainboard_runner import apt_queue, config, main, workspace
from plainboard_runner.workspace import prepare_workspace


@pytest.fixture(autouse=True)
def ws(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "WORKSPACES_ROOT", tmp_path)
    monkeypatch.setattr(workspace, "WORKSPACES_ROOT", tmp_path)
    monkeypatch.setattr(workspace, "_setup_done", set())
    monkeypatch.setattr(workspace, "_setup_killed", False)
    monkeypatch.setattr(workspace, "REPAIR_SECONDS", 0.01)
    return tmp_path


def spec(ws, script: str = "", agent: str = "a", **more) -> RunSpec:
    return RunSpec(
        run_id=f"r-{agent}", provider="mock", model="mock-large", system_prompt="", prompt="SAY hi", credentials=Credentials(),
        workspace=WorkspaceSpec(path=str(ws / "p" / agent), setup_script=script), bridge={"base_url": "http://app", "run_id": "r", "run_token": "t"}, **more,
    )  # fmt: skip


async def lines(run: RunSpec) -> list:
    queue: asyncio.Queue = asyncio.Queue()
    await main._execute(run, queue)
    return [parse_event(queue.get_nowait()) for _ in range(queue.qsize() - 1)]


def source(ws):
    path = ws / "src"
    path.mkdir()
    for args in (["init", "-q", "-b", "main"], ["-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", "x"]):
        subprocess.run(["git", *args], cwd=path, check=True)
    return {"name": "shop", "url": f"file://{path}"}


async def until(check, seconds: float = 10) -> None:
    deadline = time.monotonic() + seconds
    while not check():
        assert time.monotonic() < deadline
        await asyncio.sleep(0.02)


async def test_a_turn_says_what_it_waits_for_in_order(ws):
    run = spec(ws, "sleep 0.3", phases=True)
    run.workspace.repos = [workspace.RepoSpec(**source(ws))]
    events = await lines(run)
    phases = [e for e in events if e.type == "phase"]
    assert [(p.phase, p.detail) for p in phases] == [("prepare", ""), ("clone", "shop"), ("setup", ""), ("prepare", ""), ("start", "")]
    assert phases[0].reads == "step" and phases[3].at - phases[2].at >= 0.3
    assert [p.phase for p in await lines(run) if p.type == "phase"] == ["prepare", "fetch", "prepare", "start"]
    # An app from before the phases asks for none: it could not read them.
    assert not [e for e in await lines(run.model_copy(update={"phases": False})) if e.type == "phase"]


async def test_setup_scripts_wait_only_for_the_same_script(ws):
    log, go = ws / "log", ws / "go"
    slow = f"echo slow >> {log}; until test -e {go}; do sleep 0.05; done"
    said: dict[str, list[str]] = {"b": [], "c": []}

    def say(who):
        async def note(phase, _detail):
            said[who].append(phase)

        return note

    done = spec(ws, f"echo done >> {log}", "d").workspace
    await prepare_workspace(done, Credentials())
    first = asyncio.create_task(prepare_workspace(spec(ws, slow, "a").workspace, Credentials()))
    await until(lambda: "slow" in log.read_text())
    second = asyncio.create_task(prepare_workspace(spec(ws, slow, "b").workspace, Credentials(), say("b")))
    assert (await asyncio.wait_for(prepare_workspace(done, Credentials()), 5))[1] == []  # done: no wait
    assert (await asyncio.wait_for(prepare_workspace(spec(ws, f"echo other >> {log}", "c").workspace, Credentials(), say("c")), 5))[1] == []
    assert not first.done() and not second.done() and said == {"b": ["setup_wait"], "c": ["setup"]}
    go.touch()
    assert (await first)[1] == (await second)[1] == []
    assert log.read_text().split() == ["done", "slow", "other"]


async def test_a_script_that_failed_beside_another_runs_once_more(ws):
    started, go = ws / "started", ws / "go"
    other = asyncio.create_task(prepare_workspace(spec(ws, f"touch {started}; until test -e {go}; do sleep 0.05; done", "a").workspace, Credentials()))
    await until(started.exists)
    log = ws / "log"
    assert (await prepare_workspace(spec(ws, f"echo x >> {log}; test $(wc -l < {log}) = 2", "b").workspace, Credentials()))[1] == []
    go.touch()
    await other


async def test_what_a_script_leaves_in_the_background_does_not_hold_the_turn(ws):
    pid = ws / "pid"
    await asyncio.wait_for(prepare_workspace(spec(ws, f"sleep 60 & echo $! > {pid}").workspace, Credentials()), 10)
    os.kill(int(pid.read_text()), 9)  # it still ran


async def test_stop_during_the_setup_ends_every_process_of_it(ws):
    pids = ws / "pids"
    script = f"echo $$ >> {pids}; setsid sleep 61 & echo $! >> {pids}; (trap '' TERM; echo $BASHPID >> {pids}; while :; do sleep 0.1; done) & echo ready >> {pids}; wait"
    queue: asyncio.Queue = asyncio.Queue()
    task = asyncio.create_task(main._execute(spec(ws, script), queue))
    await until(lambda: pids.exists() and len(pids.read_text().split()) == 4)
    began = time.monotonic()
    task.cancel()
    await asyncio.sleep(0.05)
    task.cancel()  # its stream ended too
    with pytest.raises(asyncio.CancelledError):
        await task
    assert time.monotonic() - began < 5
    assert parse_event(queue.get_nowait()).cancelled
    for pid in (p for p in pids.read_text().split() if p != "ready"):
        with open(f"/proc/{pid}/stat") if os.path.exists(f"/proc/{pid}/stat") else open(os.devnull) as fh:
            assert fh.read().rpartition(")")[2].split()[:1] in ([], ["Z"])


def test_one_apt_after_the_other(tmp_path):
    """The wrapper with a stand-in for apt that fails when another one runs, as the real one does on its lock."""
    real, busy, script = tmp_path / "real", tmp_path / "busy", tmp_path / "apt-get"
    real.write_text(f"#!/bin/sh\nmkdir {busy} || exit 100\nsleep 0.3\nrmdir {busy}\nexit $1\n")
    real.chmod(0o755)
    script.write_text(apt_queue.wrapper("apt-get", script).replace("/usr/bin/apt-get", str(real)).replace('"$(id -u)" = 0', "1 = 1"))
    script.chmod(0o755)
    calls = [subprocess.Popen([script, code]) for code in ("0", "0", "7")]
    assert [c.wait(20) for c in calls] == [0, 0, 7]


def test_what_only_the_provider_knows_and_who_answers(ws):
    from claude_agent_sdk import StreamEvent, SystemMessage

    from plainboard_runner.providers import claude_code, codex, get_provider

    start = StreamEvent(uuid="u", session_id="s", event={"type": "message_start"})
    claude = claude_code.EventMapper()
    # As Claude Code 2.1 sends it when the API answers 529.
    retry = SystemMessage(subtype="api_retry", data={"attempt": 1, "max_retries": 10, "error_status": 529, "error": "overloaded"})
    said = [[e.phase for e in claude.map(m)] for m in (start, retry, retry, start, start, SystemMessage(subtype="status", data={"status": "compacting"}), start)]
    assert said == [[], ["retry"], ["retry"], ["model"], [], ["compact"], ["model"]]

    mapper = codex.EventMapper("t")
    assert [e.phase for e in mapper.map("error", {"threadId": "t", "willRetry": True, "error": {"message": "x"}})] == ["retry"] and mapper.error is None
    assert [e.phase for e in mapper.map("item/started", {"threadId": "t", "item": {"type": "reasoning", "id": "1"}})] == ["model"]

    run = spec(ws)
    assert [get_provider(n).answers_from(run) for n in ("claude_code", "codex", "gemini_cli", "deepseek", "ollama", "mock")] == ["Anthropic", "OpenAI", "Google", "DeepSeek", "", ""]
    run.credentials.secrets = {"ANTHROPIC_BASE_URL": "http://gateway"}
    assert get_provider("claude_code").answers_from(run) == ""
