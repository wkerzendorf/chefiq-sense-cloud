import json
import os
from pathlib import Path

CONFIG_PATH = Path(
    os.environ.get(
        "CHEFIQ_CONFIG",
        str(Path.home() / ".config" / "chefiq_cloud" / "config.json"),
    )
)


def load_config() -> dict:
    """Read account settings and the refresh token outside the package."""
    return json.loads(CONFIG_PATH.read_text(encoding="utf-8"))


def save_refresh_token(refresh_token: str) -> None:
    """Atomically update the local refresh token after Firebase rotates it."""
    config = load_config()
    config["refresh_token"] = refresh_token
    temporary = CONFIG_PATH.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(config, indent=2) + "\n", encoding="utf-8")
    temporary.chmod(0o600)
    temporary.replace(CONFIG_PATH)
