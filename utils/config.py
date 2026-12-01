"""Carrega config.yaml + .env.

Uso:
    from utils.config import get_config, ROOT
    cfg = get_config()
    cfg["paths"]["corpus_dir"]      # Path absoluto
    cfg["drs"]["api_key"]           # vindo do .env
"""
from __future__ import annotations

import os
import re
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
_VAR = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(?::-(.*?))?\}")


def _expand(value: Any) -> Any:
    """Expande ${VAR} e ${VAR:-default} recursivamente."""
    if isinstance(value, str):
        return _VAR.sub(lambda m: os.environ.get(m.group(1)) or (m.group(2) or ""), value)
    if isinstance(value, dict):
        return {k: _expand(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_expand(v) for v in value]
    return value


def load_config(path: str | Path | None = None, env_file: str | Path | None = None) -> dict:
    load_dotenv(Path(env_file) if env_file else ROOT / ".env", override=False)
    cfg_path = Path(path) if path else ROOT / "config.yaml"
    with open(cfg_path, encoding="utf-8") as f:
        cfg = _expand(yaml.safe_load(f))
    cfg["paths"] = {k: (ROOT / v).resolve() for k, v in cfg.get("paths", {}).items()}
    return cfg


@lru_cache(maxsize=1)
def get_config() -> dict:
    return load_config()


def require(cfg: dict, dotted: str) -> str:
    """Retorna cfg['a']['b'] e falha com mensagem clara se vazio (ex.: key ausente no .env)."""
    node: Any = cfg
    for part in dotted.split("."):
        node = node[part]
    if node in (None, ""):
        raise RuntimeError(f"Config '{dotted}' vazia - preencha no .env")
    return node
