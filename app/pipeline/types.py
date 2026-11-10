"""Struktur data yang mengalir di pipeline."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

import numpy as np

# (x1, y1, x2, y2) dalam piksel frame asli
BBox = tuple[float, float, float, float]

# status frame kalau model tidak mendeteksi apa pun yang ada di mapping
NO_SUBJECT = "tidak_ada_objek"
# status frame mapping passthrough kalau ada minimal satu deteksi
DETECTED = "terdeteksi"
# status frame mapping per_class
VIOLATION = "melanggar"
COMPLIANT = "patuh"


@dataclass(frozen=True)
class Detection:
    """Satu keluaran mentah model, belum diterjemahkan."""
    class_id: int
    class_name: str
    confidence: float
    bbox: BBox | None = None  # None = klasifikasi seluruh frame (model classify)

    def to_dict(self) -> dict[str, Any]:
        return {
            "class_id": self.class_id,
            "class_name": self.class_name,
            "confidence": round(self.confidence, 4),
            "bbox": [round(v, 1) for v in self.bbox] if self.bbox else None,
        }


@dataclass(frozen=True)
class MappedSubject:
    """Satu deteksi yang sudah diterjemahkan mapping ke kondisi sistem."""
    detection: Detection
    condition: str              # key kondisi, mis. "lengkap" / "tidak_lengkap"
    label: str                  # label tampilan, mis. "APD tidak lengkap"
    is_violation: bool
    violation_type: str | None = None   # terisi = subjek ini dicatat ke detection_logs
    apd_class: str | None = None
    details: dict[str, Any] = field(default_factory=dict)  # ruang untuk mapping per-item nanti
    color: tuple[int, int, int] | None = None  # warna kotak (BGR); None = merah/hijau sesuai is_violation

    def to_dict(self) -> dict[str, Any]:
        return {
            "condition": self.condition,
            "label": self.label,
            "is_violation": self.is_violation,
            "violation_type": self.violation_type,
            **self.detection.to_dict(),
            **({"details": self.details} if self.details else {}),
        }


@dataclass(frozen=True)
class MappingOutput:
    subjects: list[MappedSubject]
    unmapped: list[Detection]   # kelas yang tidak dikenal mapping (diabaikan)
    status: str                 # status ringkas satu frame


@dataclass
class FramePacket:
    """Frame dari capture yang menunggu di-inference."""
    source_id: str              # camera_id (atau id video untuk pemrosesan offline)
    frame: np.ndarray
    timestamp: float            # epoch detik saat frame ditangkap


@dataclass
class FrameResult:
    source_id: str
    timestamp: float
    frame: np.ndarray
    mapping: MappingOutput
    inference_ms: float

    @property
    def status(self) -> str:
        return self.mapping.status

    @property
    def subjects(self) -> list[MappedSubject]:
        return self.mapping.subjects

    @property
    def has_violation(self) -> bool:
        return any(s.is_violation for s in self.mapping.subjects)

    def counts(self) -> dict[str, int]:
        out: dict[str, int] = {}
        for s in self.mapping.subjects:
            out[s.condition] = out.get(s.condition, 0) + 1
        return out

    def summary(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "has_violation": self.has_violation,
            "counts": self.counts(),
            "subjects": [s.to_dict() for s in self.mapping.subjects],
            "unmapped": [d.to_dict() for d in self.mapping.unmapped],
            "inference_ms": round(self.inference_ms, 1),
            "captured_at": datetime.fromtimestamp(self.timestamp, tz=timezone.utc).isoformat(),
        }


@dataclass
class ModelRef:
    """Identitas model untuk baris ai_models."""
    name: str
    version: str
    weights_path: str


@dataclass
class ViolationEvent:
    """Event (pelanggaran atau patuh) yang lolos debounce + cooldown dan siap dicatat."""
    camera_id: str
    profile: str
    model: ModelRef
    violation_type: str
    apd_class: str
    confidence: float
    timestamp: float
    frame: np.ndarray
    subjects: list[MappedSubject]
    is_violation: bool = True      # false = event patuh (ikut dihitung di rangkuman)
    label: str | None = None       # teks tampilan, mis. "Tanpa Helm"
    save_snapshot: bool = True     # snapshot hanya disimpan untuk pelanggaran
    log_to_db: bool = True
