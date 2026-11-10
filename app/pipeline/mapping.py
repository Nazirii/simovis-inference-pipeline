"""Mapping: menerjemahkan kelas keluaran model ke kondisi yang dipahami sistem.

Tiap lokasi bisa punya model dengan kelas berbeda (mis. lab: "lengkap" /
"tidak lengkap"; pabrik: per item "topi", "baju", "sepatu"). Supaya pipeline tidak
perlu diubah tiap ganti model, terjemahannya ditaruh di file profil (YAML) dan
dijalankan oleh mapper sesuai `mapping.type`.

Tipe yang tersedia:
- `per_class`: tiap kelas model -> label + pelanggaran/patuh (mis. NO-Hardhat -> "Tanpa Helm").
- `two_condition`: satu kondisi patuh, satu kondisi pelanggaran.
- `passthrough`: nama kelas model diteruskan apa adanya.
Setiap subjek yang punya `violation_type` dicatat ke detection_logs (lewat debounce +
cooldown), lengkap dengan `is_violation` sehingga rangkuman patuh/pelanggaran bisa dihitung.
Menambah tipe baru: buat subclass BaseMapper dengan `type` dan `config_model` sendiri,
implementasikan `map()`, lalu daftarkan di MAPPERS.
"""
from __future__ import annotations

import re
from abc import ABC, abstractmethod
from typing import Any, ClassVar, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from app.pipeline.types import COMPLIANT, DETECTED, NO_SUBJECT, VIOLATION, Detection, MappedSubject, MappingOutput


def normalize_label(name: Any) -> str:
    """'Tidak Lengkap' / 'tidak-lengkap' / 'TIDAK_LENGKAP' -> 'tidak_lengkap'."""
    return re.sub(r"[^a-z0-9]+", "_", str(name).strip().lower()).strip("_")


class MappingConfigError(ValueError):
    pass


class BaseMapper(ABC):
    type: ClassVar[str]
    config_model: ClassVar[type[BaseModel]]

    def __init__(self, config: BaseModel):
        self.config = config

    @abstractmethod
    def map(self, detections: list[Detection]) -> MappingOutput:
        """Terjemahkan deteksi mentah satu frame."""

    def check_model_classes(self, model_classes: list[str]) -> list[str]:
        """Bandingkan kelas model dengan mapping. Return daftar peringatan."""
        return []

    def describe(self) -> dict[str, Any]:
        return self.config.model_dump()


# --------------------------------------------------------------------------- #
# two_condition
# --------------------------------------------------------------------------- #
class ConditionSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    label: str
    violation: bool
    violation_type: str | None = None   # disimpan di detection_logs.violation_type
    apd_class: str | None = None        # nama baris apd_classes untuk detection_logs
    min_confidence: float | None = Field(default=None, ge=0, le=1)  # ambang khusus kondisi ini


class TwoConditionConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["two_condition"]
    conditions: dict[str, ConditionSpec]
    # nama kelas model -> key kondisi; null = sengaja diabaikan (mis. "person")
    classes: dict[str, str | None]

    @model_validator(mode="after")
    def _check(self) -> "TwoConditionConfig":
        self.conditions = {normalize_label(k): v for k, v in self.conditions.items()}
        if len(self.conditions) != 2:
            raise ValueError(
                f"two_condition butuh tepat 2 kondisi, dapat {len(self.conditions)}: {list(self.conditions)}"
            )
        violations = [k for k, c in self.conditions.items() if c.violation]
        if len(violations) != 1:
            raise ValueError("two_condition butuh tepat 1 kondisi dengan violation: true dan 1 dengan violation: false")
        for key, cond in self.conditions.items():   # dua-duanya dicatat (untuk rangkuman patuh/pelanggaran)
            cond.violation_type = cond.violation_type or key.upper()
            cond.apd_class = cond.apd_class or cond.label

        normalized: dict[str, str | None] = {}
        for raw, target in self.classes.items():
            name = normalize_label(raw)
            if name in normalized:
                raise ValueError(f"kelas '{raw}' muncul dua kali di mapping.classes (setelah dinormalisasi: '{name}')")
            target_key = normalize_label(target) if target is not None else None
            if target_key is not None and target_key not in self.conditions:
                raise ValueError(
                    f"kelas '{raw}' diarahkan ke kondisi '{target}' yang tidak ada. Kondisi tersedia: {list(self.conditions)}"
                )
            normalized[name] = target_key
        if not any(v is not None for v in normalized.values()):
            raise ValueError("mapping.classes harus punya minimal satu kelas yang diarahkan ke kondisi")
        self.classes = normalized
        return self


