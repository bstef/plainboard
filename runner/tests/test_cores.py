import os
import subprocess
import sys

# In a process of its own: the limit can't be raised again. Started as the runner is, without its background work.
RUNNER = """
import asyncio, sys
from plainboard_protocol import Credentials, JobSpec, WorkspaceSpec
from plainboard_runner import claude_cli, codex_cli, gemini_cli, jobs, main, usage
from plainboard_runner.workspace import prepare_workspace

async def nothing(*_args): ...
claude_cli.keep_current = codex_cli.keep_current = gemini_cli.keep_current = usage.keep_measured = usage.keep_sampling = nothing

async def run(folder, crash):
    async with main.lifespan(main.app):
        _, problems = await prepare_workspace(WorkspaceSpec(path=folder, setup_script=crash), Credentials())
        assert not problems, problems
        await jobs.start(JobSpec(id="a1", command=crash, workspace=folder, credentials=Credentials()))
        while (state := jobs.status(["a1"])["a1"]).running:
            await asyncio.sleep(0.05)
        print(state.tail)

asyncio.run(run(*sys.argv[1:]))
"""


def test_a_program_that_crashes_in_a_setup_script_or_job_leaves_no_core_dump(tmp_path):
    folder = tmp_path / "workspaces" / "p" / "a"
    folder.mkdir(parents=True)
    (tmp_path / "tmp").mkdir()
    crash = f"ulimit -c unlimited || true; {sys.executable} -c 'import ctypes; ctypes.string_at(0)' || echo \"ended $?, limit $(ulimit -Hc)\""
    env = {k: v for k, v in os.environ.items() if not k.startswith("PLAINBOARD_")}
    env |= {"HOME": str(tmp_path), "TMPDIR": str(tmp_path / "tmp"), "PLAINBOARD_WORKSPACES": str(tmp_path / "workspaces")}
    done = subprocess.run([sys.executable, "-c", RUNNER, str(folder), crash], env=env, capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    assert "ended 139, limit 0" in done.stdout
    assert [p.name for p in folder.rglob("*") if p.is_file() and p.read_bytes()[:4] == b"\x7fELF"] == []
