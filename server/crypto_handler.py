# server/crypto_handler.py
import hashlib
from Crypto.Cipher import DES
from Crypto.Util.Padding import pad, unpad

def derive_des_key_from_password(password: str) -> bytes:
    return hashlib.sha256(password.encode("utf-8")).digest()[:8]

class CryptoHandler:
    def __init__(self, key: bytes):
        if len(key) != 8:
            raise ValueError("DES anahtari 8 byte olmalidir.")
        self.key = key

    def encrypt(self, plaintext: str) -> bytes:
        cipher = DES.new(self.key, DES.MODE_CBC)
        iv = cipher.iv
        ct = cipher.encrypt(pad(plaintext.encode("utf-8"), DES.block_size))
        return iv + ct

    def decrypt(self, ciphertext: bytes) -> str:
        iv = ciphertext[:8]
        ct = ciphertext[8:]
        cipher = DES.new(self.key, DES.MODE_CBC, iv=iv)
        pt = unpad(cipher.decrypt(ct), DES.block_size)
        return pt.decode("utf-8")
