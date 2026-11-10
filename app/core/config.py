from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

# root repo (folder yang berisi app/, configs/, models/)
BASE_DIR = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # SQLAlchemy 2.1 default-nya driver psycopg v3; yang terpasang psycopg2, jadi sebut eksplisit
    database_url: str = "postgresql+psycopg2://postgres:postgres@localhost:5432/apd_detection"

    # MinIO / object storage (dipakai nanti pas integrasi upload gambar pelanggaran)
    minio_endpoint: str = "localhost:9000"
    minio_access_key: str = "minioadmin"
    minio_secret_key: str = "minioadmin"
    minio_bucket: str = "apd-violations"

    # --- Pipeline inference ---
    pipeline_enabled: bool = True                      # false = kamera cuma capture, tanpa model
    pipeline_profiles_dir: str = "configs/profiles"    # relatif ke root repo
    pipeline_snapshot_dir: str = "data/snapshots"      # tempat simpan foto pelanggaran (lokal)
    upload_dir: str = "data/uploads"                   # tempat simpan video yang di-upload

    # --- Auth & API ---
    secret_key: str = "dev-secret-ganti-di-env-minimal-32-karakter"   # WAJIB diganti di .env kalau dipakai bersama
    access_token_expire_minutes: int = 720              # token login berlaku 12 jam
    cors_origins: str = "*"                             # asal FE yang boleh akses, dipisah koma
    timezone: str = "Asia/Jakarta"                      # untuk filter tanggal & rangkuman harian

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]


def resolve_path(path: str | Path) -> Path:
    """Path relatif dianggap relatif ke root repo, bukan ke folder tempat app dijalankan."""
    p = Path(path)
    return p if p.is_absolute() else BASE_DIR / p


settings = Settings()
