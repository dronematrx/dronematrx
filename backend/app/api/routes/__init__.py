from fastapi import APIRouter

from app.api.routes import admin, analytics, auth, auto_mission, drones, geofences, mission_control, mission_planning, missions, models, offline, ops, orca, replay, safety, simulations, system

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
api_router.include_router(admin.router)
api_router.include_router(system.router)
api_router.include_router(analytics.router)
api_router.include_router(offline.router)
