from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any

import yaml

ENV_PATTERN = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(?::-([^}]*))?\}")
HANDLE_RE = re.compile(r"@([A-Za-z0-9_]{1,15})")
BARE_HANDLE_RE = re.compile(r"^[A-Za-z0-9_]{1,15}$")


def load_dotenv_if_present(dotenv_path: Path) -> None:
    if not dotenv_path.is_file():
        return
    for raw_line in dotenv_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"'):
            val = val[1:-1]
        if key:
            os.environ.setdefault(key, val)


def _expand_str(text: str) -> str:
    def _repl(match: re.Match) -> str:
        var_name = match.group(1)
        default_val = match.group(2) if match.group(2) is not None else ""
        env_val = os.environ.get(var_name)
        if env_val is None or env_val == "":
            return default_val
        return env_val

    return ENV_PATTERN.sub(_repl, text)


def expand_env_vars(obj: Any) -> Any:
    if isinstance(obj, str):
        return _expand_str(obj)
    if isinstance(obj, list):
        return [expand_env_vars(item) for item in obj]
    if isinstance(obj, dict):
        return {k: expand_env_vars(v) for k, v in obj.items()}
    return obj


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    merged = dict(base)
    for k, v in override.items():
        if isinstance(v, dict) and isinstance(merged.get(k), dict):
            merged[k] = _deep_merge(merged[k], v)
        else:
            merged[k] = v
    return merged


def load_config(config_path: Path) -> dict[str, Any]:
    project_root = config_path.resolve().parent.parent
    load_dotenv_if_present(project_root / ".env")
    load_dotenv_if_present(project_root / ".env.local")

    raw_cfg = yaml.safe_load(config_path.read_text(encoding="utf-8")) or {}
    local_override = config_path.parent / "config.local.yaml"
    if local_override.is_file():
        local_cfg = yaml.safe_load(local_override.read_text(encoding="utf-8")) or {}
        if isinstance(local_cfg, dict):
            raw_cfg = _deep_merge(raw_cfg, local_cfg)

    cfg = expand_env_vars(raw_cfg)
    cfg["_project_root"] = str(project_root)
    return cfg


def load_handles(handles_path: Path) -> list[str]:
    if not handles_path.is_file():
        raise FileNotFoundError(f"Handles file not found: {handles_path}")
    seen: set[str] = set()
    handles: list[str] = []
    for raw_line in handles_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        candidate = ""
        if "\t" in line:
            for col in line.split("\t"):
                m = HANDLE_RE.search(col.strip())
                if m:
                    candidate = m.group(1)
                    break
        else:
            token = line.split()[0].lstrip("@")
            if BARE_HANDLE_RE.match(token):
                candidate = token
        if candidate and candidate.lower() not in seen:
            seen.add(candidate.lower())
            handles.append(candidate)
    return handles
