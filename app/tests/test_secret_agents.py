"""Which agents get a secret (#332): turns, jobs, setup, builds, actions and dashboards; and what stands in for it when it is found in commits."""

import json

from conftest import agents_by_slug, idle, wait_for
from plainboard_protocol import JobState, SecretFinding
from sqlalchemy import select
from test_agent_builds import desk  # noqa: F401 - the fixture
from test_build_servers import farm  # noqa: F401 - the fixture

from plainboard.db import sessionmaker
from plainboard.models import Dashboard


def tool(client, pid: int, agent_id: int, name: str, args: dict) -> str:
    assert client.post(f"/api/agents/{agent_id}/messages", json={"text": f"TOOL {name} {json.dumps(args)}"}).status_code == 202
    wait_for(lambda: idle(client, pid))
    messages = client.get(f"/api/agents/{agent_id}/conversation").json()["messages"]
    return [m["meta"]["result"] for m in messages if m["kind"] == "tool" and "result" in m["meta"]][-1]


def turn(client, pid: int, agent_id: int, text: str = "SAY hi"):
    assert client.post(f"/api/agents/{agent_id}/messages", json={"text": text}).status_code == 202
    wait_for(lambda: idle(client, pid))
    return client.app_ref.state.runner.specs[-1]


def secret(client, pid: int, name: str, value: str, **more) -> dict:
    resp = client.post(f"/api/projects/{pid}/secrets", json={"name": name, "value": value, **more})
    assert resp.status_code == 201, resp.text
    return resp.json()


def test_only_the_chosen_agents_get_a_secret_in_turns_setup_jobs_and_prompt(client, project):
    pid, runner = project["id"], client.app_ref.state.runner
    manager = agents_by_slug(client, pid)["manager"]["id"]
    dev, other = (client.post(f"/api/projects/{pid}/agents", json={"name": n, "role": "Developer"}).json()["id"] for n in ("Dev", "Other"))
    client.post("/api/secrets", json={"name": "DEPLOY", "value": "global-deploy-value"})
    secret(client, pid, "OPEN", "open-value")
    assert secret(client, pid, "PLAIN", "plain-value")["all_agents"] is True
    row = secret(client, pid, "DEPLOY", "project-deploy-value", all_agents=False, agent_ids=[dev])
    assert (row["all_agents"], row["agent_ids"]) == (False, [dev])

    spec = turn(client, pid, dev)
    assert spec.credentials.secrets["DEPLOY"] == "project-deploy-value" and spec.workspace.setup_lacks == [] and "- DEPLOY" in spec.system_prompt
    spec = turn(client, pid, other, "SAY it is project-deploy-value")
    assert set(spec.credentials.secrets) == {"OPEN", "PLAIN"}  # not the global one of that name either
    assert spec.credentials.guarded["DEPLOY"] == "project-deploy-value" and spec.workspace.setup_lacks == ["DEPLOY"] and "- DEPLOY" not in spec.system_prompt
    assert "[secret DEPLOY]" in client.get(f"/api/agents/{other}/conversation").text  # still taken out of what it says
    for agent, has in ((dev, True), (other, False)):
        tool(client, pid, agent, "start_job", {"command": "make"})
        assert ("DEPLOY" in runner.job_specs[-1].credentials.secrets) is has

    # Global ones go to all; only agents of the project; an agent that is gone leaves nobody, not everybody.
    glob = client.get("/api/secrets").json()[0]
    assert client.patch(f"/api/secrets/{glob['id']}", json={"all_agents": False}).status_code == 400
    assert client.patch(f"/api/secrets/{row['id']}", json={"agent_ids": [99999]}).status_code == 404
    assert client.delete(f"/api/agents/{dev}").status_code == 204
    row = next(s for s in client.get(f"/api/projects/{pid}/secrets").json() if s["id"] == row["id"])
    assert (row["all_agents"], row["agent_ids"]) == (False, [])
    new = client.post(f"/api/projects/{pid}/agents", json={"name": "New", "role": "Developer"}).json()["id"]
    assert "DEPLOY" not in turn(client, pid, new).credentials.secrets and "DEPLOY" not in turn(client, pid, manager).credentials.secrets


