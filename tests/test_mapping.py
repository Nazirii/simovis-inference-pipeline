import pytest

from app.pipeline.mapping import MappingConfigError, build_mapper, normalize_label
from app.pipeline.types import NO_SUBJECT, Detection

from tests.helpers import TWO_CONDITION_MAPPING

BASE = TWO_CONDITION_MAPPING


def det(name, conf=0.9, cls=0):
    return Detection(cls, name, conf, (0, 0, 10, 10))


def test_normalize_label():
    assert normalize_label("Tidak Lengkap") == "tidak_lengkap"
    assert normalize_label(" tidak-lengkap ") == "tidak_lengkap"
    assert normalize_label("NO_HELMET") == "no_helmet"


def test_maps_classes_case_insensitive_and_sets_status():
    m = build_mapper(BASE)
    out = m.map([det("lengkap"), det("TIDAK_LENGKAP", 0.8, 1)])
    assert [s.condition for s in out.subjects] == ["lengkap", "tidak_lengkap"]
    assert out.status == "tidak_lengkap"          # satu melanggar -> frame melanggar
    violation = out.subjects[1]
    assert violation.is_violation and violation.violation_type == "APD_TIDAK_LENGKAP"
    assert violation.apd_class == "Kelengkapan APD"


def test_status_compliant_and_no_subject():
    m = build_mapper(BASE)
    assert m.map([det("lengkap"), det("lengkap")]).status == "lengkap"
    assert m.map([]).status == NO_SUBJECT


def test_ignored_and_unmapped_classes():
    m = build_mapper(BASE)
    out = m.map([det("person"), det("helm")])
    assert out.subjects == []
    assert [d.class_name for d in out.unmapped] == ["helm"]   # person sengaja diabaikan
    assert out.status == NO_SUBJECT


def test_min_confidence_per_condition():
    cfg = {**BASE, "conditions": {**BASE["conditions"]}}
    cfg["conditions"]["tidak_lengkap"] = {**BASE["conditions"]["tidak_lengkap"], "min_confidence": 0.7}
    m = build_mapper(cfg)
    assert m.map([det("tidak_lengkap", 0.65)]).subjects == []
    assert len(m.map([det("tidak_lengkap", 0.75)]).subjects) == 1


def test_default_violation_type_and_apd_class():
    cfg = {
        "type": "two_condition",
        "conditions": {"ok": {"label": "Aman", "violation": False},
                       "kurang": {"label": "APD kurang", "violation": True}},
        "classes": {"ok": "ok", "kurang": "kurang"},
    }
    s = build_mapper(cfg).map([det("kurang")]).subjects[0]
    assert s.violation_type == "KURANG"
    assert s.apd_class == "APD kurang"


@pytest.mark.parametrize("patch, message", [
    ({"conditions": {"a": {"label": "A", "violation": False}}}, "tepat 2 kondisi"),
    ({"conditions": {"a": {"label": "A", "violation": True}, "b": {"label": "B", "violation": True}}},
     "tepat 1 kondisi"),
    ({"classes": {"lengkap": "hilang"}}, "tidak ada"),
    ({"classes": {"person": None}}, "minimal satu kelas"),
    ({"classes": {"Lengkap": "lengkap", "lengkap": "lengkap"}}, "dua kali"),
])
def test_invalid_config(patch, message):
    with pytest.raises(MappingConfigError, match=message):
        build_mapper({**BASE, **patch})


def test_unknown_mapping_type():
    with pytest.raises(MappingConfigError, match="belum didukung"):
        build_mapper({"type": "items"})


def test_check_model_classes():
    m = build_mapper(BASE)
    warnings = m.check_model_classes(["lengkap", "tidak lengkap", "helmet"])
    assert any("helmet" in w for w in warnings)
    with pytest.raises(MappingConfigError, match="tidak ada satu pun"):
        m.check_model_classes(["helmet", "vest"])


def test_passthrough_keeps_yolo_names_and_logs_everything():
    m = build_mapper({"type": "passthrough"})
    out = m.map([det("person", 0.9, 0), det("NO-Hardhat", 0.7, 8)])
    assert [s.label for s in out.subjects] == ["person", "NO-Hardhat"]       # nama asli model
    assert [s.violation_type for s in out.subjects] == ["person", "NO-Hardhat"]
    assert all(s.apd_class == "Deteksi YOLO" and not s.is_violation for s in out.subjects)
    assert out.status == "terdeteksi" and out.unmapped == []
    assert m.map([]).status == NO_SUBJECT
    assert m.check_model_classes(["apa", "saja"]) == []                     # semua kelas diterima


def test_passthrough_rejects_unknown_fields():
    with pytest.raises(MappingConfigError):
        build_mapper({"type": "passthrough", "classes": {"a": "b"}})


PER_CLASS = {
    "type": "per_class",
    "classes": {
        "NO-Hardhat": {"label": "Tanpa Helm", "violation": True, "apd_class": "Helm"},
        "Person": {"label": "Pekerja", "violation": False},
        "NO-Gloves": {"label": "Tanpa Sarung Tangan", "violation": True, "min_confidence": 0.5},
    },
}


def test_per_class_labels_each_class():
    m = build_mapper(PER_CLASS)
    out = m.map([det("Person"), det("NO-Hardhat", 0.7, 8), det("NO-Gloves", 0.4, 6), det("Ladder")])
    assert [(s.label, s.is_violation, s.violation_type) for s in out.subjects] == [
        ("Pekerja", False, "PERSON"), ("Tanpa Helm", True, "NO_HARDHAT")]   # NO-Gloves di bawah ambang
    assert out.subjects[0].apd_class == "Pekerja" and out.subjects[1].apd_class == "Helm"
    assert out.status == "melanggar" and [d.class_name for d in out.unmapped] == ["Ladder"]
    assert m.map([det("Person")]).status == "patuh"
    assert any("NO-Hardhat".lower().replace("-", "_") in w for w in m.check_model_classes(["Person", "NO-Gloves"]))
    with pytest.raises(MappingConfigError, match="tidak ada satu pun"):
        m.check_model_classes(["car"])


def test_passthrough_violation_flag():
    out = build_mapper({"type": "passthrough", "violation": True}).map([det("person")])
    assert out.subjects[0].is_violation and out.subjects[0].violation_type == "person"


def test_two_condition_logs_both_conditions():
    out = build_mapper(BASE).map([det("lengkap"), det("tidak_lengkap")])
    assert [(s.violation_type, s.is_violation) for s in out.subjects] == [("LENGKAP", False), ("APD_TIDAK_LENGKAP", True)]
