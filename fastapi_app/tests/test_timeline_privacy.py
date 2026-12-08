import json

import pytest

from conftest import login
from test_api_endpoints import reviewer, seed_two_applications, workflow


@pytest.mark.parametrize("payload", [
    {"decision": "PRIVATE_HISTORY_MARKER"},
    {"decision": {"phone": "PRIVATE_HISTORY_MARKER"}},
    {"decision": ["PRIVATE_HISTORY_MARKER"]},
    {key: "PRIVATE_HISTORY_MARKER" for key in
     ("decision", "level_id", "attempt", "to_stage", "target")},
    {key: {"phone": "PRIVATE_HISTORY_MARKER"} for key in
     ("decision", "level_id", "attempt", "to_stage", "target")},
    ["PRIVATE_HISTORY_MARKER"],
    "PRIVATE_HISTORY_MARKER",
    None,
    {"attempt": True},
])
@pytest.mark.parametrize("email,role", [
    ("reviewer-a@plaksha.edu.in", "REVIEWER"),
    ("alice@plaksha.edu.in", "STUDENT"),
])
def test_timeline_payload_does_not_bypass_permissions(client, database, payload, email, role):
    graph = workflow(("review", "Review", [
        reviewer("review", "reviewer-a@plaksha.edu.in")
    ]))
    _, _, app_id, _, _, _ = seed_two_applications(database, graph)
    valid = {"decision": "approve", "level_id": "review", "target": "student",
             "to_stage": "Review", "attempt": 1}
    with database.connect() as conn:
        for value in (payload, valid):
            conn.execute(
                "INSERT INTO timeline_events(application_id,event_type,event_payload_json,actor_email,created_at) VALUES (?,?,?,?,?)",
                (app_id, "REVIEW_DECISION", json.dumps(value),
                 "reviewer-a@plaksha.edu.in", "2026-09-26"),
            )
    login(client, email, role)
    response = client.get(f"/api/applications/{app_id}")
    assert response.status_code == 200
    assert "PRIVATE_HISTORY_MARKER" not in response.text
    data = response.json()
    assert data["application_file"]["full_name"] == "Alice"
    if role == "REVIEWER":
        assert "statement" not in data["application_file"]
    assert data["timeline"][-2]["event_payload"] == {}
    assert data["timeline"][-1]["event_payload"] == valid
    assert all("event_payload_json" not in event and "actor_email" not in event
               for event in data["timeline"])

    # The persisted audit record and administrator access retain the original data.
    login(client, "oge@plaksha.edu.in", "ADMIN")
    admin_response = client.get(f"/api/applications/{app_id}")
    assert admin_response.status_code == 200
    assert admin_response.json()["timeline"][-2]["event_payload"] == payload


@pytest.mark.parametrize("storage", ["snapshot", "tables"])
def test_legacy_workflow_preserves_derived_level_metadata(client, database, storage):
    graph = workflow(("review", "Review", [
        reviewer("review", "reviewer-a@plaksha.edu.in")
    ]))
    _, version_id, app_id, _, _, _ = seed_two_applications(database, graph)
    legacy_graph = graph.model_dump()
    legacy_graph.pop("levels")
    for node in legacy_graph["nodes"]:
        node["metadata"].pop("level_id", None)
        node["metadata"].pop("level_name", None)
    with database.connect() as conn:
        if storage == "snapshot":
            definition = json.loads(conn.execute(
                "SELECT definition_json FROM graph_versions WHERE id=?", (version_id,)
            ).fetchone()[0])
            definition["graph"] = legacy_graph
            conn.execute("UPDATE graph_versions SET definition_json=? WHERE id=?",
                         (json.dumps(definition), version_id))
        else:
            conn.execute("UPDATE graph_versions SET definition_json=NULL WHERE id=?", (version_id,))
            for node in legacy_graph["nodes"]:
                conn.execute("UPDATE graph_nodes SET metadata=? WHERE graph_version_id=? AND node_key=?",
                             (json.dumps(node["metadata"]), version_id, node["node_key"]))
        expected = {"level_id": "level_1", "target": "level_1", "to_stage": "Level 1"}
        conn.execute(
            "INSERT INTO timeline_events(application_id,event_type,event_payload_json,created_at) VALUES (?,?,?,?)",
            (app_id, "LEVEL_COMPLETED", json.dumps(expected), "2026-09-26"),
        )
    login(client, "reviewer-a@plaksha.edu.in", "REVIEWER")
    response = client.get(f"/api/applications/{app_id}")
    assert response.status_code == 200
    assert response.json()["timeline"][-1]["event_payload"] == expected
