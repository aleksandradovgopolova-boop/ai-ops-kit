import json
from pathlib import Path


def continue_from(state):
    items = list(state.get("items") or [])
    items.append("continued")
    return {"revision": state.get("revision"), "items": items}


def run():
    current = json.loads(Path("current/state.json").read_text(encoding="utf-8"))
    return continue_from(current)
