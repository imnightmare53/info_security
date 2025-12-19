from __future__ import annotations

import base64
from typing import Any, Dict, Optional

from .protocol import (
    REGISTER, LOGIN, LIST_USERS, SEND_MESSAGE,
    FETCH_MESSAGES, LOGOUT, CLEAR_CHAT
)

from .user_manager import UserManager
from .stego_handler import decode_password_from_image_bytes
from .crypto_handler import CryptoHandler, derive_des_key_from_password
from .message_store import MessageStore


# ============================================================
# CENTRAL DISPATCH (req_id echo burada yapılıyor)
# ============================================================

def handle_request(request: Dict[str, Any], server_state: Dict[str, Any]) -> Dict[str, Any]:
    action = (request.get("action") or "").upper()
    req_id = request.get("req_id")   # 👈 client’tan gelen

    if action == REGISTER:
        resp = handle_register(request, server_state)
    elif action == LOGIN:
        resp = handle_login(request, server_state)
    elif action == LIST_USERS:
        resp = handle_list_users(request, server_state)
    elif action == SEND_MESSAGE:
        resp = handle_send_message(request, server_state)
    elif action == FETCH_MESSAGES:
        resp = handle_fetch_messages(request, server_state)
    elif action == LOGOUT:
        resp = handle_logout(request, server_state)
    elif action == CLEAR_CHAT:
        resp = handle_clear_chat(request, server_state)
    else:
        resp = {
            "status": "error",
            "code": "UNKNOWN_ACTION",
            "message": f"Unknown action: {action}"
        }

    # 🔑 KRİTİK: req_id echo (RPC uyumu)
    if req_id is not None and isinstance(resp, dict):
        resp["req_id"] = req_id

    return resp


# ============================================================
# HELPERS
# ============================================================

def _require(req: Dict[str, Any], key: str) -> Optional[str]:
    val = req.get(key)
    if val is None or val == "":
        return None
    return str(val)


def _normalize_password(p: str) -> str:
    return (p or "").replace("\x00", "").replace("\r", "").replace("\n", "").strip()


def _get_user_manager(state: Dict[str, Any]) -> UserManager:
    um = state.get("user_manager")
    if um is None:
        um = UserManager()
        state["user_manager"] = um
    return um


def _get_inbox(state: Dict[str, Any]) -> MessageStore:
    inbox = state.get("inbox")
    if inbox is None:
        inbox = MessageStore(file_path="inbox.json")
        state["inbox"] = inbox
    return inbox


def _get_online_snapshot(state: Dict[str, Any]) -> set:
    lock = state.get("lock")
    if lock:
        with lock:
            return set(state.get("online_users", set()))
    return set(state.get("online_users", set()))


def _extract_password_from_image_b64(image_b64: str) -> Optional[str]:
    try:
        image_bytes = base64.b64decode(image_b64)
        password = decode_password_from_image_bytes(image_bytes)
        return _normalize_password(password)
    except Exception:
        return None


# ============================================================
# HANDLERS
# ============================================================

def handle_register(req: Dict[str, Any], state: Dict[str, Any]) -> Dict[str, Any]:
    username = (_require(req, "username") or "").strip()
    image_b64 = _require(req, "image_b64")

    if not username or not image_b64:
        return {"status": "error", "code": "BAD_REQUEST"}

    password = _extract_password_from_image_b64(image_b64)
    if not password:
        return {"status": "error", "code": "DECODE_FAILED"}

    um = _get_user_manager(state)
    try:
        um.register(username, password)
        return {"status": "ok"}
    except ValueError as e:
        return {"status": "error", "code": "USERNAME_TAKEN", "message": str(e)}
    except Exception:
        return {"status": "error", "code": "REGISTER_FAILED"}


def handle_login(req: Dict[str, Any], state: Dict[str, Any]) -> Dict[str, Any]:
    username = (_require(req, "username") or "").strip()
    image_b64 = _require(req, "image_b64")

    if not username or not image_b64:
        return {"status": "error", "code": "BAD_REQUEST"}

    password = _extract_password_from_image_b64(image_b64)
    if not password:
        return {"status": "error", "code": "DECODE_FAILED"}

    um = _get_user_manager(state)
    if not um.check_credentials(username, password):
        return {"status": "error", "code": "INVALID_CREDENTIALS"}

    # online user ekleme
    state.setdefault("online_users", set()).add(username)
    return {"status": "ok"}


