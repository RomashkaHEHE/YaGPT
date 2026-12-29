"""Read nonsecret settings with environment overrides."""
import os
from pathlib import Path


def setting(name, default=None):
    if os.getenv(name):
        return os.environ[name]
    path = Path(__file__).with_name(".env")
    if path.exists():
        for line in path.read_text(encoding="utf-8-sig").splitlines():
            key, _, val = line.partition("=")
            if key.strip() == name and val.strip():
                return val.strip()
    if default is not None:
        return default
    raise RuntimeError(f"Configure {name} in .env")
