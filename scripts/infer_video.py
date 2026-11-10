"""Jalankan model + mapping sebuah profil ke file video, tanpa DB dan tanpa API.

Gunanya: ngetes model dari teman (kelas, threshold, mapping) sebelum dipasang
ke kamera. Frame diambil berdasarkan waktu video (bukan jam dinding), jadi hasil
bisa diulang dan tiap baris punya timestamp posisi di video.

Contoh:
    python scripts/infer_video.py --video sampel.mp4
    python scripts/infer_video.py --video sampel.mp4 --profile default --fps 2 --out hasil.mp4 --jsonl hasil.jsonl
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import cv2  # noqa: E402

from app.core.config import resolve_path, settings  # noqa: E402
from app.pipeline.engine import InferenceEngine, annotate  # noqa: E402
from app.pipeline.profiles import load_profile, load_profiles  # noqa: E402
from app.pipeline.types import FramePacket  # noqa: E402


def pick_profile(name_or_path: str):
    path = Path(name_or_path)
    if path.suffix in (".yaml", ".yml") and path.is_file():
        return load_profile(path)
    profiles, errors = load_profiles(resolve_path(settings.pipeline_profiles_dir))
    if name_or_path not in profiles:
        raise SystemExit(f"profil '{name_or_path}' tidak ada. Tersedia: {sorted(profiles)}; error: {errors}")
    return profiles[name_or_path]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--video", required=True, help="path file video")
    ap.add_argument("--profile", default="default", help="nama profil atau path file .yaml")
    ap.add_argument("--fps", type=float, default=5.0, help="berapa frame per detik video yang di-inference")
    ap.add_argument("--out", help="simpan video ber-anotasi (.mp4)")
    ap.add_argument("--jsonl", help="simpan hasil per frame sebagai JSON lines")
    ap.add_argument("--max-frames", type=int, default=0, help="batasi jumlah frame yang di-inference (0 = semua)")
    args = ap.parse_args()

    profile = pick_profile(args.profile)
    engine = InferenceEngine.from_profile(profile)
    print(f"profil: {profile.name} | model: {profile.weights_path}")
    for w in engine.load():
        print(f"  peringatan: {w}")
    print(f"  kelas model: {engine.detector.class_names}")

    cap = cv2.VideoCapture(args.video)
    if not cap.isOpened():
        raise SystemExit(f"video tidak bisa dibuka: {args.video}")
    video_fps = cap.get(cv2.CAP_PROP_FPS) or 25.0
    stride = max(1, round(video_fps / args.fps)) if args.fps > 0 else 1
    total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    print(f"video: {video_fps:.1f} fps, {total} frame -> inference tiap {stride} frame")

    writer = None
    jsonl = open(args.jsonl, "w", encoding="utf-8") if args.jsonl else None
    statuses: Counter = Counter()
    conditions: Counter = Counter()
    idx = processed = 0
    total_ms = 0.0
    try:
        while True:
            ok, frame = cap.read()
            if not ok:
                break
            if idx % stride == 0:
                t = idx / video_fps
                result = engine.process([FramePacket(Path(args.video).name, frame, t)])[0]
                processed += 1
                total_ms += result.inference_ms
                statuses[result.status] += 1
                conditions.update(result.counts())
                counts = ", ".join(f"{k}={v}" for k, v in result.counts().items()) or "-"
                print(f"[{t:7.2f}s] frame {idx:6d} | {result.status:<16} | {counts} | {result.inference_ms:.0f} ms")
                if jsonl:
                    row = {"frame": idx, "video_time": round(t, 3), **result.summary()}
                    row.pop("captured_at", None)
                    jsonl.write(json.dumps(row, ensure_ascii=False) + "\n")
                if args.out:
                    img = annotate(result)
                    if writer is None:
                        h, w = img.shape[:2]
                        out_fps = max(1.0, video_fps / stride)
                        writer = cv2.VideoWriter(args.out, cv2.VideoWriter_fourcc(*"mp4v"), out_fps, (w, h))
                    writer.write(img)
                if args.max_frames and processed >= args.max_frames:
                    break
            idx += 1
    finally:
        cap.release()
        if writer is not None:
            writer.release()
        if jsonl:
            jsonl.close()

    print("\nringkasan")
    print(f"  frame di-inference : {processed} (rata-rata {total_ms / max(processed, 1):.0f} ms/frame)")
    print(f"  status per frame   : {dict(statuses)}")
    print(f"  jumlah subjek      : {dict(conditions)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
