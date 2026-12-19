"""إعدادات الخدمة من متغيرات البيئة — كل الحدود قابلة للضبط دون تغيير الكود."""
from __future__ import annotations

import os
import tempfile
from dataclasses import dataclass
from pathlib import Path


def _int_env(name: str, default: int) -> int:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        return default
    return value if value > 0 else default


def _bool_env(name: str, default: bool = False) -> bool:
    raw = os.environ.get(name, "").strip().lower()
    if not raw:
        return default
    return raw in ("1", "true", "yes", "on")


@dataclass(frozen=True)
class Settings:
    # حدود الحجم والمدة
    max_file_bytes: int = _int_env("MAX_FILE_MB", 200) * 1024 * 1024
    max_duration_seconds: int = _int_env("MAX_DURATION_MINUTES", 30) * 60
    job_timeout_seconds: int = _int_env("JOB_TIMEOUT_SECONDS", 600)
    # التزامن وقائمة الانتظار
    max_concurrent_jobs: int = _int_env("MAX_CONCURRENT_JOBS", 2)
    max_queued_jobs: int = _int_env("MAX_QUEUED_JOBS", 5)
    # حد المعدل لكل IP (نافذة منزلقة ساعة واحدة)
    rate_limit_jobs_per_hour: int = _int_env("RATE_LIMIT_JOBS_PER_HOUR", 10)
    rate_limit_previews_per_hour: int = _int_env("RATE_LIMIT_PREVIEWS_PER_HOUR", 30)
    # عمر الملف الجاهز قبل حذفه تلقائياً إن لم يُسلَّم
    file_ttl_seconds: int = _int_env("FILE_TTL_SECONDS", 900)
    # تفعيله فقط خلف بروكسي موثوق (Render) لقراءة X-Forwarded-For
    trust_proxy: bool = _bool_env("TRUST_PROXY", False)
    # تطوير فقط: بعض بيئات البروكسي تحلّ DNS إلى نطاق وهمي 198.18.0.0/15.
    # اتركه معطّلاً في الإنتاج (Render) حتى يبقى رفض العناوين المحجوزة صارماً.
    ssrf_allow_fake_dns: bool = _bool_env("SSRF_ALLOW_FAKE_DNS", False)
    # مسار ffmpeg صريح (اختياري)؛ بدونه: ffmpeg النظام ثم imageio-ffmpeg
    ffmpeg_path: str = os.environ.get("FFMPEG_PATH", "").strip()
    # مجلد الملفات المؤقتة (يُحذف محتواه تلقائياً، لا تخزين دائم)
    tmp_dir: Path = Path(
        os.environ.get("TMP_DIR", "").strip()
        or Path(tempfile.gettempdir()) / "nazzilha-web"
    )


SETTINGS = Settings()
