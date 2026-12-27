import json
from types import SimpleNamespace

import pytest

from app.database import store, world_store
from app.execution.evaluator import EvaluationReport
from app.services import world_generation, worlds, world_progress


@pytest.fixture
def isolated_db(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "DATABASE_PATH", tmp_path / "worlds.db")
    monkeypatch.setattr(store, "STORAGE_DIR", tmp_path)
    store.initialize_database()


def valid_blueprint(world_name="A Study in Motion"):
    return {
        "world_name": world_name,
        "theme": "A changing observatory for learning",
        "narrative": "A quiet chain of islands makes room for each new lesson.",
        "atmosphere": "Soft evening light over distant geometric islands.",
        "architecture_style": "Layered stone observatory with open arches",
        "environment_description": "Two floating terraces meet below a distant observatory.",
        "palette": ["#34284f", "#8d79bc", "#d9bd8c", "#536d7a"],
        "lighting_direction": "Warm light from the upper left",
        "islands": [
            {"step_index": 0, "name": "First terrace", "x": -50, "y": 10, "size": 1.1, "elevation": 0.2},
            {"step_index": 1, "name": "Quiet library", "x": 45, "y": -15, "size": 1.3, "elevation": 0.7},
        ],
        "pathways": [{"from_step": 0, "to_step": 1, "geometry": "bridge", "points": [{"x": -50, "y": 10}, {"x": 0, "y": 0}, {"x": 45, "y": -15}]}],
        "locations": [
            {"step_index": 0, "name": "Gather the first ideas", "description": "A small covered place to collect the first learning materials.", "geometry": "arch", "x": -50, "y": 10, "width": 1, "height": 1.5, "depth": 0.5, "palette_index": 0},
            {"step_index": 1, "name": "Practice the lesson", "description": "An open library tower for a focused practice session.", "geometry": "observatory", "x": 45, "y": -15, "width": 1.4, "height": 2.8, "depth": 0.8, "palette_index": 1},
        ],
        "final_landmark": {"name": "The Learning Observatory", "description": "A lasting observatory that marks the verified completion of this goal.", "geometry": "observatory", "x": 75, "y": -48, "width": 1.5, "height": 3.2, "depth": 0.8, "palette_index": 2},
        "rendering": {"camera_angle": "isometric", "atmosphere": "dusk", "horizon_height": 0.42, "ambient_glow": 0.32},
    }


def make_response(data, usage=None):
    return SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content=data if isinstance(data, str) else json.dumps(data)))],
        usage=SimpleNamespace(
            prompt_tokens=(usage or {}).get("prompt_tokens", 111),
            completion_tokens=(usage or {}).get("completion_tokens", 222),
            total_tokens=(usage or {}).get("total_tokens", 333),
        ),
    )


def make_world(user_id="local-demo-user", objective="learn Java"):
    conversation = store.create_conversation(user_id)
    proposal_id = f"proposal-{objective.replace(' ', '-')}"
    store.add_conversation_message(
        conversation_id=conversation["id"], user_id=user_id, role="assistant",
        content="Review this journey.", metadata={"quest_proposal": {"id": proposal_id, "status": "proposed"}},
    )
    quest = store.approve_quest(
        conversation_id=conversation["id"], proposal_id=proposal_id,
        title=f"Study {objective}", objective=objective,
        steps=["Gather relevant learning materials", "Practice one focused example"],
        priority="medium", due_at=None, suggested_xp=20, user_id=user_id,
    )
    return world_store.ensure_world_for_quest(user_id, quest["id"]), quest


def install_fake_sarvam(monkeypatch, response, calls=None):
    def complete(**kwargs):
        if calls is not None:
            calls.append(kwargs)
        return response

    monkeypatch.setattr(
        world_generation, "get_sarvam_client",
        lambda: SimpleNamespace(chat=SimpleNamespace(completions=complete)),
    )


def test_valid_generation_is_automatic_idempotent_and_persisted(isolated_db, monkeypatch):
    world, quest = make_world()
    calls = []
    install_fake_sarvam(monkeypatch, make_response(valid_blueprint()), calls)
    assert worlds.generate_world(world["id"])
    assert not worlds.generate_world(world["id"])
    saved = world_store.get_world(world["id"], "local-demo-user")
    assert saved["generation_status"] == "completed"
    assert saved["blueprint"]["world_name"] == "A Study in Motion"
    assert saved["token_usage"] == {"input_tokens": 111, "output_tokens": 222, "total_tokens": 333}
    assert saved["generation_attempts"] == 1
    assert saved["generation_history"][0]["status"] == "completed"
    assert len(saved["nodes"]) == 3
    assert saved["nodes"][-1]["node_type"] == "destination"
    assert all(structure["structure_state"] == "locked" for structure in saved["structures"])
    assert len(calls) == 1
    assert saved["current_stage"] == "nirdhar"
    assert saved["achievement"] is None
    assert world_store.ensure_world_for_quest("local-demo-user", quest["id"])["id"] == world["id"]
    store.initialize_database()
    assert world_store.get_world(world["id"], "local-demo-user")["blueprint"]["world_name"] == "A Study in Motion"


