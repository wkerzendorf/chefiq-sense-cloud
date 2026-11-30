import json
import logging
import threading
import time
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import quote, urlsplit

import botocore.session
import paho.mqtt.client as mqtt
import requests
from botocore import UNSIGNED
from botocore.auth import SigV4QueryAuth
from botocore.awsrequest import AWSRequest
from botocore.config import Config
from botocore.credentials import Credentials
from botocore.exceptions import EndpointConnectionError, ReadTimeoutError

FIREBASE_SIGN_IN = (
    "https://identitytoolkit.googleapis.com/v1/accounts:signInWithPassword"
)
FIREBASE_REFRESH = "https://securetoken.googleapis.com/v1/token"
AUTH_API = "https://auth-api.chefiq.com/v2"
DEVICES_API = "https://devices-api.chefiq.com/v1/devices"
CALCULATOR_API = "https://calculator-api.chefiq.com/v1/app-tree-paginate"
CALCULATOR_VERSION = "3.2.3"
CALCULATOR_TYPE = "AST"
PRESET_CATALOG = (
    Path.home()
    / ".local"
    / "share"
    / "chefiq_cloud"
    / f"presets-{CALCULATOR_VERSION}.json"
)
GRAPH_API = "https://graph.chefiq.com/graphql"
HISTORY_PAGE_SIZE = 20
HISTORY_QUERY = """query GetCookingHistory($after:String,$limit:Int){
  cookingHistory(after:$after,limit:$limit){
    after has_more cooking_history{
      cooking_history_id model_number type data created_at updated_at
    }
  }
}"""
IOT_HOST = "iot.chefiq.com"
AWS_REGION = "us-east-1"
API_HOST = "127.0.0.1"
API_PORT = 8802
MQTT_RENEW_SECONDS = 45 * 60
AUTH_RETRY_SECONDS = 5
LOGGER = logging.getLogger(__name__)


