import logging
from typing import Any

from app.database import world_store
from app.services.world_generation import (
    BLUEPRINT_VERSION,
    BlueprintGenerationError,
    generate_world_blueprint,
)


logger = logging.getLogger(__name__)


def generate_world(world_id: str, *, retry: bool = False) -> bool:
    """Idempotently generate and persist a single approved journey's world."""
    if not world_store.begin_generation(world_id, retry=retry):
        return False
    world = world_store.get_world(world_id, _lookup_user_id(world_id))
    if world is None or world.get("quest") is None:
        world_store.fail_generation(world_id, "Approved journey context is unavailable.")
        return False
    usage: dict[str, int] = {}
    try:
        blueprint, usage = generate_world_blueprint(
            world["quest"]["objective"], world["quest"]["steps"]
        )
        saved = world_store.save_generated_blueprint(
            world_id, blueprint, BLUEPRINT_VERSION, usage
        )
        if not saved:
            world_store.fail_generation(world_id, "Generated blueprint could not be persisted.", usage)
        return saved
    except BlueprintGenerationError as exc:
        world_store.fail_generation(world_id, str(exc), exc.usage)
        logger.warning("World blueprint generation failed for %s: %s", world_id, exc)
        return False
    except Exception:
        world_store.fail_generation(world_id, "World generation encountered an internal error.", usage)
        logger.exception("Unexpected world generation failure for %s", world_id)
        return False


def queue_world_retry(world_id: str, user_id: str) -> dict[str, Any] | None:
    world = world_store.get_world(world_id, user_id)
    if world is None:
        return None
    if world["generation_status"] == "failed":
        world_store.queue_failed_generation(world_id, user_id)
    return world_store.get_world(world_id, user_id)


def recover_pending_world_generation() -> None:
    """At startup, mark interrupted work recoverable and resume unstarted jobs."""
    world_store.recover_interrupted_generations()
    for world_id in world_store.pending_world_ids():
        generate_world(world_id)


def _lookup_user_id(world_id: str) -> str:
    from app.database.store import get_connection

    with get_connection() as connection:
        row = connection.execute("SELECT user_id FROM worlds WHERE id = ?", (world_id,)).fetchone()
    return row["user_id"] if row else ""
