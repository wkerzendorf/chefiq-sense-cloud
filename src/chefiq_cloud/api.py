import json
import uuid
from http.server import BaseHTTPRequestHandler
from urllib.parse import parse_qs, urlsplit

import requests

from chefiq_cloud.core import (
    HISTORY_PAGE_SIZE,
    PRESET_CATALOG,
    ChefIqCloud,
)


class ApiHandler(BaseHTTPRequestHandler):
    cloud: ChefIqCloud

    def send_json(self, status: int, body):
        encoded = json.dumps(body).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(encoded)))
        self.end_headers()
        self.wfile.write(encoded)

    def read_json(self) -> dict:
        body = self.rfile.read(int(self.headers["Content-Length"]))
        return json.loads(body)

    def command_response(self, command: str, data: dict) -> dict | None:
        try:
            return self.cloud.command(command, data)
        except TimeoutError as error:
            self.send_json(504, {"error": str(error)})
        except RuntimeError as error:
            self.send_json(502, {"error": str(error)})
        return None

    def do_GET(self):
        path = urlsplit(self.path)
        if path.path == "/devices":
            self.send_json(200, self.cloud.devices)
        elif path.path == "/presets":
            if not PRESET_CATALOG.exists():
                self.send_json(503, {"error": "Run chefiq-cloud sync-presets first"})
                return
            catalog = json.loads(PRESET_CATALOG.read_text(encoding="utf-8"))
            parameters = parse_qs(path.query)
            requested_path = parameters.get("path", [None])[0]
            if requested_path is not None:
                node = catalog["nodes"].get(requested_path)
                if node is None:
                    self.send_json(404, {"error": "Unknown preset path"})
                else:
                    self.send_json(200, node)
                return
            query = parameters.get("q", [""])[0].casefold()
            presets = [
                {
                    "path": node_path,
                    "name": result["name"],
                    "target_temp_f": result["cook_settings"].get("target_temp"),
                    "estimated_cooking_time": result["cook_settings"].get(
                        "estimated_cooking_time"
                    ),
                }
                for node_path, node in catalog["nodes"].items()
                if (result := node["data"].get("results"))
                and query in f"{node_path} {result['name']}".casefold()
            ]
            self.send_json(
                200,
                {
                    "version": catalog["version"],
                    "synced_at": catalog["synced_at"],
                    "count": len(presets),
                    "presets": presets,
                },
            )
        elif path.path == "/history":
            parameters = parse_qs(path.query)
            after = parameters.get("after", [None])[0]
            limit = int(parameters.get("limit", [HISTORY_PAGE_SIZE])[0])
            try:
                page = self.cloud.history_page(after, limit)
            except (requests.RequestException, RuntimeError) as error:
                self.send_json(502, {"error": str(error)})
            else:
                self.send_json(200, page)
        elif path.path in {"/state", "/probes", "/cooks"}:
            try:
                state = self.cloud.read_state()
            except TimeoutError as error:
                self.send_json(504, {"error": str(error)})
            except RuntimeError as error:
                self.send_json(502, {"error": str(error)})
            else:
                if path.path == "/probes":
                    state.pop("sessions")
                elif path.path == "/cooks":
                    state.pop("probes")
                self.send_json(200, state)
        elif path.path == "/messages":
            with self.cloud.lock:
                body = dict(self.cloud.messages)
            self.send_json(200, body)
        else:
            self.send_json(404, {"error": "Unknown path"})

    def do_POST(self):
        body = self.read_json()
        if self.path == "/cooks/preset":
            path = body["preset_path"]
            try:
                preset = self.cloud.preset_result(path)
            except (requests.RequestException, RuntimeError) as error:
                self.send_json(502, {"error": str(error)})
                return
            settings = preset["cook_settings"]
            response = self.command_response("get-state", {})
            if response is None:
                return
            state = response["data"]
            probe = next(
                probe
                for probe in state["probes"]
                if probe["address"] == body["probe_address"]
            )
            notifications = []
            for alert in settings["cooking_state_notifications"]:
                category = alert["notification_category"]
                if category == 0:
                    details = {
                        "reminder": 60,
                        "audio_clips": [
                            "cookingalert_t.mp3",
                            f"forprobe{probe['number']}.mp3",
                            "removefood.mp3",
                        ],
                        "description": "remove your food from heat",
                        "display_text": "remove from heat",
                        "short_display_text": "remove",
                    }
                elif category == 11:
                    details = {
                        "audio_clips": ["cookcomplete_t.mp3"],
                        "description": "move to the next step; the rest timer is complete",
                        "display_text": "rest timer",
                        "short_display_text": "rest",
                    }
                else:
                    self.send_json(
                        422, {"error": f"Unsupported alert category {category}"}
                    )
                    return
                notifications.append(
                    {**alert, **details, "notification_id": str(uuid.uuid4())}
                )
            notifications.append({"notification_id": str(uuid.uuid4()), "timer": 300})
            session_id = str(uuid.uuid4())
            data = {
                "session_id": session_id,
                "probe_address": probe["address"],
                "notification_key": state["user_info"]["notification_key"],
                "target_temp": settings["target_temp"],
                "cooking_category": 4,
                "name": preset["name"],
                "icon": preset["icon"],
                "estimated_cooking_time": settings["estimated_cooking_time"],
                "auto_cancel": True,
                "cooking_state_notifications": notifications,
                "session_notifications": [],
            }
            result = self.command_response("start-session", data)
            if result is None:
                return
            self.send_json(
                200,
                {
                    "session_id": session_id,
                    "preset_path": path,
                    "name": preset["name"],
                    "target_temp_f": settings["target_temp"],
                    "response": result,
                },
            )
            return
        if self.path == "/cooks":
            session_id = str(uuid.uuid4())
            response = self.command_response("get-state", {})
            if response is None:
                return
            state = response["data"]
            probe = next(
                probe
                for probe in state["probes"]
                if probe["address"] == body["probe_address"]
            )
            target = body["target_temp_f"]
            target_alert = {
                "notification_id": str(uuid.uuid4()),
                "notification_category": 0,
                "description": "remove your food from heat",
                "audio_clips": [
                    "cookingalert_t.mp3",
                    f"forprobe{probe['number']}.mp3",
                    "removefood.mp3",
                ],
                "condition": {"internal_temp": {"gte": target}},
                "trigger_start": 10,
                "reminder": 60,
            }
            data = {
                "session_id": session_id,
                "probe_address": body["probe_address"],
                "notification_key": state["user_info"]["notification_key"],
                "target_temp": target,
                "cooking_category": 2,
                "auto_cancel": True,
                "cooking_state_notifications": [
                    target_alert,
                    *body.get("cooking_state_notifications", []),
                    {"notification_id": str(uuid.uuid4()), "timer": 300},
                ],
                "session_notifications": body.get("session_notifications", []),
            }
            if "name" in body:
                data["name"] = body["name"]
            result = self.command_response("start-session", data)
            if result is None:
                return
            self.send_json(200, {"session_id": session_id, "response": result})
            return
        parts = self.path.strip("/").split("/")
        if len(parts) == 3 and parts[0] == "cooks":
            session_id, action = parts[1:]
            if action == "done":
                response = self.command_response("get-state", {})
                if response is None:
                    return
                session = next(
                    (
                        item
                        for item in response["data"]["sessions"]
                        if item["session_id"] == session_id
                    ),
                    None,
                )
                if session is None:
                    self.send_json(404, {"error": "Cook session not active"})
                    return
                if session["state_notification"]["is_running"]:
                    self.send_json(409, {"error": "Cook already running"})
                    return
                notification_id = session["state_notification"]["notification_id"]
                if not notification_id:
                    self.send_json(409, {"error": "Place Food step not ready"})
                    return
                if (
                    notification_id
                    != session["cooking_state_notifications"][0]["notification_id"]
                ):
                    self.send_json(409, {"error": "Place Food step not pending"})
                    return
                result = self.command_response(
                    "start-notification/cooking-state",
                    {"session_id": session_id, "notification_id": notification_id},
                )
                if result is None:
                    return
                self.send_json(200, result)
                return
            if action in {"end", "cancel"}:
                result = self.command_response(
                    f"{action}-session", {"session_id": session_id}
                )
                if result is None:
                    return
                self.send_json(200, result)
                return
        self.send_json(404, {"error": "Unknown path"})

    def do_PATCH(self):
        parts = self.path.strip("/").split("/")
        if len(parts) != 2 or parts[0] != "cooks":
            self.send_json(404, {"error": "Unknown path"})
            return
        body = self.read_json()
        data = {"session_id": parts[1]}
        if "target_temp_f" in body:
            data["target_temp"] = body["target_temp_f"]
        if "name" in body:
            data["name"] = body["name"]
        result = self.command_response("update-session", data)
        if result is None:
            return
        self.send_json(200, result)

    def log_message(self, _format, *_args):
        pass
