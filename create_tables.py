"""
Jalankan sekali buat bikin semua tabel di database sesuai model.
    python create_tables.py           # bikin tabel yang belum ada
    python create_tables.py --reset   # HAPUS semua tabel (data ikut hilang) lalu bikin ulang

create_all tidak mengubah tabel yang sudah ada. Jadi kalau schema di app/models berubah
(kolom baru dsb.), pakai --reset. Kalau project udah jalan lama dan datanya perlu
dipertahankan, sebaiknya migrasi ke Alembic biar ada history migration.
"""
import sys

from app.core.database import Base, engine

# import semua model biar ke-register ke Base.metadata
from app.models import user, environment, camera, ai_model, detection_log  # noqa: F401

if __name__ == "__main__":
    if "--reset" in sys.argv:
        print("Menghapus semua tabel lama (data ikut hilang)...")
        Base.metadata.drop_all(bind=engine)
    print("Membuat tabel...")
    Base.metadata.create_all(bind=engine)
    print("Selesai. Tabel yang dibuat:")
    for table in Base.metadata.tables:
        print(f"  - {table}")
