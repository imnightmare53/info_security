import socket
import threading
import json
import os
from typing import Dict, Any, Optional

from . import config
from .handlers import handle_request
from .user_manager import UserManager
from .message_store import MessageStore


def recv_exact(conn: socket.socket, n: int) -> Optional[bytes]:
    data = b""
    while len(data) < n:
        try:
            chunk = conn.recv(n - len(data))
        except socket.timeout:
            # ❗ timeout = bekle, bağlantıyı bozma
            continue
        except Exception:
            return None

        if not chunk:
            return None
        data += chunk
    return data


def recv_json(conn: socket.socket) -> Optional[Dict[str, Any]]:
    length_bytes = recv_exact(conn, 4)
    if not length_bytes:
        return None

    try:
        length = int.from_bytes(length_bytes, "big")
    except Exception:
        return None

    payload = recv_exact(conn, length)
    if not payload:
        return None

    try:
        return json.loads(payload.decode("utf-8"))
    except Exception:
        return None


def send_json(conn: socket.socket, data: Dict[str, Any]) -> None:
    encoded = json.dumps(data, ensure_ascii=False).encode("utf-8")
    conn.sendall(len(encoded).to_bytes(4, "big") + encoded)


def client_loop(conn: socket.socket, addr, state: Dict[str, Any]) -> None:
    print("[SERVER] Client connected:", addr)
    current_user = None

    try:
        conn.settimeout(None)  # 🔥 BLOKING MODE

    except Exception:
        pass

    try:
        while True:
            req = recv_json(conn)
            if req is None:
                break  # client kapandı

            print("[SERVER] req:", req.get("action"), req.get("from"), "->", req.get("to"))

            resp = handle_request(req, state)

            # ✅ KRITIK: client _rpc icin req_id echo
            try:
                rid = req.get("req_id")
                if rid and isinstance(resp, dict):
                    resp["req_id"] = rid
            except Exception:
                pass

            try:
                send_json(conn, resp)
            except Exception:
                break

            action = (req.get("action") or "").upper()

            if action == "LOGIN" and isinstance(resp, dict) and resp.get("status") == "ok":
                username = req.get("username")
                if username:
                    current_user = username
                    with state["lock"]:
                        state["online_users"].add(username)
                        state["connections"][username] = conn
                        state["conn_locks"].setdefault(username, threading.Lock())

            if action == "LOGOUT" and isinstance(resp, dict) and resp.get("status") == "ok":
                username = req.get("username") or current_user
                if username:
                    with state["lock"]:
                        state["online_users"].discard(username)
                        state["connections"].pop(username, None)
                        state["conn_locks"].pop(username, None)
                    current_user = None

    except Exception as e:
        print("[SERVER] Client error:", e)

    finally:
        if current_user:
            with state["lock"]:
                state["online_users"].discard(current_user)
                state["connections"].pop(current_user, None)
                state["conn_locks"].pop(current_user, None)

        try:
            conn.close()
        except Exception:
            pass

        print("[SERVER] Client disconnected:", addr)



def run_server() -> None:
    base_dir = os.path.dirname(os.path.abspath(__file__))

    users_path = os.path.join(base_dir, "users.json")
    inbox_path = os.path.join(base_dir, "inbox.json")

    state: Dict[str, Any] = {
        "user_manager": UserManager(users_path),
        "inbox": MessageStore(file_path=inbox_path),
        "online_users": set(),
        "connections": {},
        "conn_locks": {},
        "lock": threading.Lock(),
    }

    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    s.bind((config.HOST, config.PORT))
    s.listen(100)  # ❗ backlog artırıldı

    print(f"[SERVER] Listening on {config.HOST}:{config.PORT}")

    while True:
        conn, addr = s.accept()
        t = threading.Thread(
            target=client_loop,
            args=(conn, addr, state),
            daemon=True
        )
        t.start()


if __name__ == "__main__":
    run_server()
