"""saved mounting and s3 port preferences"""

import json
from dataclasses import asdict, dataclass
from pathlib import Path

SETTINGS_PATH = Path(__file__).resolve().parents[1] / "user_settings.json"
MOUNTS = (
    "+Z Up",
    "+Z Up (90°)",
    "+Z Up (270°)",
    "+Y Up (0°)",
    "+Y Up (90°)",
    "+Y Up (180°)",
    "+Y Up (270°)",
    "-Y Up",
)


@dataclass
class Preferences:
    sensor_mounting: str = "+Y Up (90°)"
    s3_port: str | None = None

    @classmethod
    def load(cls, path: Path):
        prefs = cls()
        try:
            data = json.loads(path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            return prefs
        if isinstance(data, dict):
            if data.get("sensor_mounting") in MOUNTS:
                prefs.sensor_mounting = data["sensor_mounting"]
            port = data.get("s3_port")
            if isinstance(port, str) and port.strip():
                prefs.s3_port = port.strip()
        return prefs

    def save(self, path: Path):
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(
            json.dumps(asdict(self), ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        tmp.replace(path)
