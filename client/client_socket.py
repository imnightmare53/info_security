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
        # timeout: receive_json() tarafinda bloklamayi kontrol eder
        self.sock.settimeout(getattr(config, "SOCKET_TIMEOUT", 15))
        # daha responsive olabilir (opsiyonel)
        try:
            self.sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        except Exception:
            pass

    def connect(self):
        if self.sock is None:
            self._make_socket()
        try:
            self.sock.connect((config.SERVER_IP, config.SERVER_PORT))
            if getattr(config, "DEBUG", False):
                print("[CLIENT] Sunucuya baglanildi.")
        except Exception:
            try:
                self.sock.close()
            except Exception:
                pass
            self.sock = None
            raise

    def close(self):
        try:
            if self.sock:
                self.sock.close()
        except Exception:
            pass
        self.sock = None

    def reconnect(self):
        self.close()
        self._make_socket()
        self.connect()

    def _ensure_connected(self):
        if self.sock is None:
            self._make_socket()
            self.connect()

    # ---------- Framed JSON ----------
    def send_json(self, data: dict):
        """
        4-byte length prefix + utf-8 JSON payload
        NOTE: thread-safety send_lock ile GUI tarafinda saglanmali.
        """
        self._ensure_connected()
        encoded = json.dumps(data, ensure_ascii=False).encode("utf-8")
        length = len(encoded).to_bytes(4, "big")

        try:
            self.sock.sendall(length + encoded)
            return
        except Exception:
            # 1 kere reconnect dene
            self.reconnect()
            self.sock.sendall(length + encoded)

    def receive_json(self):
        """
        Socket'ten 1 adet framed JSON okur.
        - Timeout'ta beklemeye devam eder (partial data kaybolmaz)
        - Baglanti koparsa ConnectionError fırlatır
        - JSON bozuksa ValueError fırlatır
        """
        self._ensure_connected()

        length_data = self._recv_exact(4)
        length = int.from_bytes(length_data, "big")
        if length <= 0 or length > 50_000_000:
            # 50MB üstü saçma -> protokol bozulmuş olabilir
            raise ValueError("Invalid frame length: %d" % length)

        payload = self._recv_exact(length)

        try:
            return json.loads(payload.decode("utf-8"))
        except Exception as e:
            raise ValueError("JSON decode error: %s" % e)

    def _recv_exact(self, n: int) -> bytes:
        """
        Tam n byte okuyana kadar döner.
        Timeout olursa None dönmez; okumaya devam eder.
        Bağlantı koparsa ConnectionError atar.
        """
        data = b""
        buf_size = int(getattr(config, "BUFFER_SIZE", 4096) or 4096)

        while len(data) < n:
            try:
                chunk = self.sock.recv(min(buf_size, n - len(data)))
            except socket.timeout:
                # IMPORTANT: timeout olunca protokol bozma, beklemeye devam et
                continue
            except Exception as e:
                raise ConnectionError("recv failed: %s" % e)

            if not chunk:
                raise ConnectionError("connection closed by peer")

            data += chunk

        return data

    # ---------- Helpers ----------
    def _b64(self, b: bytes) -> str:
        return base64.b64encode(b).decode("utf-8")

    # Bunlar opsiyonel; gui.py yeni mimaride direkt send_json kullanabiliyor.
    def send_register(self, username: str, image_bytes: bytes):
        self.send_json({"action": "REGISTER", "username": username, "image_b64": self._b64(image_bytes)})

    def send_login(self, username: str, image_bytes: bytes):
        self.send_json({"action": "LOGIN", "username": username, "image_b64": self._b64(image_bytes)})

    def send_list_users(self, username: str):
        self.send_json({"action": "LIST_USERS", "username": username})

    def send_logout(self, username: str):
        self.send_json({"action": "LOGOUT", "username": username})

    def send_message(self, from_user: str, to_user: str, payload_b64: str):
        self.send_json({"action": "SEND_MESSAGE", "from": from_user, "to": to_user, "payload_b64": payload_b64})

    def fetch_messages(self, username: str, since_id: int = 0, limit: int = 200):
        self.send_json({"action": "FETCH_MESSAGES", "username": username, "since_id": int(since_id or 0), "limit": int(limit or 200)})
