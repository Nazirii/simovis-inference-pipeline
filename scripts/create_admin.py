"""Buat akun Super Admin pertama (atau reset password-nya kalau username sudah ada).

Contoh:
    python scripts/create_admin.py --username admin --name "Super Admin"
    python scripts/create_admin.py --username admin --password rahasia123
Kalau --password tidak diisi, password ditanyakan di terminal.
"""
from __future__ import annotations

import argparse
import getpass
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.database import SessionLocal  # noqa: E402
from app.core.security import hash_password  # noqa: E402
from app.models import ai_model, camera, detection_log, environment  # noqa: E402,F401  (daftarkan semua tabel)
from app.models.user import User  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--username", default="admin")
    ap.add_argument("--name", default="Super Admin")
    ap.add_argument("--password", help="minimal 6 karakter (kalau kosong, ditanya di terminal)")
    args = ap.parse_args()

    password = args.password or getpass.getpass("Password: ")
    if len(password) < 6:
        ap.error("password minimal 6 karakter")

    with SessionLocal() as db:
        user = db.query(User).filter(User.username == args.username).first()
        if user is None:
            db.add(User(name=args.name, username=args.username, role="super_admin",
                        password_hash=hash_password(password)))
            print(f"Super Admin '{args.username}' dibuat.")
        else:
            user.password_hash = hash_password(password)
            user.role = "super_admin"
            user.status = "active"
            print(f"User '{args.username}' sudah ada: password di-reset dan dijadikan Super Admin.")
        db.commit()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
