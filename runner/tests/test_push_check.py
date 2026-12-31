"""An agent's push with the value of a secret is refused before it leaves the machine; with real git, wrapper and hooks."""

import os
import subprocess
from pathlib import Path

import pytest
from plainboard_protocol import Credentials, JobSpec, PromotePushSpec, RepoSpec, SecretScanSpec, TrainLandSpec, TrainSpec

from plainboard_runner import jobs, main, promote, push_check, trains, workspace

SECRET, OTHER = "s3cr3t-value-of-npm", "another-hidden-one"
GIT = ["git", "-c", "user.name=Test", "-c", "user.email=test@example.com"]


def git(cwd: Path, *args: str) -> str:
    return subprocess.run([*GIT, *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


def commit(work: Path, files: dict[str, bytes], message: str = "change") -> str:
    for name, content in files.items():
        (work / name).parent.mkdir(parents=True, exist_ok=True)
        (work / name).write_bytes(content)
    git(work, "add", "-A")
    git(work, "commit", "-q", "-m", message)
    return git(work, "rev-parse", "HEAD")


@pytest.fixture
async def place(tmp_path, monkeypatch):
    """A remote, an agent's clone of it, and ``shell``: a command as the agent's shell runs it."""
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("PLAINBOARD_COMMANDS", str(tmp_path / "bin"))
    monkeypatch.setattr(trains, "trains_root", lambda: tmp_path / "trains")
    monkeypatch.setattr(jobs, "JOBS_ROOT", tmp_path / "jobs")
    monkeypatch.setattr(workspace, "WORKSPACES_ROOT", tmp_path)
    (tmp_path / "home").mkdir()
    bare, work = tmp_path / "remote.git", tmp_path / "work"
    git(tmp_path, "init", "-q", "--bare", "-b", "main", str(bare))
    git(tmp_path, "init", "-q", "-b", "main", str(work))
    git(work, "remote", "add", "origin", str(bare))
    commit(work, {"a.txt": b"one\n"}, "start")
    git(work, "push", "-q", "-u", "origin", "main")
    git(work, "checkout", "-q", "-b", "feature")
    push_check.install()
    await push_check.start()
    creds = Credentials(guarded={"NPM_TOKEN": SECRET, "OTHER": OTHER, "SHORT": "one"})

    async def shell(command: str, creds: Credentials = creds) -> tuple[int, str]:
        import asyncio

        env = {**os.environ, "PATH": f"{tmp_path / 'bin'}:{os.environ['PATH']}", **workspace.tool_env(creds)}
        assert not any(SECRET in v or OTHER in v for v in env.values())  # all it gets is a token
        proc = await asyncio.create_subprocess_exec("bash", "-c", command, cwd=work, env=env, stdout=-1, stderr=asyncio.subprocess.STDOUT)
        out = (await proc.communicate())[0].decode()
        assert SECRET not in out and OTHER not in out
        return proc.returncode, out

    yield bare, work, shell, creds
    await push_check.stop()


def pushed(bare: Path) -> list[str]:
    return git(bare, "for-each-ref", "--format=%(refname:short)", "refs/heads").splitlines()


async def test_a_value_in_text_in_a_binary_or_in_an_earlier_commit_stays_on_the_machine(place):
    bare, work, shell, _ = place
    start = git(work, "rev-parse", "HEAD")
    for files, name, where in (
        ({"conf/app.env": f"TOKEN={SECRET}\n".encode()}, "NPM_TOKEN", "file conf/app.env"),
        ({"core.12": b"\x7fELF\0\0" + b"\0\xff" * 3_000_000 + OTHER.encode() + b"\0\0"}, "OTHER", "file core.12"),
        ({f"x-{SECRET}.txt": b"x"}, "NPM_TOKEN", "a file name in the top folder"),
    ):
        bad = commit(work, files)
        for path in files:
            (work / path).unlink()
        commit(work, {"b.txt": b"fine\n"}, "take it out again")
        code, out = await shell("git push -u origin feature")
        assert code and "nothing was uploaded" in out and f"{name} in commit {bad[:12]}, {where}" in out
        assert pushed(bare) == ["main"]
        git(work, "reset", "-q", "--hard", start)
    commit(work, {"c.txt": b"x"}, f"use {SECRET}")
    git(work, "config", "alias.p", "push origin HEAD")
    code, out = await shell("git p")
    assert code and "in its message" in out and pushed(bare) == ["main"]


async def test_a_normal_push_works_and_a_value_the_base_branch_has_blocks_nobody(place):
    bare, work, shell, _ = place
    commit(work, {"b.txt": b"one more\n"})
    assert (await shell("git push -q -u origin feature"))[0] == 0 and "feature" in pushed(bare)
    git(work, "checkout", "-q", "main")
    commit(work, {"b.txt": SECRET.encode()})
    git(work, "push", "-q", "--no-verify", "origin", "main")
    git(work, "checkout", "-q", "-b", "next")
    commit(work, {"b.txt": SECRET.encode() + b"\nand more"})
    assert (await shell("git push -q origin next"))[0] == 0
    commit(work, {"b.txt": OTHER.encode()})
    assert (await shell("git push -q origin next"))[0] != 0  # the other one is not there


async def test_the_repositorys_own_hooks_run_and_nothing_is_written_into_it(place):
    bare, work, shell, _ = place
    before = (work / ".git/config").read_text()
    for folder, setting in ((work / ".git/hooks", None), (work / ".husky", ".husky")):
        if setting:
            git(work, "config", "core.hooksPath", setting)
        folder.mkdir(exist_ok=True)
        hook = folder / "pre-push"
        hook.write_text(f'#!/bin/sh\ncat > "$PWD/../{folder.name}.said"; echo "$1 $(git config core.hooksPath)" >> "$PWD/../{folder.name}.said"\n[ ! -e stop ]\n')
        hook.chmod(0o755)
        commit(work, {f"{folder.name}.txt": b"x"})
        assert (await shell("git push -q origin feature"))[0] == 0
        said = (work.parent / f"{folder.name}.said").read_text()
        assert "refs/heads/feature" in said and said.endswith(f"origin {setting or ''}\n")
        assert (await shell("git rev-parse --git-path hooks"))[1].strip() == (setting or ".git/hooks")
    commit(work, {"d.txt": b"x"})
    (work / "stop").touch()
    assert (await shell("git push -q origin feature"))[0] != 0  # its no counts too
    git(work, "config", "--unset", "core.hooksPath")
    after = (work / ".git/config").read_text()
    assert after.replace("[core]\n", "", 1).count("hooksPath") == 0 and before.splitlines()[1] in after


async def test_what_is_on_the_remote_already_is_found_before_it_lands(place):
    bare, work, shell, creds = place
    commit(work, {"b.txt": SECRET.encode()})
    (work / "b.txt").unlink()
    commit(work, {"c.txt": b"x"})
    assert (await shell("git push -q --no-verify origin feature"))[0] == 0
    git(work, "checkout", "-q", "-b", "clean", "main")
    commit(work, {"d.txt": b"x"})
    git(work, "push", "-q", "origin", "clean")
    remote = RepoSpec(name="api", url=str(bare))
    found = (await main.git_secrets(SecretScanSpec(credentials=creds, key="p1-r1", remote=remote, branch="feature"))).found
    assert [(f.name, f.path) for f in found] == [("NPM_TOKEN", "file b.txt")]
    train = TrainSpec(credentials=creds, key="p1-r1", remote=remote, branch="t", members=["feature", "clean"])
    result = await trains.assemble(train)
    assert list(result.leaks) == ["feature"] and list(result.merged) == ["clean"]
    head = git(work, "rev-parse", "feature")
    landed = await trains.land(TrainLandSpec(credentials=creds, key="p1-r1", remote=remote, base="main", head_sha=head))
    assert not landed.ok and "replace NPM_TOKEN" in landed.detail and SECRET not in landed.detail
    git(work, "push", "-q", "origin", "main:release")
    promoted = await promote.push(PromotePushSpec(credentials=creds, key="p1-r2", remote=remote, base="main", release="release", sha=head))
    assert not promoted.ok and "replace NPM_TOKEN" in promoted.detail
    # An app from before this does not know the answer: nothing changes for it.
    old = train.model_copy(update={"credentials": Credentials(secrets={"NPM_TOKEN": SECRET})})
    assert set((await trains.assemble(old)).merged) == {"feature", "clean"}


async def test_a_job_gets_only_the_agents_secrets_and_a_setup_script_without_one_is_not_repeated_for_ever(place, monkeypatch):
    _, work, _, _ = place
    monkeypatch.setattr(workspace, "_setup_done", set())
    monkeypatch.setattr(workspace, "_setup_failed", workspace.Counter())
    creds = Credentials(secrets={"MINE": "my-own-value"}, guarded={"MINE": "my-own-value", "OTHER": OTHER})
    state = await jobs.start(JobSpec(id="ab12", command="env", workspace=str(work), credentials=creds))
    await jobs._jobs["ab12"].proc.wait()
    log = Path(state.log_path).read_text()
    assert "MINE=my-own-value" in log and "OTHER" not in log

    script, count = 'echo x >> runs; [ -n "$OTHER" ]', lambda: (work / "runs").read_text().count("x")
    lacks = frozenset({"OTHER"})
    for _ in range(5):
        problem = await workspace._run_setup(script, work, {}, lacks=lacks)
        assert "OTHER" in problem
    assert count() == workspace.SETUP_TRIES
    assert await workspace._run_setup(script, work, {"OTHER": "x"}) is None  # an agent that gets it
    assert await workspace._run_setup(script, work, {}, lacks=lacks) is None and count() == workspace.SETUP_TRIES + 1
    # What succeeded without a secret runs once more for who gets it.
    script = "echo x >> runs"
    for without in (lacks, lacks, frozenset(), frozenset(), lacks):
        assert await workspace._run_setup(script, work, {}, lacks=without) is None
    assert count() == workspace.SETUP_TRIES + 3
