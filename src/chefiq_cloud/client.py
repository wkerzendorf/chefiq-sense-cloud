from typing import Any

import requests

BASE_URL = "http://127.0.0.1:8802"
REQUEST_TIMEOUT = 30


class ChefIqClient:
    """Call the local CHEF iQ HTTP service from another Python process."""

    def __init__(self, base_url: str = BASE_URL, timeout: int = REQUEST_TIMEOUT):
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout

    def _request(self, method: str, path: str, **kwargs) -> Any:
        response = requests.request(
            method, f"{self.base_url}{path}", timeout=self.timeout, **kwargs
        )
        response.raise_for_status()
        return response.json()

    def state(self) -> dict:
        """Read the current base, probe, and cook state."""
        return self._request("GET", "/state")

    def probes(self) -> dict:
        """Read all probes and shaft sensors in Fahrenheit."""
        return self._request("GET", "/probes")

    def cooks(self) -> dict:
        """Read active cook sessions."""
        return self._request("GET", "/cooks")

    def history(self, limit: int = 20, after: str | None = None) -> dict:
        """Read one page of existing account cooking history."""
        params = {"limit": limit}
        if after is not None:
            params["after"] = after
        return self._request("GET", "/history", params=params)

    def search_presets(self, query: str) -> dict:
        """Search the synced preset catalog."""
        return self._request("GET", "/presets", params={"q": query})

    def preset(self, path: str) -> dict:
        """Read the full catalog node at a preset path."""
        return self._request("GET", "/presets", params={"path": path})

    def devices(self) -> list[dict]:
        """List devices on the signed-in account."""
        return self._request("GET", "/devices")

    def start_preset_cook(self, probe_address: str, preset_path: str) -> dict:
        """Start a calculator preset cook on an undocked probe."""
        return self._request(
            "POST",
            "/cooks/preset",
            json={"probe_address": probe_address, "preset_path": preset_path},
        )

    def mark_food_placed(self, session_id: str) -> dict:
        """Acknowledge the initial Place Food step."""
        return self._request("POST", f"/cooks/{session_id}/done", json={})

    def end_cook(self, session_id: str) -> dict:
        """Finish an active cook session at the base."""
        return self._request("POST", f"/cooks/{session_id}/end", json={})

    def start_manual_cook(
        self, probe_address: str, target_temp_f: float, name: str | None = None
    ) -> dict:
        """Start a manual cook; this command is not live-tested."""
        data = {"probe_address": probe_address, "target_temp_f": target_temp_f}
        if name is not None:
            data["name"] = name
        return self._request("POST", "/cooks", json=data)

    def update_cook(
        self,
        session_id: str,
        target_temp_f: float | None = None,
        name: str | None = None,
    ) -> dict:
        """Update a cook target or name; this command is not live-tested."""
        data = {}
        if target_temp_f is not None:
            data["target_temp_f"] = target_temp_f
        if name is not None:
            data["name"] = name
        if not data:
            raise ValueError("Provide target_temp_f or name")
        return self._request("PATCH", f"/cooks/{session_id}", json=data)

    def cancel_cook(self, session_id: str) -> dict:
        """Cancel an active cook; this command is not live-tested."""
        return self._request("POST", f"/cooks/{session_id}/cancel", json={})
