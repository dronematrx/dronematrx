from fastapi import APIRouter

from app.api.routes import auth, auto_mission, drones, geofences, mission_control, mission_planning, missions, models, ops, orca, replay, safety, simulations

api_router = APIRouter()
api_router.include_router(auth.router)
api_router.include_router(drones.router)
# replay first: its static paths (/missions/reports/...) must win over /missions/{mission_id}
api_router.include_router(replay.router)
api_router.include_router(replay.files_router)
# mission_planning first: its static paths (/missions/templates) must win over /missions/{mission_id}
api_router.include_router(mission_planning.router)
api_router.include_router(auto_mission.router)
api_router.include_router(missions.router)
api_router.include_router(geofences.router)
api_router.include_router(orca.router)
api_router.include_router(ops.comms_router)
api_router.include_router(ops.telemetry_router)
api_router.include_router(ops.messaging_router)
api_router.include_router(simulations.router)
api_router.include_router(mission_control.router)
api_router.include_router(mission_control.video_router)
api_router.include_router(mission_control.detections_router)
api_router.include_router(models.router)
api_router.include_router(safety.router)