class ChefIqCloud:
    """Read base state and send acknowledged cook commands over CHEF iQ IoT."""

    def __init__(
        self,
        email: str,
        password: str | None,
        device_id: str | None,
        firebase_api_key: str,
        refresh_token: str | None = None,
        token_store: Callable[[str], None] | None = None,
    ):
        self.email = email
        self.firebase_api_key = firebase_api_key
        self.token_store = token_store
        self.http = requests.Session()
        self.token_lock = threading.Lock()
        if refresh_token is None:
            if password is None:
                raise ValueError("A CHEF iQ password or refresh token is required")
            reply = self.http.post(
                FIREBASE_SIGN_IN,
                params={"key": self.firebase_api_key},
                json={"email": email, "password": password, "returnSecureToken": True},
                timeout=15,
            )
            reply.raise_for_status()
            identity = reply.json()
            self.id_token = identity["idToken"]
            self.refresh_token = identity["refreshToken"]
            self.id_token_expiry = time.monotonic() + int(identity["expiresIn"])
        else:
            self.id_token = ""
            self.refresh_token = refresh_token
            self.id_token_expiry = 0
            self.bearer_token()
        self.identity_id = ""
        self.client_id = ""
        self.devices = []
        self.device_id = device_id
        self.messages = {}
        self.pending = {}
        self.subscriptions = {}
        self.subscription_status = {}
        self.lock = threading.Lock()
        self.connected = False
        self.mqtt_client = None
        self.disconnected = threading.Event()
        self.ready = threading.Event()

    def bearer_token(self) -> str:
        with self.token_lock:
            if time.monotonic() >= self.id_token_expiry - 60:
                reply = self.http.post(
                    FIREBASE_REFRESH,
                    params={"key": self.firebase_api_key},
                    data={
                        "grant_type": "refresh_token",
                        "refresh_token": self.refresh_token,
                    },
                    timeout=15,
                )
                reply.raise_for_status()
                identity = reply.json()
                self.id_token = identity["id_token"]
                self.refresh_token = identity["refresh_token"]
                self.id_token_expiry = time.monotonic() + int(identity["expires_in"])
                self._save_refresh_token()
            return self.id_token

    def _save_refresh_token(self):
        if self.token_store is not None:
            self.token_store(self.refresh_token)

    def connect_account(self) -> str:
        headers = {"Authorization": f"Bearer {self.bearer_token()}"}
        reply = self.http.post(f"{AUTH_API}/signin", headers=headers, timeout=15)
        reply.raise_for_status()
        reply = self.http.post(f"{AUTH_API}/token", headers=headers, timeout=15)
        reply.raise_for_status()
        token = reply.json()
        self.identity_id = token["cognito_id"]
        reply = self.http.get(DEVICES_API, headers=headers, timeout=15)
        reply.raise_for_status()
        devices_response = reply.json()
        if not devices_response["success"]:
            raise RuntimeError("CHEF iQ device discovery failed")
        self.devices = [
            {
                "device_id": device["device_id"],
                "model_number": device["model_number"],
                "name": device["name"],
            }
            for device in devices_response["data"]
        ]
        if self.device_id is None:
            thermometers = [
                device
                for device in self.devices
                if device["model_number"] == "CQ60-3C-HUB"
            ]
            if len(thermometers) != 1:
                raise ValueError(
                    "Expected one CQ60-3C-HUB; pass --device-id after inspecting /devices"
                )
            self.device_id = thermometers[0]["device_id"]
        return token["cognito_token"]

    def websocket_path(self, cognito_token: str) -> str:
        client = botocore.session.get_session().create_client(
            "cognito-identity",
            region_name=AWS_REGION,
            config=Config(signature_version=UNSIGNED),
        )
        result = client.get_credentials_for_identity(
            IdentityId=self.identity_id,
            Logins={"cognito-identity.amazonaws.com": cognito_token},
        )["Credentials"]
        # CHEF iQ IoT requires signing without the session token, then appending it.
        credentials = Credentials(result["AccessKeyId"], result["SecretKey"])
        request = AWSRequest(method="GET", url=f"https://{IOT_HOST}/mqtt")
        SigV4QueryAuth(
            credentials, "iotdevicegateway", AWS_REGION, expires=900
        ).add_auth(request)
        token = quote(result["SessionToken"], safe="")
        return f"/mqtt?{urlsplit(request.url).query}&X-Amz-Security-Token={token}"

    def on_connect(self, client, _userdata, _flags, reason_code, _properties):
        if reason_code.is_failure:
            LOGGER.warning("CHEF iQ MQTT connection rejected: %s", reason_code)
            self.disconnected.set()
            return
        base = f"{self.identity_id}~{self.device_id}"
        with self.lock:
            self.subscriptions.clear()
            self.subscription_status.clear()
            self.connected = False
        for topic in (
            f"ciq-v2/dt/thermometer/{base}/+",
            f"ciq-v2/cmd/app/{base}/res/+",
        ):
            result, mid = client.subscribe(topic, qos=1)
            if result != mqtt.MQTT_ERR_SUCCESS:
                LOGGER.warning(
                    "CHEF iQ MQTT subscription failed: %s: %s", topic, result
                )
                self.disconnected.set()
                return
            with self.lock:
                self.subscriptions[mid] = topic

    def on_subscribe(self, _client, _userdata, mid, reason_codes, _properties):
        with self.lock:
            self.subscription_status[self.subscriptions[mid]] = [
                str(reason_code) for reason_code in reason_codes
            ]
            if any(reason_code.is_failure for reason_code in reason_codes):
                LOGGER.warning(
                    "CHEF iQ MQTT subscription rejected: %s",
                    self.subscription_status[self.subscriptions[mid]],
                )
                self.disconnected.set()
            elif (
                len(self.subscription_status) == len(self.subscriptions)
                and not self.disconnected.is_set()
            ):
                self.connected = True
                self.ready.set()

    def on_disconnect(self, _client, _userdata, _flags, _reason_code, _properties):
        with self.lock:
            self.connected = False
        self.disconnected.set()

    def on_message(self, _client, _userdata, message):
        body = json.loads(message.payload)
        topic = message.topic
        if "/res/" in topic:
            request_id = topic.rsplit("/", 1)[1]
            with self.lock:
                pending = self.pending.get(request_id)
                if pending is not None:
                    pending["response"] = body
                    pending["event"].set()
            return
        received_at = datetime.now(UTC).isoformat()
        with self.lock:
            self.messages[topic] = {"received_at": received_at, "payload": body}

    def run_mqtt(self):
        while True:
            try:
                cognito_token = self.connect_account()
                websocket_path = self.websocket_path(cognito_token)
            except (
                requests.Timeout,
                requests.ConnectionError,
                EndpointConnectionError,
                ReadTimeoutError,
            ) as error:
                LOGGER.warning("CHEF iQ auth unavailable; retrying: %s", error)
                time.sleep(AUTH_RETRY_SECONDS)
                continue
            except requests.HTTPError as error:
                if error.response.status_code < 500:
                    raise
                LOGGER.warning("CHEF iQ auth unavailable; retrying: %s", error)
                time.sleep(AUTH_RETRY_SECONDS)
                continue
            self.client_id = f"{self.identity_id}~{uuid.uuid4()}"
            client = mqtt.Client(
                mqtt.CallbackAPIVersion.VERSION2,
                client_id=self.client_id,
                transport="websockets",
            )
            client.ws_set_options(path=websocket_path)
            client.tls_set()
            client.on_connect = self.on_connect
            client.on_disconnect = self.on_disconnect
            client.on_subscribe = self.on_subscribe
            client.on_message = self.on_message
            self.mqtt_client = client
            self.disconnected.clear()
            self.ready.clear()
            retry_seconds = 1
            try:
                client.connect(IOT_HOST, 443, keepalive=60)
                client.loop_start()
                if not self.ready.wait(15):
                    raise TimeoutError("CHEF iQ MQTT subscriptions timed out")
                self.disconnected.wait(MQTT_RENEW_SECONDS)
            except (OSError, TimeoutError) as error:
                LOGGER.warning("CHEF iQ MQTT unavailable; retrying: %s", error)
                retry_seconds = AUTH_RETRY_SECONDS
            finally:
                client.disconnect()
                client.loop_stop()
                with self.lock:
                    self.connected = False
                    self.mqtt_client = None
            time.sleep(retry_seconds)

    def command(self, command: str, data: dict) -> dict:
        with self.lock:
            if not self.connected or self.mqtt_client is None:
                raise RuntimeError("CHEF iQ MQTT is disconnected")
            client = self.mqtt_client
        request_id = str(uuid.uuid4())
        response_topic = (
            f"ciq-v2/cmd/app/{self.identity_id}~{self.device_id}/res/{request_id}"
        )
        payload = {
            "version": "1.0.0",
            "env": "prod",
            "time_stamp": int(time.time() * 1000),
            "request_id": request_id,
            "client_id": self.client_id,
            "response_topic": response_topic,
            "data": data,
        }
        pending = {"event": threading.Event(), "response": None}
        with self.lock:
            self.pending[request_id] = pending
        try:
            topic = (
                f"ciq-v2/cmd/thermometer/{self.identity_id}~{self.device_id}"
                f"/req/{command}"
            )
            publication = client.publish(topic, json.dumps(payload), qos=1)
            if publication.rc != mqtt.MQTT_ERR_SUCCESS:
                raise RuntimeError(f"MQTT publish failed: {publication.rc}")
            publication.wait_for_publish(timeout=3)
            if not publication.is_published():
                raise TimeoutError(f"MQTT broker did not acknowledge {command}")
            if not pending["event"].wait(5):
                raise TimeoutError(f"No response to {command}")
            response = pending["response"]
            if response["status"]["code"] != 0:
                raise RuntimeError(
                    f"CHEF iQ rejected {command}: status code "
                    f"{response['status']['code']}: "
                    f"{response['status'].get('message', '')}"
                )
            return response
        finally:
            with self.lock:
                del self.pending[request_id]

    def read_state(self) -> dict:
        response = self.command("get-state", {})
        data = response["data"]
        received_at = datetime.now(UTC).isoformat()
        probes = [
            {**probe, "received_at": received_at, "unit": "F"}
            for probe in data["probes"]
        ]
        return {
            "connected": True,
            "device_id": self.device_id,
            "received_at": received_at,
            "probes": sorted(probes, key=lambda probe: probe["number"]),
            "sessions": data["sessions"],
            "base_battery": data["system_info"]["battery"],
        }

    def history_page(self, after: str | None = None, limit: int = HISTORY_PAGE_SIZE):
        reply = self.http.post(
            GRAPH_API,
            headers={"Authorization": self.bearer_token()},
            json={
                "query": HISTORY_QUERY,
                "variables": {"after": after, "limit": limit},
            },
            timeout=15,
        )
        reply.raise_for_status()
        result = reply.json()
        if "errors" in result:
            raise RuntimeError(result["errors"])
        return result["data"]["cookingHistory"]

    def preset_result(self, path: str) -> dict:
        reply = self.http.get(
            CALCULATOR_API,
            params={
                "path": path,
                "levels": 1,
                "version": CALCULATOR_VERSION,
                "calculator_type": CALCULATOR_TYPE,
            },
            headers={"Authorization": f"Bearer {self.bearer_token()}"},
            timeout=15,
        )
        reply.raise_for_status()
        result = reply.json()
        if not result["success"]:
            raise RuntimeError("CHEF iQ preset lookup failed")
        return result["data"][path]["data"]["results"]
