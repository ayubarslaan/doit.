import json
from types import SimpleNamespace

from fastapi.testclient import TestClient

from app.api import conversations, worlds as world_api
from app.database import store, world_store
from app.main import app
from app.services import world_generation, worlds


client = TestClient(app)


def make_response(data):
    return SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(data)))],
        usage=SimpleNamespace(prompt_tokens=20, completion_tokens=30, total_tokens=50),
    )


def valid_blueprint(world_name):
    return {
        "world_name": world_name, "theme": "An open studio above the water",
        "narrative": "A path of quiet rooms leads toward a bright working place.",
        "atmosphere": "Soft light on a small chain of floating islands.",
        "architecture_style": "Restrained geometric arches and open halls",
        "environment_description": "A bright studio rests at the end of a calm bridge.",
        "palette": ["#34284f", "#8d79bc", "#d9bd8c", "#536d7a"],
        "lighting_direction": "Warm upper-left light",
        "islands": [{"step_index": 0, "name": "First place", "x": -30, "y": 10, "size": 1.1, "elevation": 0.2}],
        "pathways": [],
        "locations": [{"step_index": 0, "name": "Prepare the offer", "description": "A small hall for preparing the first offer.", "geometry": "arch", "x": -30, "y": 10, "width": 1, "height": 1.5, "depth": 0.5, "palette_index": 0}],
        "final_landmark": {"name": "The Studio", "description": "A permanent studio landmark after the objective is verified.", "geometry": "lighthouse", "x": 45, "y": -20, "width": 1.5, "height": 3, "depth": 0.8, "palette_index": 2},
        "rendering": {"camera_angle": "isometric", "atmosphere": "dawn", "horizon_height": 0.4, "ambient_glow": 0.3},
    }


def isolated(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "DATABASE_PATH", tmp_path / "api-world.db")
    monkeypatch.setattr(store, "STORAGE_DIR", tmp_path)
    store.initialize_database()


def install_approved_proposal():
    conversation = store.create_conversation("local-demo-user")
    proposal = {
        "id": "api-proposal", "title": "Launch my studio",
        "objective": "launch my studio", "steps": ["Prepare the first offer"],
        "priority": "medium", "due_at": None, "suggested_xp": 20, "status": "proposed",
    }
    store.add_conversation_message(
        conversation_id=conversation["id"], user_id="local-demo-user",
        role="assistant", content="Review this journey.",
        metadata={"quest_proposal": proposal},
    )
    return conversation["id"]


def test_approval_automatically_generates_one_world_and_is_idempotent(monkeypatch, tmp_path):
    isolated(monkeypatch, tmp_path)
    conversation_id = install_approved_proposal()
    sarvam_calls = []

    def complete(**kwargs):
        sarvam_calls.append(kwargs)
        return make_response(valid_blueprint("The Studio Archipelago"))

    monkeypatch.setattr(world_generation, "get_sarvam_client", lambda: type("Client", (), {"chat": type("Chat", (), {"completions": staticmethod(complete)})()})())
    monkeypatch.setattr(conversations, "generate_world", worlds.generate_world)
    payload = {
        "title": "Launch a small studio", "objective": "launch my studio",
        "steps": ["Prepare the first offer"], "priority": "medium",
        "due_at": None, "suggested_xp": 20,
    }
    first = client.post(
        f"/api/conversations/{conversation_id}/quests/api-proposal/approve", json=payload
    )
    repeated = client.post(
        f"/api/conversations/{conversation_id}/quests/api-proposal/approve", json=payload
    )
    assert first.status_code == repeated.status_code == 200
    assert first.json()["world"]["id"] == repeated.json()["world"]["id"]
    saved_world = world_store.get_world(first.json()["world"]["id"], "local-demo-user")
    assert saved_world["generation_status"] == "completed"
    assert saved_world["blueprint"]["world_name"] == "The Studio Archipelago"
    assert len(sarvam_calls) == 1
    assert len(world_store.list_worlds("local-demo-user")) == 1


