"""Build servers (#299): rights, the fair queue, what happens when a server goes, and check runs on them."""

from __future__ import annotations


def _add(client, **more) -> dict:
    resp = client.post("/api/build-servers", json={"name": "Big box", **more})
    assert resp.status_code == 200, resp.text
    return resp.json()


def test_servers_and_the_projects_switch(client, project):
    pid = project["id"]
    made = _add(client, limits={"memory_mb": 16000, "disk_free_gb": 50})
    assert made["token"].startswith("pbb_") and made["token"] in made["compose"]
    shown = client.get("/api/build-servers").json()
    assert [(s["name"], s["state"], s["limits"]["memory_mb"]) for s in shown] == [("Big box", "away", 16000)] and "token" not in shown[0]
    settings = client.get(f"/api/projects/{pid}/builds/settings").json()
    assert (settings["enabled"], settings["fallback"], [s["name"] for s in settings["servers"]]) == (False, "runner", ["Big box"])
    saved = client.put(f"/api/projects/{pid}/builds/settings", json={"enabled": True, "fallback": "wait"}).json()
    assert saved["enabled"] and saved["servers_reason"]
    assert client.put(f"/api/projects/{pid}/builds/settings", json={"secrets": ["NOPE"]}).status_code == 400
    sid = shown[0]["id"]
    client.patch(f"/api/build-servers/{sid}", json={"share": "projects", "project_ids": []})
    assert client.get(f"/api/projects/{pid}/builds/settings").json()["servers"] == []
    client.patch(f"/api/build-servers/{sid}", json={"project_ids": [pid]})
    assert client.delete(f"/api/projects/{pid}").status_code == 204
    assert client.get("/api/build-servers").json()[0]["project_ids"] == []
    assert client.delete(f"/api/build-servers/{sid}").status_code == 204
