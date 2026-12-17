def continue_from(state):
    items = list(state.get("items") or [])
    items.append("continued")
    return {"revision": state.get("revision"), "items": items}
