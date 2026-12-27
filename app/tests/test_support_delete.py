"""Deleting support conversations, messages and questions for good (#325)."""

from urllib.parse import quote

import pytest
from conftest import wait_for
from sqlalchemy import select
from test_support import ASK, ask, db, make, manager_tool, post
from test_support_files import TAKES, auth, on_disk, send

API = "/api/v1/support"


def everything(client) -> str:
    """All texts the database holds about support questions, and the manager's chat."""
    from plainboard.models import InboxItem, Message, Run, SupportFile, SupportMessage, SupportRequest

    async def read(s):
        out = []
        for table in (SupportMessage, SupportRequest, SupportFile, Message, Run, InboxItem):
            for row in (await s.scalars(select(table))).all():
                out.append(repr({c.key: getattr(row, c.key) for c in table.__table__.columns}))
        return "\n".join(out)

    return db(client, read)


def erased(client) -> bool:
    from plainboard.models import SupportErasure

    async def none(s):
        return (await s.scalar(select(SupportErasure.id).limit(1))) is None

    return db(client, none)


def delete(client, agent: dict, path: str, **params) -> int:
    return client.delete(f"{API}/{path}", params=params, headers=auth(agent)).status_code


@pytest.mark.parametrize("conversation", ["guild/12/a b?#%", "two\nlines"])
def test_a_conversation_goes_with_its_files_and_sessions_only_for_its_own_key(client, project, conversation):
    pid, runner = project["id"], client.app_ref.state.runner
    agent, other = make(client, pid, **TAKES), make(client, pid, name="Other")
    body = send(client, agent, [("secret-name.log", b"secret line")], question="secret\nSAY secret answer", conversation=conversation).json()
    assert body["status"] == "answered" and len(on_disk(client)) == 1
    ask(client, agent["key"], "SAY kept", "other")
    path = "conversations/" + quote(conversation, safe="")
    assert delete(client, other, path) == 204 and delete(client, {"key": "pbsa_wrong"}, path) == 401
    assert "secret" in everything(client)

    assert delete(client, agent, path) == 204 and delete(client, agent, path) == 204
    assert "secret" not in everything(client) and "kept" in everything(client) and on_disk(client) == []
    wait_for(lambda: erased(client))
    assert runner.deleted_sessions == [f"session-{runner.specs[0].run_id}"]
    assert client.get(f"{ASK}/{body['id']}", headers=auth(agent)).status_code == 404
    ask(client, agent["key"], "SAY new", conversation)
    assert runner.specs[-1].resume_session_id is None and "secret" not in runner.specs[-1].prompt


def test_dots_as_an_id_never_reach_another_route(client, project):
    pid = project["id"]
    agent = make(client, pid)
    page = f"/api/projects/{pid}/support-agents/{agent['id']}"
    for name in ("..", "."):
        post(client, agent["key"], name, [{"id": name, "text": "x"}], answer=False)
        assert client.delete(f"{page}/conversations", params={"conversation": name}).status_code == 204
        post(client, agent["key"], name, [{"id": name, "text": "x"}], answer=False)
        assert delete(client, agent, "messages", id=name) == 204
        assert client.get(f"{page}/conversations").json() == []
        post(client, agent["key"], name, [{"text": "x"}], answer=False)
        assert delete(client, agent, "conversations", conversation=name) == 204
        client.delete(f"{API}/conversations/{name}", headers=auth(agent))
    assert client.get(page).status_code == 200 and client.get(f"{page}/conversations").json() == []
    assert client.delete(f"{page}/conversations").status_code == client.delete(f"{page}/conversations", params={"conversation": " "}).status_code == 422


def test_the_page_lists_what_was_only_read_along_and_deletes_single_questions(client, project):
    pid = project["id"]
    agent = make(client, pid, **TAKES, permissions={"tickets": True})
    page = f"/api/projects/{pid}/support-agents/{agent['id']}"
    post(client, agent["key"], "quiet", [{"id": "1", "text": "a"}, {"id": "2", "text": "b"}], answer=False)
    ask(client, agent["key"], "SAY hi", "loud")
    (row,) = client.get(f"{page}/conversations").json()
    assert row.pop("last_message_at").endswith("Z") and row == {"conversation": "quiet", "messages": 2, "files": 0}

    alone = send(client, agent, [("a.log", b"x")], question="secret\nSAY one").json()["id"]
    assert client.delete(f"{page}/requests/{alone}").status_code == client.delete(f"{page}/requests/{alone}").status_code == 204
    assert "secret" not in everything(client) and on_disk(client) == []
    other = make(client, pid, name="Other")
    kept = ask(client, agent["key"], "SAY two").json()["id"]
    assert client.delete(f"/api/projects/{pid}/support-agents/{other['id']}/requests/{kept}").status_code == 204
    assert client.get(f"{ASK}/{kept}", headers=auth(agent)).status_code == 200


