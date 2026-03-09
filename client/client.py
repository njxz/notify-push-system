"""
Notification Client (Windows)

Connects to the notification server via WebSocket, receives messages,
and shows Windows toast notifications.

Usage:
    pip install websocket-client winotify
    python client.py                # foreground with console logs
    pythonw client.py               # background, no console window

Environment variables (override defaults):
    NOTIFY_SERVER=ws://10.0.0.1:8080/ws
    NOTIFY_CLIENT_ID=my-pc
    NOTIFY_GROUP=ops
"""
import json
import logging
import os
import platform
import subprocess
import sys
import threading
import time

import websocket

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------
SERVER_URL = os.environ.get("NOTIFY_SERVER", "ws://10.225.4.13:8082/ws")
CLIENT_ID = os.environ.get("NOTIFY_CLIENT_ID", platform.node())  # default: hostname
GROUP = os.environ.get("NOTIFY_GROUP", "default")
RECONNECT_MAX_WAIT = 60  # seconds

# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------
LOG_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "client.log")
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[
        logging.FileHandler(LOG_FILE, encoding="utf-8"),
        logging.StreamHandler(sys.stdout),
    ],
)
log = logging.getLogger("notify-client")


# ---------------------------------------------------------------------------
# Notification helpers
# ---------------------------------------------------------------------------

def show_toast(title: str, message: str, level: str = "info"):
    """Show a Windows toast notification."""
    try:
        from winotify import Notification, audio
        duration = "long" if level == "error" else "short"
        toast = Notification(
            app_id="Notification Client",
            title=title,
            msg=message[:256],
            duration=duration,
        )
        if level == "error":
            toast.set_audio(audio.Reminder, loop=False)
        elif level == "warning":
            toast.set_audio(audio.Default, loop=False)
        toast.show()
    except ImportError:
        _powershell_toast(title, message)
    except Exception as e:
        log.warning(f"Toast failed: {e}")


def _powershell_toast(title: str, message: str):
    """Fallback toast via PowerShell."""
    safe_title = title.replace("'", "''").replace('"', '\\"')
    safe_msg = message.replace("'", "''").replace('"', '\\"')[:256]
    ps = f"""
    [Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] | Out-Null
    [Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime] | Out-Null
    $xml = New-Object Windows.Data.Xml.Dom.XmlDocument
    $xml.LoadXml('<toast><visual><binding template="ToastText02"><text id="1">{safe_title}</text><text id="2">{safe_msg}</text></binding></visual></toast>')
    $toast = [Windows.UI.Notifications.ToastNotification]::new($xml)
    [Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier('NotifyClient').Show($toast)
    """
    try:
        subprocess.run(["powershell", "-NoProfile", "-Command", ps],
                       capture_output=True, timeout=10)
    except Exception as e:
        log.warning(f"PowerShell toast failed: {e}")


# ---------------------------------------------------------------------------
# WebSocket client
# ---------------------------------------------------------------------------

def build_url() -> str:
    sep = "&" if "?" in SERVER_URL else "?"
    return f"{SERVER_URL}{sep}client_id={CLIENT_ID}&group={GROUP}"


def on_message(ws, raw):
    try:
        msg = json.loads(raw)
    except json.JSONDecodeError:
        log.warning(f"Invalid message: {raw[:200]}")
        return

    msg_type = msg.get("type")

    if msg_type == "ping":
        ws.send(json.dumps({"type": "pong"}))
        return

    if msg_type == "notification":
        title = msg.get("title", "Notification")
        message = msg.get("message", "")
        level = msg.get("level", "info")
        ts = msg.get("timestamp", "")
        log.info(f"[{level.upper()}] {title}: {message} ({ts})")
        show_toast(title, message, level)
        return

    log.debug(f"Unknown message type: {msg_type}")


def on_error(ws, error):
    log.error(f"WS error: {error}")


def on_close(ws, close_status_code, close_msg):
    log.info(f"WS closed: status={close_status_code} msg={close_msg}")


def on_open(ws):
    log.info(f"Connected to server (client_id={CLIENT_ID}, group={GROUP})")


def run_forever_with_reconnect():
    wait = 1
    while True:
        url = build_url()
        log.info(f"Connecting to {url} ...")
        ws = websocket.WebSocketApp(
            url,
            on_open=on_open,
            on_message=on_message,
            on_error=on_error,
            on_close=on_close,
        )
        ws.run_forever(ping_interval=0)  # server handles ping
        # If we get here, connection dropped
        log.info(f"Reconnecting in {wait}s ...")
        time.sleep(wait)
        wait = min(wait * 2, RECONNECT_MAX_WAIT)


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main():
    log.info(f"Starting notification client")
    log.info(f"  Server:    {SERVER_URL}")
    log.info(f"  Client ID: {CLIENT_ID}")
    log.info(f"  Group:     {GROUP}")
    log.info(f"  Log file:  {LOG_FILE}")
    run_forever_with_reconnect()


if __name__ == "__main__":
    main()
