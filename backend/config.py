from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from dotenv import load_dotenv

ROOT_DIR = Path(__file__).resolve().parent.parent
BACKEND_DIR = Path(__file__).resolve().parent

load_dotenv(ROOT_DIR / ".env")
load_dotenv(ROOT_DIR / ".env.local", override=True)


@dataclass(frozen=True)
class Settings:
    gemini_api_key: str = field(default_factory=lambda: os.getenv("GEMINI_API_KEY", "").strip())
    gemini_live_model: str = field(
        default_factory=lambda: os.getenv("GEMINI_LIVE_MODEL", "gemini-3.8-live").strip()
    )
    gemini_live_fallbacks: tuple[str, ...] = (
        "gemini-3.8-live",
        "gemini-2.5-flash-native-audio-preview-12-2025",
        "gemini-2.5-flash-native-audio-preview-09-2025",
        "gemini-live-2.5-flash-preview",
        "gemini-2.0-flash-live-001",
    )
    gemini_embedding_model: str = field(
        default_factory=lambda: os.getenv("GEMINI_EMBEDDING_MODEL", "gemini-embedding-2").strip()
    )
    gemini_embedding_fallbacks: tuple[str, ...] = (
        "gemini-embedding-2",
        "gemini-embedding-exp-03-07",
        "text-embedding-004",
        "gemini-embedding-001",
    )
    embedding_dimensions: int = 768
    database_url: str = field(default_factory=lambda: os.getenv("DATABASE_URL", "").strip())
    sqlite_path: Path = field(default_factory=lambda: BACKEND_DIR / "data" / "coldchain.db")
    gcs_bucket_name: str = field(default_factory=lambda: os.getenv("GCS_BUCKET_NAME", "").strip())
    evidence_dir: Path = field(default_factory=lambda: BACKEND_DIR / "evidence")
    frontend_dist_dir: Path = field(default_factory=lambda: ROOT_DIR / "frontend" / "dist")
    port: int = field(default_factory=lambda: int(os.getenv("PORT", "8080")))
    usd_to_inr: float = 84.5

    def ordered_live_models(self) -> list[str]:
        seen: list[str] = []
        for candidate in (self.gemini_live_model, *self.gemini_live_fallbacks):
            if candidate and candidate not in seen:
                seen.append(candidate)
        return seen

    def ordered_embedding_models(self) -> list[str]:
        seen: list[str] = []
        for candidate in (self.gemini_embedding_model, *self.gemini_embedding_fallbacks):
            if candidate and candidate not in seen:
                seen.append(candidate)
        return seen


def get_settings() -> Settings:
    settings = Settings()
    settings.evidence_dir.mkdir(parents=True, exist_ok=True)
    settings.sqlite_path.parent.mkdir(parents=True, exist_ok=True)
    return settings