def test_a_single_message_goes_and_the_next_turn_starts_without_it(client, project):
    pid, runner = project["id"], client.app_ref.state.runner
    agent = make(client, pid, batch_seconds=0)
    post(client, agent["key"], "c", [{"id": "1", "author": "ann", "text": "public"}, {"id": "2", "author": "bob", "text": "secret"}, {"id": "3", "author": "cy", "text": "q\nSAY [re:3] fine"}], wait=30)
    post(client, agent["key"], "c", [{"id": "4", "author": "bob", "text": "more secret\nSAY [re:4] secret too"}], wait=30)
    assert runner.specs[-1].resume_session_id
    assert delete(client, agent, "messages/2") == delete(client, agent, "messages/4") == delete(client, agent, "messages/nope") == 204
    left = everything(client)
    assert "secret" not in left and "public" in left and "fine" in left
    wait_for(lambda: erased(client))
    assert set(runner.deleted_sessions) == {f"session-{runner.specs[0].run_id}"}
    post(client, agent["key"], "c", [{"id": "5", "author": "ann", "text": "q\nSAY five"}], wait=30)
    spec = runner.specs[-1]
    assert spec.resume_session_id is None and "secret" not in spec.prompt and "[1] ann" in spec.prompt and "you: fine" in spec.prompt


def test_a_running_turn_is_cut_off_and_writes_nothing_back(client, project):
    pid, runner = project["id"], client.app_ref.state.runner
    agent = make(client, pid, batch_seconds=1)
    support = client.app_ref.state.runs.support
    held = post(client, agent["key"], "c", [{"id": "1", "text": "secret\nHOLD\nSAY secret"}]).json()["request"]["id"]
    wait_for(lambda: client.get(f"{ASK}/{held}", headers=auth(agent)).json()["status"] == "working" and runner.active)
    waiting = post(client, agent["key"], "c", [{"id": "2", "text": "secret as well"}]).json()["request"]["id"]
    assert delete(client, agent, "conversations/c") == 204
    runner.released = True
    assert runner.active == set() and not support._tasks and not support._waiting and not support._running and not support._quiet and not support._due
    assert "secret" not in everything(client)
    assert [client.get(f"{ASK}/{i}", headers=auth(agent)).status_code for i in (held, waiting)] == [404, 404]
    assert ask(client, agent["key"], "SAY again", "c").json()["answer"] == "again"


def test_the_other_messages_of_a_cut_off_turn_are_still_answered(client, project):
    pid, runner = project["id"], client.app_ref.state.runner
    agent = make(client, pid, batch_seconds=1)
    held = post(client, agent["key"], "c", [{"id": "1", "text": "secret"}, {"id": "2", "text": "q\nHOLD\nSAY [re:2] yes"}]).json()["request"]["id"]
    wait_for(lambda: runner.active)
    assert delete(client, agent, "messages/1") == 204
    runner.released = True
    done = client.get(f"{ASK}/{held}?wait=30", headers=auth(agent)).json()
    assert done["status"] == "answered" and done["answer"] == "yes" and "secret" not in runner.specs[-1].prompt and len(runner.specs) == 2

    runner.released = False  # read along only, never in a turn: the running one goes on
    post(client, agent["key"], "c", [{"id": "3", "text": "q\nHOLD\nSAY on"}])
    wait_for(lambda: len(runner.specs) == 3 and runner.active)
    post(client, agent["key"], "c", [{"id": "4", "text": "secret"}], answer=False)
    waiting = post(client, agent["key"], "c", [{"id": "5", "text": "secret"}]).json()["request"]["id"]
    assert delete(client, agent, "messages/4") == delete(client, agent, "messages/5") == 204
    assert runner.active and client.get(f"{ASK}/{waiting}", headers=auth(agent)).status_code == 404
    runner.released = True
    wait_for(lambda: not runner.active)
    assert len(runner.specs) == 3 and "secret" not in everything(client)


def test_a_question_to_the_manager_goes_too(client, project):
    pid, runner = project["id"], client.app_ref.state.runner
    agent = make(client, pid, permissions={"ask_manager": True})
    ask(client, agent["key"], 'TOOL ask_manager {"question": "SAY secret"}', "c", wait=60)
    assert "Question from Support agent" in everything(client)
    assert delete(client, agent, "conversations/c") == 204
    left = everything(client)
    assert "secret" not in left and "Question from Support agent" not in left and "question, deleted" in left

    held = ask(client, agent["key"], 'TOOL ask_manager {"question": "HOLD\\nSAY secret"}', "c", wait=0).json()["id"]
    wait_for(lambda: len(runner.active) == 2)
    assert client.get(f"{ASK}/{held}", headers=auth(agent)).json()["status"] == "asking_manager"
    assert delete(client, agent, "conversations/c") == 204
    runner.released = True
    client.app_ref.state.runs.support._erase_now.set()
    wait_for(lambda: not runner.active and erased(client))
    assert "secret" not in everything(client)


def test_a_runner_away_is_asked_again_and_deleted_ones_still_count(client, project):
    pid, runner = project["id"], client.app_ref.state.runner
    agent = make(client, pid, rate_per_day=2)
    ask(client, agent["key"], "SAY one", "c")
    runner.reachable = False
    assert delete(client, agent, "conversations/c") == 204 and not erased(client)
    runner.reachable = True
    client.portal.call(client.app_ref.state.runs.support.erase_soon)
    wait_for(lambda: erased(client))
    assert len(runner.deleted_sessions) == 1
    assert ask(client, agent["key"], "SAY two", "c").status_code == 202 and delete(client, agent, "conversations/c") == 204
    assert ask(client, agent["key"], "SAY three", "c").status_code == 429


def test_the_manager_sees_how_long_things_are_kept(client, project):
    pid = project["id"]
    make(client, pid, keep_days=12)
    client.patch(f"/api/projects/{pid}", json={"signal_retention_days": 0})
    assert "keep_days 12" in manager_tool(client, pid, "support_agents", {})
    assert "signal_retention_days: 0" in manager_tool(client, pid, "get_project", {})
