"""Small JSON files in which several stores each keep an entry (robots.txt texts, exchange rates). The hourly run reads
stores at the same time, so an entry is added under a lock to the file as it is then, not to a copy read minutes ago."""
import json
import threading
from pathlib import Path

_LOCK = threading.Lock()


def read(path: Path) -> dict:
    with _LOCK:
        return json.loads(path.read_text()) if path.exists() else {}


def put(path: Path, key: str, value) -> None:
    with _LOCK:
        data = json.loads(path.read_text()) if path.exists() else {}
        data[key] = value
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, indent=1))
