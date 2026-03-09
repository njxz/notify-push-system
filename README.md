# Notification Push System

A lightweight push notification system: Linux server receives messages via HTTP API and broadcasts to Windows clients via WebSocket, which display Windows toast notifications.

## Architecture

```
┌──────────────┐    HTTP POST     ┌──────────────────────┐   WebSocket    ┌──────────────────┐
│  External     │ ───────────────► │   Linux Server        │ ─────────────► │  Windows Client   │
│  (curl/script)│   :8083/push    │                       │   :8082/ws     │  (toast popup)    │
└──────────────┘                  │  Push API  │ WS Mgr   │                └──────────────────┘
                                  └──────────────────────┘
```

## Features

- **Group broadcast** — clients join a group (default: `default`), push to specific group or all
- **Auto reconnect** — client reconnects with exponential backoff on disconnect
- **Heartbeat** — server pings every 30s, auto-cleans stale connections
- **Windows toast** — native Windows 10/11 notifications with level-based audio
- **systemd ready** — server runs as a systemd service with auto-restart

## Quick Start

### Server (Linux)

```bash
pip3 install fastapi uvicorn websockets
python3 server.py
# WebSocket: ws://0.0.0.0:8082/ws
# Push API:  http://0.0.0.0:8083/push
```

Or run as systemd service:

```bash
sudo cp notification-server.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now notification-server
```

### Client (Windows)

```bash
pip install websocket-client winotify
python client.py          # foreground
pythonw client.py         # background (no window)
```

Environment variables:

| Variable | Default | Description |
|----------|---------|-------------|
| `NOTIFY_SERVER` | `ws://10.225.4.13:8082/ws` | Server WebSocket URL |
| `NOTIFY_CLIENT_ID` | hostname | Unique client identifier |
| `NOTIFY_GROUP` | `default` | Group to join for broadcast |

## API

### Push to group or all clients

```bash
# Push to specific group
curl -X POST http://server:8083/push \
  -H "Content-Type: application/json" \
  -d '{"title":"Alert","message":"db1 is down","level":"error","group":"ops"}'

# Push to all clients (omit group)
curl -X POST http://server:8083/push \
  -H "Content-Type: application/json" \
  -d '{"title":"Info","message":"deploy complete","level":"info"}'
```

### Push to specific client

```bash
curl -X POST http://server:8083/push/my-client-id \
  -H "Content-Type: application/json" \
  -d '{"title":"Hello","message":"just for you","level":"info"}'
```

### List connected clients

```bash
curl http://server:8082/clients
# {"total":2,"groups":{"ops":["pc1"],"default":["pc2"]},"clients":{...}}
```

### Health check

```bash
curl http://server:8083/health
# {"status":"ok","clients":2,"groups":["ops","default"]}
```

### PowerShell example

```powershell
$body = @{title="Alert"; message="something happened"; level="error"; group="default"} | ConvertTo-Json
Invoke-RestMethod -Uri "http://server:8083/push" -Method POST -Body $body -ContentType "application/json"
```

## Push Request Body

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `title` | string | yes | Notification title |
| `message` | string | yes | Notification body |
| `level` | string | no | `info` (default), `warning`, `error` |
| `group` | string | no | Target group. Omit to broadcast to all |

## Notification Levels

| Level | Behavior |
|-------|----------|
| `info` | Toast, auto-dismiss |
| `warning` | Toast + default sound |
| `error` | Toast + reminder sound, long duration |

## File Structure

```
notification-server/
├── server.py            # FastAPI server (WebSocket + Push API)
└── requirements.txt
notification-client/
├── client.py            # Windows WebSocket client with toast
└── requirements.txt
```
