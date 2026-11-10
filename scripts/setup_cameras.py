"""Isi tabel cameras untuk uji pipeline: "Kamera 1", "Kamera 2", ... sesuai urutan sumber.
(Alternatif dari form "Tambah Kamera" di FE / POST /cameras.)

Sumber boleh berupa:
  0, 1, ...          webcam di komputer yang menjalankan BE (0 = webcam pertama)
  rtsp://... http://  CCTV / IP camera
  path/video.mp4     file video lokal (diputar ulang terus seperti CCTV)

Contoh:
    python scripts/setup_cameras.py 0
    python scripts/setup_cameras.py 0 rtsp://192.168.1.20:554/stream --location "Ruang Konstruksi"

Kamera dengan nama yang sudah ada diperbarui (bukan dibuat dobel). Semua dibuat
status "active", jadi langsung jalan saat uvicorn di-start (atau restart uvicorn).
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.database import SessionLocal  # noqa: E402
from app.models import ai_model, detection_log, user  # noqa: E402,F401  (daftarkan semua tabel)
from app.models.camera import Camera  # noqa: E402
from app.models.environment import Location  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("sources", nargs="+", help="sumber kamera 1, 2, ... (maks 4)")
    ap.add_argument("--location", default="Lab", help="nama lokasi (dibuat kalau belum ada, default: Lab)")
    ap.add_argument("--fps", type=int, default=5, help="target fps inference per kamera (default: 5)")
    args = ap.parse_args()
    if len(args.sources) > 4:
        ap.error("maksimal 4 sumber")

    with SessionLocal() as db:
        location = db.query(Location).filter(Location.name == args.location).first()
        if location is None:
            location = Location(name=args.location)
            db.add(location)
            db.flush()
            print(f"lokasi '{args.location}' dibuat")

        for i, source in enumerate(args.sources, start=1):
            name = f"Kamera {i}"
            cam = db.query(Camera).filter(Camera.name == name).first()
            action = "diperbarui"
            if cam is None:
                cam = Camera(name=name)
                db.add(cam)
                action = "dibuat"
            cam.stream_url = source
            cam.source_type = "cctv"
            cam.location_id = location.id
            cam.status = "active"
            cam.target_fps = args.fps
            print(f"{name:<9} {action:<10} -> {source}")
        db.commit()

    print("\nSelesai. Jalankan / restart: uvicorn app.main:app --reload")
    print("Lalu buka: http://localhost:8000/pipeline/monitor")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