def test_an_action_or_dashboard_gets_what_the_agent_that_wrote_it_gets(client, project):
    pid, runner = project["id"], client.app_ref.state.runner
    manager = agents_by_slug(client, pid)["manager"]["id"]
    dev = client.post(f"/api/projects/{pid}/agents", json={"name": "Dev", "role": "Developer"}).json()["id"]
    row = secret(client, pid, "DEPLOY", "project-deploy-value", all_agents=False, agent_ids=[dev])

    def ran(action: int) -> bool:
        assert client.post(f"/api/projects/{pid}/actions/{action}/run", json={"values": {}}).status_code == 201
        spec = runner.job_specs[-1]
        runner.jobs[spec.id] = JobState(running=False, exit_code=0, tail="")
        return "DEPLOY" in spec.credentials.secrets

    async def write(command: str) -> int:
        from plainboard.services import actions

        async with sessionmaker()() as s:
            return (await actions.create(s, pid, name="Deploy", command=command, agent_id=dev)).id

    action = client.portal.call(write, "./deploy.sh")
    assert ran(action)
    tool(client, pid, manager, "save_action", {"id": action, "description": "only the text"})
    assert ran(action)
    tool(client, pid, manager, "save_action", {"id": action, "command": "env"})  # in the workspace of Dev, but the manager's words
    assert not ran(action)

    source = {"kind": "script", "command": "env"}
    http = {"kind": "http", "url": "http://127.0.0.1/", "headers": {"X": "secret:DEPLOY"}}
    runner.scripts["env"] = (0, "{}")
    tool(client, pid, manager, "test_source", {"source": source})
    assert "DEPLOY" not in runner.job_specs[-1].credentials.secrets
    client.put("/api/settings", json={"values": {"dashboards_private_http": True}})
    assert "for the agent that wrote this source" in tool(client, pid, manager, "test_source", {"source": http})
    tool(client, pid, manager, "save_dashboard", {"name": "D", "spec": {"sources": {"a": source}}})
    board = client.get(f"/api/projects/{pid}/dashboards").json()[0]["id"]
    assert client.post(f"/api/projects/{pid}/dashboards/{board}/draft/apply").status_code == 200  # applied by a person: still the manager's

    async def writers() -> tuple:
        from plainboard.services import dashboards

        async with sessionmaker()() as s:
            d = await s.scalar(select(Dashboard).where(Dashboard.id == board))
            return dashboards.writer_of(d, d.spec["sources"]["a"]), dashboards.writer_of(d, {"kind": "static"})

    assert client.portal.call(writers) == (manager, None)
    assert client.patch(f"/api/secrets/{row['id']}", json={"all_agents": True}).json()["all_agents"] is True
    assert ran(action)


def test_a_build_gets_only_released_secrets_of_its_agent(client, desk):  # noqa: F811
    _, box = desk.farm.add()
    row = secret(client, desk.pid, "NPM_KEY", "released-value", all_agents=False, agent_ids=[desk.agent_id])
    desk.farm.switch(desk.pid, secrets=["NPM_KEY"], fallback="wait")
    for has in (True, False):
        build = desk.command()
        build.start()
        desk.farm.look()
        assert box.specs[-1].id == build.id and ("NPM_KEY" in box.specs[-1].env) is has
        box.ends(build.id)
        desk.farm.look()
        client.patch(f"/api/secrets/{row['id']}", json={"agent_ids": []})
    assert len(box.specs) == 2


def test_a_branch_with_the_value_of_a_secret_is_not_handed_over(client, project):
    pid, runner = project["id"], client.app_ref.state.runner
    client.post(f"/api/projects/{pid}/repositories", json={"name": "api", "url": "https://github.com/acme/api.git", "check_command": "make test"})
    dev = client.post(f"/api/projects/{pid}/agents", json={"name": "Dev", "role": "Developer"}).json()["id"]
    secret(client, pid, "DEPLOY", "project-deploy-value", all_agents=False, agent_ids=[])
    runner.branches = {"main": "m0", "feat": "f1"}
    runner.leaks = {"feat": [SecretFinding(name="DEPLOY", commit="abcdef1234567890", path="file core.12")]}
    said = tool(client, pid, dev, "merge_when_green", {"repository": "api", "branch": "feat"})
    assert "Not handed over" in said and "DEPLOY in commit abcdef123456, file core.12" in said and "replace DEPLOY" in said
    assert runner.secret_scans[-1].credentials.guarded == {"DEPLOY": "project-deploy-value"}
    runner.leaks = {}
    assert "with PlainBoard now" in tool(client, pid, dev, "merge_when_green", {"repository": "api", "branch": "feat"})
