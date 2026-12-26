"""Writable runtime storage independent of the installed package directory."""
import os
from pathlib import Path


def runtime_directory():
    configured = os.getenv("ARTEMIS_DATA_DIR")
    if configured:
        result = Path(configured).expanduser().resolve()
    else:
        source_root = Path(__file__).resolve().parents[2]
        if (source_root / "pyproject.toml").is_file():
            result = source_root
        else:
            base = os.getenv("LOCALAPPDATA") or os.getenv("XDG_DATA_HOME")
            result = (Path(base) if base else Path.home() / ".local" / "share") / "artemis"
    result.mkdir(parents=True, exist_ok=True)
    return result
