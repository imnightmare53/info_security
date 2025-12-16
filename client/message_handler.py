# message_handler.py
import json
from client_socket import ClientSocket
from crypto_handler import CryptoHandler, password_to_des_key
import config


class MessageHandler:
    def __init__(self, username: str, password: str):
        """
        username → kullanıcı adı
        password → DES key üretmek için kullanılır
        """
        self.username = username
        self.password = password
        self.des_key = password_to_des_key(password)
        self.crypto = CryptoHandler(self.des_key)

        # Socket bağlantısı
        self.socket = ClientSocket()
        self.socket.connect()

    # ============================================================
    # MESAJ GÖNDERME
    # ============================================================
    def send_message(self, receiver: str, plaintext: str):
        """
        GUI'den mesaj geldiğinde:
        1. DES ile şifreler
        2. JSON paketi halinde sunucuya gönderir
        """

        encrypted_bytes = self.crypto.encrypt(plaintext)

        data = {
            "type": "send_message",
            "from": self.username,
            "to": receiver,
            "ciphertext": encrypted_bytes.hex()  # JSON için hex format
        }

        self.socket.send_json(data)

    # ============================================================
    # SUNUCUDAN MESAJ ALMA
    # ============================================================
    def poll_messages(self):
        """
        Sunucudan mesaj olup olmadığını kontrol eder.
        Sunucu 'incoming_message' paket yollarsa decrypt eder.

        GUI, bu fonksiyonu kendi timer'ıyla düzenli olarak çağırır.
        """

        try:
            packet = self.socket.receive_json()
        except:
            return None  # Sunucu şu an bir şey göndermiyor

        if not packet:
            return None

        if packet["type"] == "incoming_message":
            sender = packet["from"]
            ciphertext_hex = packet["ciphertext"]

            ciphertext = bytes.fromhex(ciphertext_hex)
            plaintext = self.crypto.decrypt(ciphertext)

            return {
                "from": sender,
                "text": plaintext
            }

        # bilinmeyen paket
        return None

    # ============================================================
    # SUNUCUDAN AKTİF KULLANICI LİSTESİ İSTEME
    # ============================================================
    def request_user_list(self):
        """
        Sunucudan aktif kullanıcı listesini ister.
        """
        data = {
            "type": "request_user_list",
            "username": self.username
        }

        self.socket.send_json(data)

        response = self.socket.receive_json()
        if response and response["type"] == "user_list":
            return response["users"]

        return []

    # ============================================================
    # BAĞLANTIYI KAPATMA
    # ============================================================
    def disconnect(self):
        """
        İleride kullanılabilir.
        """
        try:
            self.socket.sock.close()
        except:
            pass