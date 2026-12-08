"""Loads config.toml from the project root."""
from __future__ import annotations

import os
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"


def load(path: str | os.PathLike | None = None) -> dict:
    p = Path(path) if path else ROOT / "config.toml"
    if not p.exists():  # fresh clone from GitHub: config.toml is private (gitignored)
        p = ROOT / "config.example.toml"
    with open(p, "rb") as f:
        cfg = tomllib.load(f)
    # Secrets may come from the environment instead of the file.
    email = cfg.setdefault("email", {})
    email["password"] = os.environ.get("RENTBOT_SMTP_PASSWORD") or email.get("password", "")
    cloud = cfg.setdefault("cloud", {})
    cloud["service_key"] = os.environ.get("RENTBOT_SUPABASE_KEY") or cloud.get("service_key", "")
    DATA.mkdir(exist_ok=True)
    return cfg


def resolve(rel: str) -> Path:
    p = Path(rel)
    return p if p.is_absolute() else ROOT / p
