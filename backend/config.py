"""Runtime settings. The data directory is private to TaleForge (no shared DB/venv)."""
from dataclasses import dataclass
import os
from pathlib import Path

PORT = 9150  # provisional: confirm it is free and unreserved on the Host before release
HOST = "127.0.0.1"


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    owner: str = "local"  # single user for now; the Host-resolved actor replaces this

    @property
    def db_path(self) -> Path:
        return self.data_dir / "taleforge.sqlite3"

    @property
    def works_dir(self) -> Path:
        return self.data_dir / "works"


def default_data_dir() -> Path:
    base = os.environ.get("TALEFORGE_DATA_DIR")
    if base:
        return Path(base)
    return Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share")) / "taleforge"


def load() -> Settings:
    return Settings(data_dir=default_data_dir())
