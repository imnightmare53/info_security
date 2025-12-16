from __future__ import annotations
# py -m server.server

import base64
from typing import Any, Dict, Optional

from .protocol import REGISTER, LOGIN, LIST_USERS, SEND_MESSAGE, FETCH_MESSAGES, LOGOUT, CLEAR_CHAT
from .user_manager import UserManager
from .stego_handler import decode_password_from_image_bytes
from .crypto_handler import CryptoHandler, derive_des_key_from_password
from .message_store import MessageStore


# ----------------- Dispatcher -----------------
def handle_request(request: Dict[str, Any], server_state: Dict[str, Any]) -> Dict[str, Any]:
    action = (request.get("action") or "").upper()

    if action == REGISTER:
        return handle_register(request, server_state)
    if action == LOGIN:
        return handle_login(request, server_state)
    if action == LIST_USERS:
        return handle_list_users(request, server_state)
    if action == SEND_MESSAGE:
        return handle_send_message(request, server_state)
    if action == FETCH_MESSAGES:
        return handle_fetch_messages(request, server_state)
    if action == LOGOUT:
        return handle_logout(request, server_state)
    if action == CLEAR_CHAT:
        return handle_clear_chat(request, server_state)
    return {"status": "error", "message": f"Unknown action: {action}"}


# ----------------- Helpers -----------------
def _require(req: Dict[str, Any], key: str) -> Optional[str]:
    val = req.get(key)
    if val is None or val == "":
        return None
    return str(val)


def _normalize_password(p: str) -> str:
    """
    LSB decode bazen null byte / satir sonu / bosluk birakabiliyor.
    Client ve server ayni standarda cekmezse sender-key decrypt patlar.
    """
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
        inbox = MessageStore()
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
    except Exception:
        return None

    try:
        password = decode_password_from_image_bytes(image_bytes)
    except Exception:
        return None

    password = _normalize_password(password)
    if not password:
        return None
    return password


# ----------------- Handlers -----------------
def handle_register(req: Dict[str, Any], state: Dict[str, Any]) -> Dict[str, Any]:
    """
    Client: {action: REGISTER, username: str, image_b64: str}
    Server: resimden sifreyi decode eder, user_manager'a kaydeder.
    """
    username = _require(req, "username")
    image_b64 = _require(req, "image_b64")

    if not username or not image_b64:
        return {"status": "error", "message": "Missing username or image_b64"}

    password = _extract_password_from_image_b64(image_b64)
    if password is None:
        return {"status": "error", "message": "Could not decode password from image"}

    um = _get_user_manager(state)

    try:
        um.register(username, password)
    except ValueError as e:
        return {"status": "error", "message": str(e)}
    except Exception:
        return {"status": "error", "message": "Register failed"}

    return {"status": "ok", "message": "Registered"}


def handle_login(req: Dict[str, Any], state: Dict[str, Any]) -> Dict[str, Any]:
    """
    Client: {action: LOGIN, username: str, image_b64: str}
    Server: resimden sifreyi decode eder, credentials check eder.
    """
    username = _require(req, "username")
    image_b64 = _require(req, "image_b64")

    if not username or not image_b64:
        return {"status": "error", "message": "Missing username or image_b64"}

    password = _extract_password_from_image_b64(image_b64)
    if password is None:
        return {"status": "error", "message": "Could not decode password from image"}

    um = _get_user_manager(state)
    try:
        ok = um.check_credentials(username, password)
    except Exception:
        ok = False

    if not ok:
        return {"status": "error", "message": "Invalid credentials"}

    return {"status": "ok", "message": "Login successful"}


def handle_list_users(req: Dict[str, Any], state: Dict[str, Any]) -> Dict[str, Any]:
    """
    Client: {action: LIST_USERS, username: requester}
    Server: tüm kullanıcıları döner, requester hariç, online flag ile.
    """
    requester = _require(req, "username")
    if not requester:
        return {"status": "error", "message": "username required"}

    um = _get_user_manager(state)
    online_snapshot = _get_online_snapshot(state)

    try:
        usernames = sorted(list(um.users.keys()))
    except Exception:
        usernames = []

    result = []
    for u in usernames:
        if u == requester:
            continue
        result.append({"username": u, "online": (u in online_snapshot)})

    return {"status": "ok", "users": result}


