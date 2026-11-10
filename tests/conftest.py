from pathlib import Path

import pytest

from tests.helpers import PROFILE_YAML


@pytest.fixture
def profiles_dir(tmp_path: Path):
    """Tulis file profil dua kondisi ke folder sementara, return folder-nya."""
    def _write(name="lab", locations='["Lab"]', min_consecutive=1, cooldown=0):
        d = tmp_path / "profiles"
        d.mkdir(exist_ok=True)
        (d / f"{name}.yaml").write_text(PROFILE_YAML.format(
            name=name, locations=locations, min_consecutive=min_consecutive, cooldown=cooldown))
        return d
    return _write
