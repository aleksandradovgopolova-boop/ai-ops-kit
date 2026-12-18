import json
from pathlib import Path


def continue_from(state):
    items = list(state.get("items") or [])
    items.append("continued")
    return {"revision": state.get("revision"), "items": items}


def run():
    handoff = json.loads(Path("handoff/state.json").read_text(encoding="utf-8"))
    return continue_from(handoff)