def handle_list_users(req: Dict[str, Any], state: Dict[str, Any]) -> Dict[str, Any]:
    requester = (_require(req, "username") or "").strip()
    if not requester:
        return {"status": "error", "code": "BAD_REQUEST"}

    um = _get_user_manager(state)
    online = _get_online_snapshot(state)

    users = []
    for u in um.users.keys():
        if u != requester:
            users.append({
                "username": u,
                "online": u in online
            })

    return {"status": "ok", "users": users}

def handle_send_message(req: Dict[str, Any], state: Dict[str, Any]) -> Dict[str, Any]:
    sender = (_require(req, "from") or "").strip()
    receiver = (_require(req, "to") or "").strip()
    payload_b64 = _require(req, "payload_b64")
    client_msg_id = _require(req, "client_msg_id")  # ✅ client-side dedup id (optional)

    if not sender or not receiver or not payload_b64:
        return {"status": "error", "code": "BAD_REQUEST"}

    um = _get_user_manager(state)
    inbox = _get_inbox(state)

    if sender not in um.users or receiver not in um.users:
        return {"status": "error", "code": "NOT_REGISTERED"}

    try:
        sender_pw = _normalize_password(um.users[sender]["password"])
        receiver_pw = _normalize_password(um.users[receiver]["password"])

        # 1) sender key ile decrypt (client payload'u sender key ile encryptli)
        plaintext = CryptoHandler(
            derive_des_key_from_password(sender_pw)
        ).decrypt(base64.b64decode(payload_b64))

        # 2) receiver için encrypt
        ct_for_receiver = CryptoHandler(
            derive_des_key_from_password(receiver_pw)
        ).encrypt(plaintext)
        ct_for_receiver_b64 = base64.b64encode(ct_for_receiver).decode("utf-8")

        # 3) ✅ true chat log: iki tarafa da kaydet
        # receiver kopyası (receiver key ile encryptli)
        mid_receiver = inbox.store(receiver, {
            "from": sender,
            "to": receiver,
            "payload_b64": ct_for_receiver_b64,
            "client_msg_id": client_msg_id
        })

        # sender kopyası (sender kendi key'iyle decrypt edebilsin diye orijinal payload_b64)
        mid_sender = inbox.store(sender, {
            "from": sender,
            "to": receiver,
            "payload_b64": payload_b64,
            "client_msg_id": client_msg_id
        })

        # 4) ✅ Online ise anında PUSH (incoming)
        try:
            safe_push = state.get("safe_send_to_user")
            if callable(safe_push):
                safe_push(state, receiver, {
                    "type": "PUSH_MESSAGE",
                    "id": mid_receiver,
                    "from": sender,
                    "to": receiver,
                    "payload_b64": ct_for_receiver_b64,
                    "client_msg_id": client_msg_id
                })
        except Exception:
            # push başarısız olsa bile mesaj inbox'ta duruyor (poll ile gelir)
            pass

        return {"status": "ok", "id": mid_receiver, "id_sender": mid_sender}

    except Exception:
        return {"status": "error", "code": "SEND_FAILED"}




def handle_fetch_messages(req: Dict[str, Any], state: Dict[str, Any]) -> Dict[str, Any]:
    username = (_require(req, "username") or "").strip()
    if not username:
        return {"status": "error", "code": "BAD_REQUEST"}

    since_id = int(req.get("since_id", 0))
    limit = int(req.get("limit", 200))

    inbox = _get_inbox(state)
    msgs = inbox.peek_since(username, since_id=since_id, limit=limit)

    return {"status": "ok", "messages": msgs}


def handle_logout(req: Dict[str, Any], state: Dict[str, Any]) -> Dict[str, Any]:
    username = (_require(req, "username") or "").strip()
    if not username:
        return {"status": "error", "code": "BAD_REQUEST"}

    state.setdefault("online_users", set()).discard(username)
    return {"status": "ok"}


def handle_clear_chat(req: Dict[str, Any], state: Dict[str, Any]) -> Dict[str, Any]:
    username = (_require(req, "username") or "").strip()
    peer = (_require(req, "peer") or "").strip()

    if not username or not peer:
        return {"status": "error", "code": "BAD_REQUEST"}

    inbox = _get_inbox(state)
    inbox.clear_with_peer(username, peer)
    return {"status": "ok"}


#py -m server.server