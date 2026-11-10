from contextlib import asynccontextmanager
from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api import auth, cameras, detection_logs, locations, pipeline, users, violations
from app.api.deps import get_current_user, require_super_admin
from app.core.config import settings
from app.core.database import SessionLocal
from app.models.camera import Camera
from app.pipeline.hub import inference_hub
from app.services.camera_manager import camera_manager

# import semua model biar SQLAlchemy tau semua tabel pas create_all
from app.models import user, environment, ai_model, camera as camera_model, detection_log  # noqa: F401


@asynccontextmanager
async def lifespan(app: FastAPI):
    # --- Startup ---
    if inference_hub.enabled:
        inference_hub.load_profiles()
    db = SessionLocal()
    try:
        active_cameras = db.query(Camera).filter(Camera.status == "active").all()
        for cam in active_cameras:
            camera_manager.start_from_record(cam)
    finally:
        db.close()
    print(f"[startup] {len(active_cameras)} kamera aktif ditarik streamnya")

    yield

    # --- Shutdown ---
    camera_manager.stop_all()
    print("[shutdown] semua stream kamera & pipeline inference dihentikan")


app = FastAPI(title="APD Detection API (Simovis)", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_methods=["*"],
    allow_headers=["*"],
)

login_required = [Depends(get_current_user)]

app.include_router(auth.router, prefix="/auth", tags=["Auth"])
app.include_router(users.router, prefix="/users", tags=["Users"], dependencies=[Depends(require_super_admin)])
app.include_router(locations.router, prefix="/locations", tags=["Locations"], dependencies=login_required)
app.include_router(cameras.router, prefix="/cameras", tags=["Cameras"], dependencies=login_required)
app.include_router(violations.router, prefix="/violations", tags=["Violations"], dependencies=login_required)
app.include_router(detection_logs.router, prefix="/detection-logs", tags=["Detection Logs"], dependencies=login_required)
app.include_router(pipeline.router, prefix="/pipeline", tags=["Pipeline"])


@app.get("/")
def root():
    return {"message": "APD Detection API is running"}


@app.get("/health")
def health_check():
    return {"status": "ok"}
