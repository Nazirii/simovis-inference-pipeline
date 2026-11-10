"""Profil pipeline: satu file YAML = satu model + mapping + aturan event.

Kamera memilih profil lewat nama LOKASI-nya (tabel locations).
Profil dengan locations: ["*"] jadi cadangan untuk lokasi yang tidak
punya profil sendiri.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.core.config import BASE_DIR, resolve_path
from app.pipeline.mapping import BaseMapper, MappingConfigError, build_mapper, normalize_label
from app.pipeline.types import ModelRef

log = logging.getLogger(__name__)

WILDCARD = "*"


class ModelSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    version: str = "v1"
    backend: str = "ultralytics"
    weights_path: str               # relatif ke root repo, atau path absolut
    conf: float = Field(default=0.5, ge=0, le=1)
    iou: float = Field(default=0.45, ge=0, le=1)
    imgsz: int = Field(default=640, ge=32)
    device: str | None = None       # None = otomatis, "cpu", "0", "cuda:0"


class EventSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    min_consecutive: int = Field(default=3, ge=1)       # muncul di N frame inference berturut-turut
    cooldown_seconds: float = Field(default=10.0, ge=0)  # jeda antar log, per kamera per jenis pelanggaran
    save_snapshot: bool = True
    log_to_db: bool = True


class ProfileSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    locations: list[str] = Field(default_factory=lambda: [WILDCARD])
    model: ModelSpec
    mapping: dict[str, Any]          # divalidasi oleh mapper sesuai mapping.type
    events: EventSpec = Field(default_factory=EventSpec)


@dataclass
class Profile:
    spec: ProfileSpec
    mapper: BaseMapper
    source: Path

    @property
    def name(self) -> str:
        return self.spec.name

    @property
    def weights_path(self) -> Path:
        return resolve_path(self.spec.model.weights_path)

    @property
    def model_ref(self) -> ModelRef:
        return ModelRef(self.spec.model.name, self.spec.model.version, self.spec.model.weights_path)

    def matches(self, location: str | None) -> bool:
        if location is None:
            return False
        name = normalize_label(location)
        return any(loc != WILDCARD and normalize_label(loc) == name for loc in self.spec.locations)

    @property
    def is_fallback(self) -> bool:
        return WILDCARD in self.spec.locations

    def describe(self) -> dict[str, Any]:
        try:
            source = str(self.source.relative_to(BASE_DIR))
        except ValueError:
            source = str(self.source)
        return {
            "name": self.name,
            "file": source,
            "locations": self.spec.locations,
            "model": self.spec.model.model_dump(),
            "mapping": self.mapper.describe(),
            "events": self.spec.events.model_dump(),
        }


def load_profile(path: Path) -> Profile:
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise ValueError(f"{path.name}: YAML tidak valid: {exc}") from exc
    if not isinstance(data, dict):
        raise ValueError(f"{path.name}: isi file harus berupa object YAML")
    try:
        spec = ProfileSpec.model_validate(data)
    except ValidationError as exc:
        raise ValueError(f"{path.name}: profil tidak valid: {exc}") from exc
    try:
        mapper = build_mapper(spec.mapping)
    except MappingConfigError as exc:
        raise ValueError(f"{path.name}: {exc}") from exc
    return Profile(spec=spec, mapper=mapper, source=path)


def load_profiles(directory: Path) -> tuple[dict[str, Profile], list[str]]:
    """Muat semua *.yaml/*.yml. File yang rusak dicatat sebagai error, tidak menghentikan app."""
    profiles: dict[str, Profile] = {}
    errors: list[str] = []
    if not directory.is_dir():
        return profiles, [f"folder profil tidak ditemukan: {directory}"]
    for path in sorted(list(directory.glob("*.yaml")) + list(directory.glob("*.yml"))):
        try:
            profile = load_profile(path)
        except ValueError as exc:
            errors.append(str(exc))
            continue
        if profile.name in profiles:
            errors.append(f"{path.name}: nama profil '{profile.name}' sudah dipakai {profiles[profile.name].source.name}")
            continue
        profiles[profile.name] = profile
    return profiles, errors


def resolve_profile(profiles: dict[str, Profile], location: str | None) -> Profile | None:
    """Cari profil untuk lokasi kamera: yang cocok persis dulu, baru cadangan '*'."""
    exact = [p for p in profiles.values() if p.matches(location)]
    if len(exact) > 1:
        log.warning("lokasi '%s' cocok dengan >1 profil %s, dipakai '%s'",
                    location, [p.name for p in exact], exact[0].name)
    if exact:
        return exact[0]
    fallback = [p for p in profiles.values() if p.is_fallback]
    if len(fallback) > 1:
        log.warning("ada >1 profil cadangan '*' %s, dipakai '%s' (urutan nama file)",
                    [p.name for p in fallback], fallback[0].name)
    return fallback[0] if fallback else None