def test_invalid_json_and_structure_are_failed_then_safe_retry_completes(isolated_db, monkeypatch):
    world, _ = make_world()
    install_fake_sarvam(monkeypatch, make_response("not json"))
    assert not worlds.generate_world(world["id"])
    failed = world_store.get_world(world["id"], "local-demo-user")
    assert failed["generation_status"] == "failed"
    assert failed["generation_attempts"] == 1
    assert failed["generation_history"][0]["status"] == "failed"

    invalid = valid_blueprint()
    invalid["locations"][0]["geometry"] = "<script>"
    install_fake_sarvam(monkeypatch, make_response(invalid))
    assert worlds.queue_world_retry(world["id"], "local-demo-user")["generation_status"] == "pending"
    assert not worlds.generate_world(world["id"])
    assert world_store.get_world(world["id"], "local-demo-user")["generation_status"] == "failed"

    install_fake_sarvam(monkeypatch, make_response(valid_blueprint("A New Learning World")))
    worlds.queue_world_retry(world["id"], "local-demo-user")
    assert worlds.generate_world(world["id"])
    completed = world_store.get_world(world["id"], "local-demo-user")
    assert completed["generation_status"] == "completed"
    assert completed["generation_attempts"] == 3
    assert [attempt["status"] for attempt in completed["generation_history"]] == ["failed", "failed", "completed"]
    assert completed["blueprint"]["world_name"] == "A New Learning World"


def test_provider_failure_does_not_remove_approved_quest_and_can_retry(isolated_db, monkeypatch):
    world, quest = make_world()

    def fail(**_):
        raise RuntimeError("provider unavailable")

    monkeypatch.setattr(world_generation, "get_sarvam_client", lambda: SimpleNamespace(chat=SimpleNamespace(completions=fail)))
    assert not worlds.generate_world(world["id"])
    assert store.get_task(quest["task_id"])["description"] == "learn Java"
    assert store.list_tasks()[0]["description"] == "learn Java"
    assert world_store.get_world(world["id"], "local-demo-user")["generation_status"] == "failed"


def test_different_goals_generate_different_dynamic_worlds(isolated_db, monkeypatch):
    first, _ = make_world(objective="learn Java")
    second, _ = make_world(objective="launch a bakery")
    calls = []

    def complete(**kwargs):
        prompt = kwargs["messages"][1]["content"]
        calls.append(prompt)
        title = "The Code Observatory" if "learn Java" in prompt else "The Floating Market City"
        return make_response(valid_blueprint(title))

    monkeypatch.setattr(world_generation, "get_sarvam_client", lambda: SimpleNamespace(chat=SimpleNamespace(completions=complete)))
    assert worlds.generate_world(first["id"])
    assert worlds.generate_world(second["id"])
    first_saved = world_store.get_world(first["id"], "local-demo-user")
    second_saved = world_store.get_world(second["id"], "local-demo-user")
    assert first_saved["blueprint"]["world_name"] != second_saved["blueprint"]["world_name"]
    assert "learn Java" in calls[0]
    assert "launch a bakery" in calls[1]


def test_world_access_is_user_scoped_and_generation_never_sets_progress(isolated_db, monkeypatch):
    world, quest = make_world(user_id="user-a")
    install_fake_sarvam(monkeypatch, make_response(valid_blueprint()))
    assert worlds.generate_world(world["id"])
    assert world_store.get_world(world["id"], "user-b") is None
    assert world_store.list_worlds("user-b") == []
    assert world_store.list_achievements("user-a") == []

    assert not world_progress.record_verified_quest_execution(
        quest["task_id"], EvaluationReport("execution-unverified", False), "user-a"
    )
    generated = world_store.get_world(world["id"], "user-a")
    assert generated["current_stage"] == "nirdhar"
    assert generated["achievement"] is None
    assert all(node["state"] != "completed" for node in generated["nodes"])

    passed = EvaluationReport("execution-verified", True)
    assert world_progress.record_verified_quest_execution(quest["task_id"], passed, "user-a")
    assert not world_progress.record_verified_quest_execution(quest["task_id"], passed, "user-a")
    completed = world_store.get_world(world["id"], "user-a")
    assert completed["current_stage"] == "siddhi"
    assert completed["achievement"]["landmark_name"] == "The Learning Observatory"
    assert len(world_store.list_achievements("user-a")) == 1


def test_generation_restart_recovery_does_not_duplicate_completed_world(isolated_db):
    world, _ = make_world()
    assert world_store.begin_generation(world["id"])
    assert world_store.recover_interrupted_generations() == 1
    failed = world_store.get_world(world["id"], "local-demo-user")
    assert failed["generation_status"] == "failed"
    assert failed["generation_attempts"] == 1
    assert world_store.ensure_world_for_quest("local-demo-user", world["quest_id"])["id"] == world["id"]
