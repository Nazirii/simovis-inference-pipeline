from pathlib import Path

import cv2
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse, Response

from app.api.deps import get_current_user
from app.pipeline.hub import inference_hub
from app.services.camera_manager import camera_manager

router = APIRouter()

MONITOR_PAGE = Path(__file__).resolve().parents[1] / "static" / "monitor.html"


@router.get("/monitor", include_in_schema=False)
def monitor_page():
    """Halaman sederhana untuk memantau 4 kamera, inference, dan log deteksi."""
    return FileResponse(MONITOR_PAGE, media_type="text/html")


@router.get("/status", dependencies=[Depends(get_current_user)])
def pipeline_status():
    """Kondisi pipeline real-time: profil & model yang dimuat, worker inference,
    dan per kamera (capture + hasil inference terakhir)."""
    return {
        **inference_hub.status(),
        "cameras": camera_manager.pipeline_status(),
    }


# camera_id -> (versi frame + hasil inference, jpeg). Browser bisa minta lebih sering dari
# fps kamera; kalau belum ada frame/hasil baru, kirim ulang jpeg lama tanpa encode lagi.
_preview_cache: dict[str, tuple[tuple, bytes]] = {}


@router.get("/cameras/{camera_id}/preview.jpg", dependencies=[Depends(get_current_user)])
def camera_preview(camera_id: str, annotated: bool = True):
    """Frame kamera terbaru. annotated=true -> ditumpuk kotak & label dari hasil
    inference terakhir (dipakai terus sampai hasil inference berikutnya keluar).
    Untuk <img>, kirim token lewat ?access_token=..."""
    worker = inference_hub.worker_for(camera_id)
    result = worker.latest_result(camera_id) if worker is not None and annotated else None
    version = (camera_manager.frame_version(camera_id), id(result), annotated)
    cached = _preview_cache.get(camera_id)
    if version[0] is not None and cached is not None and cached[0] == version:
        return _jpeg_response(cached[1])

    frame = camera_manager.get_frame(camera_id)
    if frame is not None and annotated:
        frame = inference_hub.overlay(camera_id, frame)
    if frame is None and annotated:
        frame = inference_hub.preview(camera_id)
    if frame is None:
        raise HTTPException(status_code=404, detail="Belum ada frame untuk kamera ini")
    ok, buf = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 80])
    if not ok:
        raise HTTPException(status_code=500, detail="Gagal encode frame")
    data = buf.tobytes()
    if version[0] is not None:
        _preview_cache[camera_id] = (version, data)
    return _jpeg_response(data)


def _jpeg_response(data: bytes) -> Response:
    return Response(content=data, media_type="image/jpeg", headers={"Cache-Control": "no-store"})
