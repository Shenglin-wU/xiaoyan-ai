"""Application settings (no secrets — secrets live only in the keystore)."""

from __future__ import annotations

from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from app import paths


@dataclass(frozen=True)
class Settings:
    app_name: str = "小言 AI"
    app_name_en: str = "Xiaoyan AI"
    version: str = "0.6.0-slice4"
    data_dir: Path = field(default_factory=lambda: paths.DATA_ROOT)
    host: str = "127.0.0.1"
    port: int = 8800


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
