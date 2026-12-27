from fastapi import APIRouter, BackgroundTasks, HTTPException

from app.database import world_store
from app.database.store import initialize_database
from app.integrations.google_oauth import LOCAL_DEMO_USER_ID
from app.services.worlds import generate_world, queue_world_retry


router = APIRouter(prefix="/api/worlds", tags=["World of Siddhi"])


@router.get("/")
async def list_worlds(background_tasks: BackgroundTasks):
    initialize_database()
    items = world_store.list_worlds(LOCAL_DEMO_USER_ID)
    for world in items:
        if world["generation_status"] == "pending":
            background_tasks.add_task(generate_world, world["id"])
    return {"success": True, "worlds": items}


@router.get("/achievements")
async def get_achievements():
    initialize_database()
    return {
        "success": True,
        "achievements": world_store.list_achievements(LOCAL_DEMO_USER_ID),
    }


@router.get("/{world_id}")
async def get_world(world_id: str, background_tasks: BackgroundTasks):
    initialize_database()
    world = world_store.get_world(world_id, LOCAL_DEMO_USER_ID)
    if world is None:
        raise HTTPException(status_code=404, detail="World not found")
    if world["generation_status"] == "pending":
        background_tasks.add_task(generate_world, world_id)
    return {"success": True, "world": world}


@router.post("/{world_id}/retry")
async def retry_world(world_id: str, background_tasks: BackgroundTasks):
    initialize_database()
    world = queue_world_retry(world_id, LOCAL_DEMO_USER_ID)
    if world is None:
        raise HTTPException(status_code=404, detail="World not found")
    if world["generation_status"] == "pending":
        background_tasks.add_task(generate_world, world_id)
    return {"success": True, "world": world}


@router.post("/{world_id}/{action}")
async def change_journey_state(world_id: str, action: str):
    initialize_database()
    statuses = {"pause": "paused", "resume": "active", "abandon": "abandoned"}
    if action not in statuses:
        raise HTTPException(status_code=404, detail="Journey action not found")
    world = world_store.set_journey_status(
        world_id, LOCAL_DEMO_USER_ID, statuses[action]
    )
    if world is None:
        raise HTTPException(status_code=404, detail="Active journey not found")
    return {"success": True, "world": world}