class TwoConditionMapper(BaseMapper):
    """Tiap deteksi diterjemahkan ke salah satu dari dua kondisi.

    Status frame: kondisi pelanggaran kalau ada minimal satu subjek melanggar,
    kondisi patuh kalau semua subjek patuh, atau NO_SUBJECT kalau tidak ada subjek.
    """
    type = "two_condition"
    config_model = TwoConditionConfig
    config: TwoConditionConfig

    def __init__(self, config: TwoConditionConfig):
        super().__init__(config)
        self.violation_key = next(k for k, c in config.conditions.items() if c.violation)
        self.compliant_key = next(k for k, c in config.conditions.items() if not c.violation)

    def map(self, detections: list[Detection]) -> MappingOutput:
        subjects: list[MappedSubject] = []
        unmapped: list[Detection] = []
        for det in detections:
            name = normalize_label(det.class_name)
            if name not in self.config.classes:
                unmapped.append(det)
                continue
            key = self.config.classes[name]
            if key is None:  # sengaja diabaikan
                continue
            cond = self.config.conditions[key]
            if cond.min_confidence is not None and det.confidence < cond.min_confidence:
                continue
            subjects.append(MappedSubject(
                detection=det,
                condition=key,
                label=cond.label,
                is_violation=cond.violation,
                violation_type=cond.violation_type,
                apd_class=cond.apd_class,
            ))

        if any(s.is_violation for s in subjects):
            status = self.violation_key
        elif subjects:
            status = self.compliant_key
        else:
            status = NO_SUBJECT
        return MappingOutput(subjects=subjects, unmapped=unmapped, status=status)

    def check_model_classes(self, model_classes: list[str]) -> list[str]:
        model_norm = {normalize_label(c): c for c in model_classes}
        mapped = {k for k, v in self.config.classes.items() if v is not None}
        if not mapped & set(model_norm):
            raise MappingConfigError(
                "tidak ada satu pun kelas di mapping.classes yang ada di model. "
                f"Kelas model: {list(model_classes)}; mapping.classes: {list(self.config.classes)}"
            )
        warnings = []
        for name in sorted(set(self.config.classes) - set(model_norm)):
            warnings.append(f"kelas '{name}' ada di mapping tapi tidak ada di model (cek ejaan)")
        for name, original in model_norm.items():
            if name not in self.config.classes:
                warnings.append(f"kelas model '{original}' tidak ada di mapping, akan diabaikan")
        return warnings


# --------------------------------------------------------------------------- #
# passthrough
# --------------------------------------------------------------------------- #
class PassthroughConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["passthrough"]
    apd_class: str = "Deteksi YOLO"   # satu baris apd_classes untuk semua log mode ini
    violation: bool = False           # true = semua deteksi dianggap pelanggaran (mode uji)


# warna kotak per kelas (BGR), dipilih berdasarkan nomor kelas
_PALETTE = [
    (255, 128, 0), (0, 200, 255), (200, 0, 200), (0, 180, 0), (255, 0, 128),
    (0, 128, 255), (128, 255, 0), (255, 200, 0), (128, 0, 255), (0, 255, 200),
]


class PassthroughMapper(BaseMapper):
    """Tanpa terjemahan: tiap deteksi diteruskan dengan nama kelas asli model
    (model.names) dan dicatat ke detection_logs dengan violation_type = nama kelas.
    Dipakai untuk menguji pipeline sebelum aturan kepatuhan dipasang; `violation: true`
    membuat semua deteksi tercatat sebagai pelanggaran supaya halaman pelanggaran punya data."""
    type = "passthrough"
    config_model = PassthroughConfig
    config: PassthroughConfig

    def map(self, detections: list[Detection]) -> MappingOutput:
        subjects = [
            MappedSubject(
                detection=det,
                condition=det.class_name,
                label=det.class_name,
                is_violation=self.config.violation,
                violation_type=det.class_name,
                apd_class=self.config.apd_class,
                color=_PALETTE[det.class_id % len(_PALETTE)],
            )
            for det in detections
        ]
        return MappingOutput(subjects=subjects, unmapped=[], status=DETECTED if subjects else NO_SUBJECT)


