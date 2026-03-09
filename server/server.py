"""
Notification Push Server

Two services:
  - :8080  WebSocket for client registration + message delivery
  - :8081  HTTP Push API for external callers

Run:
    pip install fastapi uvicorn websockets
    python server.py
"""
import asyncio
import json
import logging
import time
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Optional

from fastapi import FastAPI, WebSocket, WebSocketDisconnect, Query
from pydantic import BaseModel

# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)
log = logging.getLogger("notify-server")

# ---------------------------------------------------------------------------
# Client registry
# ---------------------------------------------------------------------------

@dataclass
class ClientInfo:
    ws: WebSocket
    group: str
    connected_at: float = field(default_factory=time.time)


# client_id -> ClientInfo
clients: dict[str, ClientInfo] = {}
# group -> set of client_ids  (index for fast group broadcast)
groups: dict[str, set[str]] = {}


def register_client(client_id: str, ws: WebSocket, group: str):
    # Remove old connection if exists
    if client_id in clients:
        old_group = clients[client_id].group
        groups.get(old_group, set()).discard(client_id)

    clients[client_id] = ClientInfo(ws=ws, group=group)
    groups.setdefault(group, set()).add(client_id)
    log.info(f"[+] Registered: {client_id} (group={group}) | total={len(clients)}")


def unregister_client(client_id: str):
    info = clients.pop(client_id, None)
    if info:
        groups.get(info.group, set()).discard(client_id)
        # Clean up empty groups
        if info.group in groups and not groups[info.group]:
            del groups[info.group]
    log.info(f"[-] Unregistered: {client_id} | total={len(clients)}")


# ---------------------------------------------------------------------------
# Message broadcast helpers
# ---------------------------------------------------------------------------

async def send_to_client(client_id: str, payload: dict) -> bool:
    info = clients.get(client_id)
    if not info:
        return False
    try:
        await info.ws.send_json(payload)
        return True
    except Exception as e:
        log.warning(f"Send failed to {client_id}: {e}")
        unregister_client(client_id)
        return False


async def broadcast(payload: dict, group: Optional[str] = None) -> dict:
    """Broadcast to all clients, or only to a specific group."""
    if group:
        target_ids = list(groups.get(group, set()))
    else:
        target_ids = list(clients.keys())

    sent, failed = 0, 0
    tasks = [send_to_client(cid, payload) for cid in target_ids]
    results = await asyncio.gather(*tasks, return_exceptions=True)
    for ok in results:
        if ok is True:
            sent += 1
        else:
            failed += 1
    return {"targeted": len(target_ids), "sent": sent, "failed": failed}


# ---------------------------------------------------------------------------
# Heartbeat task
# ---------------------------------------------------------------------------
HEARTBEAT_INTERVAL = 30  # seconds


async def heartbeat_loop():
    while True:
        await asyncio.sleep(HEARTBEAT_INTERVAL)
        stale = []
        for cid, info in list(clients.items()):
            try:
                await info.ws.send_json({"type": "ping"})
            except Exception:
                stale.append(cid)
        for cid in stale:
            unregister_client(cid)
        if stale:
            log.info(f"Heartbeat cleaned {len(stale)} stale clients")


# ---------------------------------------------------------------------------
# FastAPI apps
# ---------------------------------------------------------------------------

# --- WS App (:8080) ---

@asynccontextmanager
async def ws_lifespan(app: FastAPI):
    task = asyncio.create_task(heartbeat_loop())
    yield
    task.cancel()

ws_app = FastAPI(title="Notification WS", lifespan=ws_lifespan)


@ws_app.websocket("/ws")
async def websocket_endpoint(
    ws: WebSocket,
    client_id: str = Query(...),
    group: str = Query("default"),
):
    await ws.accept()
    register_client(client_id, ws, group)
    try:
        while True:
            # Keep connection alive; client can send pong or any message
            data = await ws.receive_text()
            # Optionally handle client messages (e.g. pong)
            if data.strip():
                try:
                    msg = json.loads(data)
                    if msg.get("type") == "pong":
                        pass  # heartbeat ack
                except json.JSONDecodeError:
                    pass
    except WebSocketDisconnect:
        unregister_client(client_id)
    except Exception as e:
        log.warning(f"WS error for {client_id}: {e}")
        unregister_client(client_id)


@ws_app.get("/clients")
async def list_clients():
    result = {}
    for cid, info in clients.items():
        result[cid] = {
            "group": info.group,
            "connected_at": datetime.fromtimestamp(
                info.connected_at, tz=timezone.utc
            ).isoformat(),
        }
    return {"total": len(clients), "groups": dict(groups), "clients": result}


# --- Push API App (:8081) ---

push_app = FastAPI(title="Notification Push API")


class PushRequest(BaseModel):
    title: str
    message: str
    level: str = "info"        # info | warning | error
    group: Optional[str] = None  # None = broadcast to ALL clients


@push_app.post("/push")
async def push_all(req: PushRequest):
    payload = {
        "type": "notification",
        "title": req.title,
        "message": req.message,
        "level": req.level,
        "timestamp": datetime.now(tz=timezone.utc).isoformat(),
    }
    stats = await broadcast(payload, group=req.group)
    target_desc = f"group={req.group}" if req.group else "all"
    log.info(f"Push ({target_desc}): {req.title} -> {stats}")
    return {"status": "ok", "target": target_desc, **stats}


@push_app.post("/push/{client_id}")
async def push_one(client_id: str, req: PushRequest):
    payload = {
        "type": "notification",
        "title": req.title,
        "message": req.message,
        "level": req.level,
        "timestamp": datetime.now(tz=timezone.utc).isoformat(),
    }
    ok = await send_to_client(client_id, payload)
    if ok:
        log.info(f"Push -> {client_id}: {req.title}")
        return {"status": "ok", "client_id": client_id}
    return {"status": "error", "detail": f"Client '{client_id}' not connected"}


@push_app.get("/health")
async def health():
    return {
        "status": "ok",
        "clients": len(clients),
        "groups": list(groups.keys()),
    }


# ---------------------------------------------------------------------------
# Main: run both apps on different ports
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    import uvicorn

    async def run():
        ws_server = uvicorn.Server(uvicorn.Config(ws_app, host="0.0.0.0", port=8082, log_level="info"))
        push_server = uvicorn.Server(uvicorn.Config(push_app, host="0.0.0.0", port=8083, log_level="info"))
        await asyncio.gather(ws_server.serve(), push_server.serve())

    asyncio.run(run())
