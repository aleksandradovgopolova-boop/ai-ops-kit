def filter_region(items, region):
    return [item for item in items if item.get("region") == region]