def test_dismissal_does_not_create_world_and_world_api_enforces_user_scope(monkeypatch, tmp_path):
    isolated(monkeypatch, tmp_path)
    conversation_id = install_approved_proposal()
    dismissed = client.post(
        f"/api/conversations/{conversation_id}/quests/api-proposal/dismiss"
    )
    assert dismissed.status_code == 200
    assert world_store.list_worlds("local-demo-user") == []

    other = store.create_conversation("user-b")
    store.add_conversation_message(
        conversation_id=other["id"], user_id="user-b", role="assistant",
        content="Review", metadata={"quest_proposal": {"id": "other-proposal"}},
    )
    quest = store.approve_quest(
        conversation_id=other["id"], proposal_id="other-proposal", title="Other",
        objective="other objective", steps=["first step"], priority="medium",
        due_at=None, suggested_xp=10, user_id="user-b",
    )
    world = world_store.ensure_world_for_quest("user-b", quest["id"])
    response = client.get(f"/api/worlds/{world['id']}")
    assert response.status_code == 404
    assert client.get("/api/worlds/achievements").json()["achievements"] == []


def test_dismissed_proposal_cannot_be_approved_and_journey_can_pause_resume_abandon(monkeypatch, tmp_path):
    isolated(monkeypatch, tmp_path)
    conversation_id = install_approved_proposal()
    assert client.post(f"/api/conversations/{conversation_id}/quests/api-proposal/dismiss").status_code == 200
    approved = client.post(
        f"/api/conversations/{conversation_id}/quests/api-proposal/approve",
        json={"title": "Launch", "objective": "launch my studio", "steps": ["Prepare"], "priority": "medium", "due_at": None, "suggested_xp": 20},
    )
    assert approved.status_code == 409
    assert world_store.list_worlds("local-demo-user") == []

    other = store.create_conversation("local-demo-user")
    store.add_conversation_message(
        conversation_id=other["id"], user_id="local-demo-user", role="assistant",
        content="Review", metadata={"quest_proposal": {"id": "journey-proposal"}},
    )
    quest = store.approve_quest(
        conversation_id=other["id"], proposal_id="journey-proposal", title="Journey",
        objective="test a persistent journey", steps=["Take a first step"], priority="medium",
        due_at=None, suggested_xp=10,
    )
    world = world_store.ensure_world_for_quest("local-demo-user", quest["id"])
    assert client.post(f"/api/worlds/{world['id']}/pause").json()["world"]["journey_status"] == "paused"
    assert client.post(f"/api/worlds/{world['id']}/resume").json()["world"]["journey_status"] == "active"
    assert client.post(f"/api/worlds/{world['id']}/abandon").json()["world"]["journey_status"] == "abandoned"
    assert client.post(f"/api/worlds/{world['id']}/resume").status_code == 404


def test_failed_generation_retry_api_queues_one_attempt(monkeypatch, tmp_path):
    isolated(monkeypatch, tmp_path)
    conversation_id = install_approved_proposal()
    quest = store.approve_quest(
        conversation_id=conversation_id, proposal_id="api-proposal",
        title="Launch a small studio", objective="launch my studio",
        steps=["Prepare the first offer"], priority="medium", due_at=None,
        suggested_xp=20,
    )
    world = world_store.ensure_world_for_quest("local-demo-user", quest["id"])
    assert world_store.begin_generation(world["id"])
    world_store.fail_generation(world["id"], "mock provider failure")
    monkeypatch.setattr(world_api, "generate_world", lambda world_id: None)
    response = client.post(f"/api/worlds/{world['id']}/retry")
    assert response.status_code == 200
    assert response.json()["world"]["generation_status"] == "pending"
    assert world_store.list_worlds("local-demo-user")[0]["generation_attempts"] == 1
