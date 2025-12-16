# client/client_socket.py
import socket
import json
import base64
from . import config


class ClientSocket:
    def __init__(self):
        self.sock = None
        self._make_socket()

    def _make_socket(self):
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.settimeout(getattr(config, "SOCKET_TIMEOUT", 15))

    def connect(self):
        # connect birden fazla kez çağrılabilir
        if self.sock is None:
            self._make_socket()

        try:
            self.sock.connect((config.SERVER_IP, config.SERVER_PORT))
            if getattr(config, "DEBUG", False):
                print("[CLIENT] Sunucuya baglanildi.")
        except Exception:
            # connect başarısızsa socket'i kapatıp yeniden oluştur
            try:
                self.sock.close()
            except Exception:
                pass
            self.sock = None
            raise

    def reconnect(self):
        try:
            if self.sock:
                self.sock.close()
        except Exception:
            pass
        self.sock = None
        self._make_socket()
        self.connect()

    def _ensure_connected(self):
        if self.sock is None:
            self._make_socket()
            self.connect()

    def send_json(self, data: dict):
        self._ensure_connected()
        encoded = json.dumps(data, ensure_ascii=False).encode("utf-8")
        length = len(encoded).to_bytes(4, "big")
        try:
            self.sock.sendall(length + encoded)
        except Exception:
            # bağlantı koptuysa
            raise

    def receive_json(self):
        self._ensure_connected()
        length_data = self._recv_exact(4)
        if not length_data:
            return None
        length = int.from_bytes(length_data, "big")
        payload = self._recv_exact(length)
        if not payload:
            return None
        return json.loads(payload.decode("utf-8"))

    def _recv_exact(self, n: int):
        data = b""
        while len(data) < n:
            try:
                chunk = self.sock.recv(min(config.BUFFER_SIZE, n - len(data)))
            except socket.timeout:
                return None
            except Exception:
                return None

            if not chunk:
                return None
            data += chunk
        return data

    def _b64(self, b: bytes) -> str:
        return base64.b64encode(b).decode("utf-8")

    # ---------------- REGISTER ----------------
    def send_register(self, username: str, image_bytes: bytes):
        self.send_json({
            "action": "REGISTER",
            "username": username,
            "image_b64": self._b64(image_bytes)
        })

    # ---------------- LOGIN ----------------
    def send_login(self, username: str, image_bytes: bytes):
        self.send_json({
            "action": "LOGIN",
            "username": username,
            "image_b64": self._b64(image_bytes)
        })

    # ---------------- LIST USERS ----------------
    def send_list_users(self, username: str):
        self.send_json({
            "action": "LIST_USERS",
            "username": username
        })

    # ---------------- LOGOUT ----------------
    def send_logout(self, username: str):
        self.send_json({
            "action": "LOGOUT",
            "username": username
        })

    # ---------------- SEND MESSAGE ----------------
    def send_message(self, from_user: str, to_user: str, payload_b64: str):
        # payload_b64 zaten base64(IV+CT)
        self.send_json({
            "action": "SEND_MESSAGE",
            "from": from_user,
            "to": to_user,
            "payload_b64": payload_b64
        })

    # ---------------- FETCH MESSAGES ----------------
    def fetch_messages(self, username: str):
        self.send_json({
            "action": "FETCH_MESSAGES",
            "username": username
        })