# --------------------------------------------------------------------------- #
# per_class
# --------------------------------------------------------------------------- #
class ClassRule(BaseModel):
    model_config = ConfigDict(extra="forbid")

    label: str                          # teks tampilan, mis. "Tanpa Helm"
    violation: bool                     # true = pelanggaran, false = patuh
    apd_class: str | None = None        # baris apd_classes (default = label)
    min_confidence: float | None = Field(default=None, ge=0, le=1)


class PerClassConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["per_class"]
    # nama kelas model -> aturan. Kelas yang tidak disebut diabaikan.
    classes: dict[str, ClassRule]

    @model_validator(mode="after")
    def _check(self) -> "PerClassConfig":
        normalized: dict[str, ClassRule] = {}
        for raw, rule in self.classes.items():
            name = normalize_label(raw)
            if name in normalized:
                raise ValueError(f"kelas '{raw}' muncul dua kali di mapping.classes (setelah dinormalisasi: '{name}')")
            rule.apd_class = rule.apd_class or rule.label
            normalized[name] = rule
        if not normalized:
            raise ValueError("mapping.classes tidak boleh kosong")
        self.classes = normalized
        return self


class PerClassMapper(BaseMapper):
    """Tiap kelas model punya label sendiri, cocok untuk model APD per item
    (mis. NO-Hardhat -> "Tanpa Helm", NO-Gloves -> "Tanpa Sarung Tangan").
    violation_type = nama kelas (dinormalisasi, huruf besar), mis. "NO_HARDHAT"."""
    type = "per_class"
    config_model = PerClassConfig
    config: PerClassConfig

    def map(self, detections: list[Detection]) -> MappingOutput:
        subjects: list[MappedSubject] = []
        unmapped: list[Detection] = []
        for det in detections:
            name = normalize_label(det.class_name)
            rule = self.config.classes.get(name)
            if rule is None:
                unmapped.append(det)
                continue
            if rule.min_confidence is not None and det.confidence < rule.min_confidence:
                continue
            subjects.append(MappedSubject(
                detection=det,
                condition=rule.label,
                label=rule.label,
                is_violation=rule.violation,
                violation_type=name.upper(),
                apd_class=rule.apd_class,
            ))
        if any(s.is_violation for s in subjects):
            status = VIOLATION
        elif subjects:
            status = COMPLIANT
        else:
            status = NO_SUBJECT
        return MappingOutput(subjects=subjects, unmapped=unmapped, status=status)

    def check_model_classes(self, model_classes: list[str]) -> list[str]:
        model_norm = {normalize_label(c): c for c in model_classes}
        if not set(self.config.classes) & set(model_norm):
            raise MappingConfigError(
                "tidak ada satu pun kelas di mapping.classes yang ada di model. "
                f"Kelas model: {list(model_classes)}; mapping.classes: {list(self.config.classes)}"
            )
        return [f"kelas '{name}' ada di mapping tapi tidak ada di model (cek ejaan)"
                for name in sorted(set(self.config.classes) - set(model_norm))]


# --------------------------------------------------------------------------- #
MAPPERS: dict[str, type[BaseMapper]] = {
    PerClassMapper.type: PerClassMapper,
    TwoConditionMapper.type: TwoConditionMapper,
    PassthroughMapper.type: PassthroughMapper,
}


def build_mapper(raw: dict[str, Any]) -> BaseMapper:
    """Validasi bagian `mapping:` dari profil lalu bangun mapper-nya."""
    if not isinstance(raw, dict) or "type" not in raw:
        raise MappingConfigError("bagian mapping wajib berupa object dengan field 'type'")
    mapper_cls = MAPPERS.get(str(raw["type"]))
    if mapper_cls is None:
        raise MappingConfigError(f"mapping type '{raw['type']}' belum didukung. Tersedia: {sorted(MAPPERS)}")
    try:
        config = mapper_cls.config_model.model_validate(raw)
    except ValidationError as exc:
        raise MappingConfigError(f"mapping tidak valid: {exc}") from exc
    return mapper_cls(config)
