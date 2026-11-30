import argparse
import getpass
import threading
from http.server import ThreadingHTTPServer

from chefiq_cloud.api import ApiHandler
from chefiq_cloud.config import load_config, save_refresh_token
from chefiq_cloud.core import (
    API_HOST,
    API_PORT,
    ChefIqCloud,
)


def load_cloud(device_id: str | None) -> ChefIqCloud:
    config = load_config()
    email = config["email"]
    password = None
    refresh_token = config.get("refresh_token")
    if refresh_token is None:
        password = getpass.getpass("CHEF iQ password: ")
    cloud = ChefIqCloud(
        email,
        password,
        device_id,
        config["firebase_api_key"],
        refresh_token,
        save_refresh_token,
    )
    del password
    cloud.connect_account()
    cloud._save_refresh_token()
    return cloud


def main() -> None:
    parser = argparse.ArgumentParser(prog="chefiq-cloud")
    commands = parser.add_subparsers(dest="command", required=True)
    serve = commands.add_parser("serve", help="Run the local HTTP API")
    serve.add_argument("--device-id")
    serve.add_argument("--api-host", default=API_HOST)
    serve.add_argument("--api-port", type=int, default=API_PORT)
    commands.add_parser("sync-presets", help="Refresh the local preset catalog")
    commands.add_parser("mcp", help="Run the MCP bridge over stdio")
    args = parser.parse_args()

    if args.command == "sync-presets":
        from chefiq_cloud.presets import main as sync_presets

        sync_presets()
        return
    if args.command == "mcp":
        from chefiq_cloud.mcp_server import main as run_mcp

        run_mcp()
        return

    cloud = load_cloud(args.device_id)
    ApiHandler.cloud = cloud
    server = ThreadingHTTPServer((args.api_host, args.api_port), ApiHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        cloud.run_mqtt()
    finally:
        server.shutdown()
        server.server_close()
