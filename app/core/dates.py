"""Batas hari sesuai zona waktu lokasi (settings.timezone), dikonversi ke UTC untuk query DB."""
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from app.core.config import settings


def local_tz() -> ZoneInfo:
    return ZoneInfo(settings.timezone)


def today() -> date:
    return datetime.now(local_tz()).date()


def day_start_utc(day: date) -> datetime:
    """Jam 00:00 waktu lokal pada `day`, dalam UTC."""
    return datetime.combine(day, time.min, tzinfo=local_tz()).astimezone(timezone.utc)


def day_end_utc(day: date) -> datetime:
    """Jam 00:00 waktu lokal hari BERIKUTNYA, dalam UTC (batas atas eksklusif)."""
    return day_start_utc(day + timedelta(days=1))
