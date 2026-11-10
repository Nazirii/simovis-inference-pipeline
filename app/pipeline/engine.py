"""InferenceEngine = detector + mapper. Tidak tahu soal thread, kamera, atau DB,
jadi bisa dipakai thread inference (live) maupun script video (offline)."""
from __future__ import annotations

import time

import cv2
import numpy as np

from app.pipeline.detectors import Detector, build_detector
from app.pipeline.mapping import BaseMapper
from app.pipeline.profiles import Profile
from app.pipeline.types import FramePacket, FrameResult

# warna BGR
_RED = (40, 40, 220)
_GREEN = (60, 170, 60)
_GRAY = (120, 120, 120)


class InferenceEngine:
    def __init__(self, detector: Detector, mapper: BaseMapper):
        self.detector = detector
        self.mapper = mapper
        self.warnings: list[str] = []

    @classmethod
    def from_profile(cls, profile: Profile) -> "InferenceEngine":
        m = profile.spec.model
        detector = build_detector(m.backend, profile.weights_path, m.conf, m.iou, m.imgsz, m.device)
        return cls(detector, profile.mapper)

    def load(self) -> list[str]:
        """Muat model lalu cocokkan kelasnya dengan mapping. Error kalau tidak ada yang cocok."""
        self.detector.load()
        self.warnings = self.mapper.check_model_classes(self.detector.class_names)
        return self.warnings

    def process(self, packets: list[FramePacket]) -> list[FrameResult]:
        if not packets:
            return []
        start = time.perf_counter()
        detections = self.detector.predict([p.frame for p in packets])
        per_frame_ms = (time.perf_counter() - start) * 1000 / len(packets)
        return [
            FrameResult(
                source_id=p.source_id,
                timestamp=p.timestamp,
                frame=p.frame,
                mapping=self.mapper.map(dets),
                inference_ms=per_frame_ms,
            )
            for p, dets in zip(packets, detections)
        ]


def annotate(result: FrameResult, frame: np.ndarray | None = None) -> np.ndarray:
    """Gambar kotak + label hasil inference (merah = pelanggaran, hijau = patuh).

    Default digambar di salinan frame yang di-inference. Kalau `frame` diisi (mis. frame
    kamera yang lebih baru), kotak hasil inference terakhir digambar di atas frame itu."""
    img = (frame if frame is not None else result.frame).copy()
    h, w = img.shape[:2]
    scale = max(0.5, min(w, h) / 900)
    thick = max(1, int(round(scale * 2)))
    box_thick = max(2, thick)

    for s in result.subjects:
        color = s.color or (_RED if s.is_violation else _GREEN)
        text = f"{s.label} {s.detection.confidence:.2f}"
        if s.detection.bbox:
            x1, y1, x2, y2 = (int(v) for v in s.detection.bbox)
            cv2.rectangle(img, (x1, y1), (x2, y2), color, box_thick)
            _label(img, text, (x1, max(y1, 0)), color, scale, thick)
        else:
            _label(img, text, (8, int(40 * scale) + 8), color, scale, thick)

    banner = f"status: {result.status}"
    if result.has_violation:
        color = _RED
    elif any(s.color is None for s in result.subjects):
        color = _GREEN   # ada subjek patuh (two_condition)
    else:
        color = _GRAY    # tidak ada subjek, atau mode passthrough
    _label(img, banner, (8, int(30 * scale)), color, scale, thick)
    return img


def _label(img: np.ndarray, text: str, org: tuple[int, int], color, scale: float, thick: int) -> None:
    (tw, th), base = cv2.getTextSize(text, cv2.FONT_HERSHEY_SIMPLEX, scale, thick)
    x, y = org
    y = max(y, th + base + 2)
    cv2.rectangle(img, (x, y - th - base - 4), (x + tw + 6, y), color, -1)
    cv2.putText(img, text, (x + 3, y - base - 2), cv2.FONT_HERSHEY_SIMPLEX, scale, (255, 255, 255), thick, cv2.LINE_AA)
