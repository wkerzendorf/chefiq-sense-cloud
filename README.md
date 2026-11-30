# CHEF iQ Sense cloud client

An unofficial Python package for CHEF iQ Sense Wi-Fi thermometer bases. It
provides a local HTTP API, a Python client, and a stdio MCP server. The base
relays probe data through CHEF iQ's cloud and AWS IoT. Bluetooth and a running
Android app are not required.

The protocol was derived from the official Android app. Its Firebase API key
is a client identifier embedded in that app, not an account password. Supply
the key once in a local config file; the package does not download or bundle
the app, key, account data, or a preset catalog.

## Install

Use Python 3.11 or newer in an environment of your choice:

```bash
python -m pip install -e .
```

## Configure authentication

Create a JSON file at the default location
`$HOME/.config/chefiq_cloud/config.json`, or set `CHEFIQ_CONFIG` to another
file path:

```json
{
  "email": "CHEFIQ_EMAIL_ADDRESS",
  "firebase_api_key": "key-from-the-official-app"
}
```

The Firebase API key must be obtained from the official CHEF iQ Android app.
It is needed for Firebase sign-in and token renewal; the Android app itself is
not needed while this client runs. On first start, the CLI prompts for the
CHEF iQ password without echoing it and saves only the resulting refresh token
to the config file. Later token rotations update that file atomically. Keep the
config file private and outside the repository. No password is stored by the
package.

## Run the HTTP service

```bash
chefiq-cloud serve
```

The service listens on `127.0.0.1:8802` by default. It has no HTTP
authentication, so keep it bound to loopback unless access controls are added.
Run `chefiq-cloud serve --help` for host, port, and device selection options.
The base must be powered and online. Each read sends a fresh request to the
base through CHEF iQ's cloud.

```bash
curl -fsS http://127.0.0.1:8802/probes
curl -fsS http://127.0.0.1:8802/cooks
curl -fsS 'http://127.0.0.1:8802/history?limit=20'
```

Temperatures are in Fahrenheit. Each probe includes four shaft readings
(`tip1_temp` through `tip4_temp`), internal and ambient readings, battery,
dock state, and fault flags. `GET /state` combines probes and active cooks.
`GET /devices` lists account devices. `GET /history` reads existing CHEF iQ
cloud history; its records contain a JSON string in `data`, and pagination uses
the returned `after` cursor.

## Presets and cook control

After first sign-in, sync the calculator catalog to the local data directory:

```bash
chefiq-cloud sync-presets
```

`GET /presets?q=...` searches that local catalog, and
`GET /presets?path=...` returns a full node. The catalog is not bundled in the
package. Starting a preset fetches its current settings from CHEF iQ's
calculator API and sends `start-session` to the base.

Use a probe address from `GET /probes` and a preset path from the search
response:

```bash
curl -fsS -X POST http://127.0.0.1:8802/cooks/preset \
  -H 'Content-Type: application/json' \
  -d '{"probe_address":"PROBE_ADDRESS","preset_path":"PRESET_PATH"}'

curl -fsS -X POST http://127.0.0.1:8802/cooks/SESSION_ID/done \
  -H 'Content-Type: application/json' -d '{}'

curl -fsS -X POST http://127.0.0.1:8802/cooks/SESSION_ID/end \
  -H 'Content-Type: application/json' -d '{}'
```

`/done` acknowledges the initial Place Food step. The first `start-session`
response can briefly have an empty `state_notification.notification_id`; wait
until `GET /cooks` shows it before calling `/done`. Returning a probe to the
base can end its session. The client also implements manual start, update, and
cancel commands, but those paths have not been verified in a live cook. The
client does not control a separate cooking appliance. Cooks started by this
client do not currently create CHEF iQ cloud history records.

## Python and MCP clients

The Python client calls the running local service:

```python
from chefiq_cloud import ChefIqClient

client = ChefIqClient()
probes = client.probes()["probes"]
```

`ChefIqClient` also exposes `state`, `cooks`, `history`, `search_presets`,
`preset`, `devices`, `start_preset_cook`, `mark_food_placed`, `end_cook`,
`start_manual_cook`, `update_cook`, and `cancel_cook`.

For an MCP client, start the HTTP service and configure a stdio server with
command `chefiq-mcp` and no arguments. Set `CHEFIQ_API_URL` if the HTTP service
uses a different address. The MCP server exposes corresponding read and cook
tools with structured JSON results. It does not handle credentials itself.

## Limits

- This uses private CHEF iQ APIs and a pinned calculator version; app, cloud,
  or firmware changes may require updates.
- The service and MCP server run only while their processes are active.
- Manual start, update, cancel, and long unattended renewal still need live
  verification.
- An offline base cannot provide fresh readings. HTTP 504 indicates a base
  command timeout; HTTP 502 indicates a rejected command or upstream failure.
