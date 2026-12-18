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
    fake_sonic: bool = False        # TALEFORGE_FAKE_SONIC=1: FakeSonicForge instead of the Host route (says so on screen)
    fake_delay_ms: int = 0          # pause per fake batch, so progress / stop / resume can be watched
    narrator_voice_id: str = ""     # default narrator voice when the user has not chosen one
    host_url: str = ""              # ControlDeck origin (CONTROL_DECK_BASE_URL, set by the Host for a feature service)

    @property
    def db_path(self) -> Path:
        return self.data_dir / "taleforge.sqlite3"

    @property
    def works_dir(self) -> Path:
        return self.data_dir / "works"


def default_data_dir() -> Path:
    base = os.environ.get("TALEFORGE_DATA_DIR") or os.environ.get("CONTROL_DECK_FEATURE_DATA_DIR")
    if base:
        return Path(base)
    return Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share")) / "taleforge"


def load() -> Settings:
    env = os.environ
    return Settings(data_dir=default_data_dir(),
                    fake_sonic=env.get("TALEFORGE_FAKE_SONIC") == "1",
                    fake_delay_ms=max(0, min(int(env.get("TALEFORGE_FAKE_DELAY_MS") or 0), 10000)),
                    narrator_voice_id=env.get("TALEFORGE_NARRATOR_VOICE", ""),
                    host_url=env.get("TALEFORGE_HOST_URL") or env.get("CONTROL_DECK_BASE_URL", ""))


def port() -> int:
    """TALEFORGE_PORT lets an isolated check run beside the resident service (loopback only)."""
    return int(os.environ.get("TALEFORGE_PORT") or PORT)
