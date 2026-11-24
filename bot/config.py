from __future__ import annotations

import os
from dataclasses import dataclass

from dotenv import load_dotenv

load_dotenv()


@dataclass(frozen=True)
class Config:
    telegram_bot_token: str
    telegram_chat_id: int
    radicale_url: str
    radicale_username: str
    radicale_password: str
    radicale_calendar_name: str
    radicale_tasks_calendar_name: str
    radicale_ssl_verify: bool | str
    db_path: str
    weekly_job_day: str
    weekly_job_time: str
    tz: str
    gemini_api_key: str | None
    gemini_model: str
    navidrome_url: str
    navidrome_username: str
    navidrome_password: str | None
    navidrome_library: str
    music_lookback_days: int
    music_job_time: str
    music_preview_playlist: str

    @classmethod
    def from_env(cls) -> "Config":
        def require(name: str) -> str:
            value = os.environ.get(name)
            if not value:
                raise RuntimeError(f"Falta la variable de entorno obligatoria: {name}")
            return value

        def parse_ssl_verify(value: str) -> bool | str:
            if value.strip().lower() in ("true", "1", "yes"):
                return True
            if value.strip().lower() in ("false", "0", "no"):
                return False
            return value  # ruta a un fichero de CA personalizado

        return cls(
            telegram_bot_token=require("TELEGRAM_BOT_TOKEN"),
            telegram_chat_id=int(require("TELEGRAM_CHAT_ID")),
            radicale_url=require("RADICALE_URL"),
            radicale_username=require("RADICALE_USERNAME"),
            radicale_password=require("RADICALE_PASSWORD"),
            radicale_calendar_name=os.environ.get("RADICALE_CALENDAR_NAME", "Turnos"),
            radicale_tasks_calendar_name=os.environ.get("RADICALE_TASKS_CALENDAR_NAME", "Tareas"),
            radicale_ssl_verify=parse_ssl_verify(os.environ.get("RADICALE_SSL_VERIFY", "true")),
            db_path=os.environ.get("DB_PATH", "data/comidas.db"),
            weekly_job_day=os.environ.get("WEEKLY_JOB_DAY", "SUN"),
            weekly_job_time=os.environ.get("WEEKLY_JOB_TIME", "20:00"),
            tz=os.environ.get("TZ", "Europe/Madrid"),
            gemini_api_key=os.environ.get("GEMINI_API_KEY") or None,
            gemini_model=os.environ.get("GEMINI_MODEL", "gemini-2.0-flash"),
            navidrome_url=os.environ.get("NAVIDROME_URL", "http://192.168.1.133:4533"),
            navidrome_username=os.environ.get("NAVIDROME_USERNAME", "music"),
            navidrome_password=os.environ.get("NAVIDROME_PASSWORD") or None,
            navidrome_library=os.environ.get("NAVIDROME_LIBRARY", "temp"),
            music_lookback_days=int(os.environ.get("MUSIC_LOOKBACK_DAYS", "7")),
            music_job_time=os.environ.get("MUSIC_JOB_TIME", "21:00"),
            music_preview_playlist=os.environ.get("MUSIC_PREVIEW_PLAYLIST", "Novedades temp (prueba)"),
        )


config = Config.from_env()