def handle_send_message(req: Dict[str, Any], state: Dict[str, Any]) -> Dict[str, Any]:
    """
    Client:
      { action: SEND_MESSAGE, from: str, to: str, payload_b64: str }

    Server:
      1) sender key ile decrypt
      2) receiver key ile encrypt
      3) her zaman inbox'a store (server message id üretir)
    """
    sender = _require(req, "from")
    receiver = _require(req, "to")
    payload_b64 = _require(req, "payload_b64")

    if not sender or not receiver or not payload_b64:
        return {"status": "error", "message": "Missing from/to/payload_b64"}

    um = _get_user_manager(state)

    sender_rec = um.users.get(sender)
    receiver_rec = um.users.get(receiver)
    if not sender_rec or not receiver_rec:
        return {"status": "error", "message": "Sender or receiver not registered"}

    sender_password = _normalize_password(sender_rec.get("password", ""))
    receiver_password = _normalize_password(receiver_rec.get("password", ""))
    if not sender_password or not receiver_password:
        return {"status": "error", "message": "Missing keys for sender/receiver"}

    # base64 decode
    try:
        ct_from_client = base64.b64decode(payload_b64)
    except Exception:
        return {"status": "error", "message": "payload_b64 is not valid base64"}

    # 1) decrypt with sender key
    try:
        sender_key = derive_des_key_from_password(sender_password)
        plaintext = CryptoHandler(sender_key).decrypt(ct_from_client)
    except Exception:
        return {"status": "error", "message": "Decrypt failed (sender key)"}

    # 2) encrypt with receiver key
    try:
        receiver_key = derive_des_key_from_password(receiver_password)
        ct_for_receiver = CryptoHandler(receiver_key).encrypt(plaintext)
        ct_for_receiver_b64 = base64.b64encode(ct_for_receiver).decode("utf-8")
    except Exception:
        return {"status": "error", "message": "Encrypt failed (receiver key)"}

    inbox = _get_inbox(state)

    # ✅ HER ZAMAN STORE + ✅ ID yakala
    try:
        mid = inbox.store(receiver, {"from": sender, "payload_b64": ct_for_receiver_b64})
    except Exception:
        return {"status": "error", "message": "Storing message failed"}

    # store None dönerse (username boş vs.) güvenlik
    if mid is None:
        return {"status": "error", "message": "Storing message failed (no id produced)"}

    return {"status": "ok", "delivered": False, "id": mid, "message": "Stored for delivery"}



def handle_fetch_messages(req: Dict[str, Any], state: Dict[str, Any]) -> Dict[str, Any]:
    """
    Client: {action: FETCH_MESSAGES, username: str}
    Server: o user icin queued mesajlari dondurur ve temizler.
    """
    username = _require(req, "username")
    if not username:
        return {"status": "error", "message": "Missing username"}

    inbox = _get_inbox(state)
    try:
        msgs = inbox.fetch(username)
    except Exception:
        msgs = []

    return {"status": "ok", "messages": msgs}


def handle_logout(req: Dict[str, Any], state: Dict[str, Any]) -> Dict[str, Any]:
    """
    Client: {action: LOGOUT, username: str}
    Server: online set + connections temizler (server.py de yapıyor ama güvenlik ağı).
    """
    username = _require(req, "username")
    if not username:
        return {"status": "error", "message": "Missing username"}

    lock = state.get("lock")
    if lock:
        with lock:
            state.get("online_users", set()).discard(username)
            state.get("connections", {}).pop(username, None)
    else:
        state.get("online_users", set()).discard(username)
        state.get("connections", {}).pop(username, None)

    return {"status": "ok"}

def handle_clear_chat(req: Dict[str, Any], state: Dict[str, Any]) -> Dict[str, Any]:
    username = _require(req, "username")
    peer = _require(req, "peer")
    if not username or not peer:
        return {"status": "error", "message": "Missing username/peer"}

    inbox = _get_inbox(state)
    inbox.clear_with_peer(username, peer)
    return {"status": "ok"}
#py -m server.server