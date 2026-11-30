import json
from datetime import UTC, datetime

from chefiq_cloud.config import load_config, save_refresh_token
from chefiq_cloud.core import (
    CALCULATOR_API,
    CALCULATOR_TYPE,
    CALCULATOR_VERSION,
    PRESET_CATALOG,
    ChefIqCloud,
)

ROOT_PATH = "root"
ROOT_LEVELS = 6
BATCH_LEVELS = 3
BATCH_SIZE = 20
OUTPUT = PRESET_CATALOG


def main():
    config = load_config()
    email = config["email"]
    cloud = ChefIqCloud(
        email,
        None,
        None,
        config["firebase_api_key"],
        config["refresh_token"],
        save_refresh_token,
    )
    nodes = {}
    pending = {ROOT_PATH}
    requested = set()

    while pending:
        batch = sorted(pending)[:BATCH_SIZE]
        pending.difference_update(batch)
        levels = ROOT_LEVELS if batch == [ROOT_PATH] else BATCH_LEVELS
        reply = cloud.http.get(
            CALCULATOR_API,
            params={
                "path": ",".join(batch),
                "levels": levels,
                "version": CALCULATOR_VERSION,
                "calculator_type": CALCULATOR_TYPE,
            },
            headers={"Authorization": f"Bearer {cloud.bearer_token()}"},
            timeout=30,
        )
        reply.raise_for_status()
        response = reply.json()
        if not response["success"]:
            raise RuntimeError(f"CHEF iQ preset sync failed for {batch}")
        nodes.update(response["data"])
        requested.update(batch)
        pending.update(
            child
            for node in response["data"].values()
            for child in node["children"]
            if child not in nodes and child not in requested
        )

    missing = {
        child for node in nodes.values() for child in node["children"]
    } - nodes.keys()
    if missing:
        raise RuntimeError(
            f"CHEF iQ preset tree has {len(missing)} missing child nodes"
        )

    catalog = {
        "version": CALCULATOR_VERSION,
        "calculator_type": CALCULATOR_TYPE,
        "synced_at": datetime.now(UTC).isoformat(),
        "nodes": nodes,
    }
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    temporary = OUTPUT.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(catalog, ensure_ascii=True), encoding="utf-8")
    temporary.replace(OUTPUT)
    print(
        f"Synced {len(nodes)} nodes and "
        f"{sum(bool(node['data'].get('results')) for node in nodes.values())} presets "
        f"to {OUTPUT}"
    )


if __name__ == "__main__":
    main()
