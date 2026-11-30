import json
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CONFIG_PATH = ROOT / "config.toml"
CALIBRATION_PATH = ROOT / "calibration.json"
SNAPSHOT_DIR = ROOT / "snapshots"


def load_config(path: Path = CONFIG_PATH) -> dict:
    with open(path, "rb") as f:
        return tomllib.load(f)


def load_calibration(path: Path = CALIBRATION_PATH) -> dict:
    if not path.exists():
        raise SystemExit(f"No calibration at {path}.\nRun:  python -m aoe2bot calibrate")
    return json.loads(path.read_text())


def save_calibration(data: dict, path: Path = CALIBRATION_PATH) -> None:
    path.write_text(json.dumps(data, indent=2))
