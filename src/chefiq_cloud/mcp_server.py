import os
from typing import Any

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

from chefiq_cloud.client import ChefIqClient

CLIENT = ChefIqClient(os.environ.get("CHEFIQ_API_URL", "http://127.0.0.1:8802"))
SERVER = MCPServer(
    "CHEF iQ Sense",
    description="Read CHEF iQ Sense probes and control cooks through the local Wi-Fi client.",
)
READ_ONLY = ToolAnnotations(readOnlyHint=True)


@SERVER.tool(annotations=READ_ONLY, structured_output=True)
def get_state() -> dict[str, Any]:
    """Get a fresh base snapshot with all probes and active cook sessions."""
    return CLIENT.state()


@SERVER.tool(annotations=READ_ONLY, structured_output=True)
def get_probes() -> dict[str, Any]:
    """Read all three probes, including four shaft temperatures per probe in F."""
    return CLIENT.probes()


@SERVER.tool(annotations=READ_ONLY, structured_output=True)
def get_cooks() -> dict[str, Any]:
    """Read active cook sessions from the base."""
    return CLIENT.cooks()


@SERVER.tool(annotations=READ_ONLY, structured_output=True)
def get_history(limit: int = 20, after: str | None = None) -> dict[str, Any]:
    """Read a page of existing CHEF iQ cloud cooking history."""
    return CLIENT.history(limit, after)


@SERVER.tool(annotations=READ_ONLY, structured_output=True)
def search_presets(query: str) -> dict[str, Any]:
    """Search the synced calculator preset catalog by name or path."""
    return CLIENT.search_presets(query)


@SERVER.tool(annotations=READ_ONLY, structured_output=True)
def get_preset(path: str) -> dict[str, Any]:
    """Get the full catalog node for an exact calculator preset path."""
    return CLIENT.preset(path)


@SERVER.tool(annotations=READ_ONLY, structured_output=True)
def get_devices() -> dict[str, Any]:
    """List CHEF iQ devices on the signed-in account."""
    return {"devices": CLIENT.devices()}


@SERVER.tool(structured_output=True)
def start_preset_cook(probe_address: str, preset_path: str) -> dict[str, Any]:
    """Start a calculator preset on an undocked probe; call mark_food_placed next."""
    return CLIENT.start_preset_cook(probe_address, preset_path)


@SERVER.tool(structured_output=True)
def mark_food_placed(session_id: str) -> dict[str, Any]:
    """Acknowledge the initial Place Food step of an active cook."""
    return CLIENT.mark_food_placed(session_id)


@SERVER.tool(annotations=ToolAnnotations(destructiveHint=True), structured_output=True)
def end_cook(session_id: str) -> dict[str, Any]:
    """Finish an active cook session at the base."""
    return CLIENT.end_cook(session_id)


@SERVER.tool(structured_output=True)
def start_manual_cook(
    probe_address: str, target_temp_f: float, name: str | None = None
) -> dict[str, Any]:
    """Start a manual cook. This command has not yet been tested live."""
    return CLIENT.start_manual_cook(probe_address, target_temp_f, name)


@SERVER.tool(structured_output=True)
def update_cook(
    session_id: str, target_temp_f: float | None = None, name: str | None = None
) -> dict[str, Any]:
    """Update a cook target or name. This command has not yet been tested live."""
    return CLIENT.update_cook(session_id, target_temp_f, name)


@SERVER.tool(annotations=ToolAnnotations(destructiveHint=True), structured_output=True)
def cancel_cook(session_id: str) -> dict[str, Any]:
    """Cancel an active cook. This command has not yet been tested live."""
    return CLIENT.cancel_cook(session_id)


def main() -> None:
    SERVER.run(transport="stdio")


if __name__ == "__main__":
    main()
