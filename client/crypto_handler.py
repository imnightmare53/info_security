import hashlib
from Crypto.Cipher import DES
from Crypto.Util.Padding import pad, unpad


def derive_des_key_from_password(password: str) -> bytes:
    """
    Paroladan 8 byte DES key türetir.
    Deterministik olmalı ki client ve server aynı key'i üretsin.
    """
    if password is None:
        password = ""
    digest = hashlib.sha256(password.encode("utf-8")).digest()
    return digest[:8]  # DES key 8 byte


class CryptoHandler:
    def __init__(self, key: bytes):
        if len(key) != 8:
            raise ValueError("DES anahtari 8 byte olmali.")
        self.key = key

    def encrypt(self, plaintext: str) -> bytes:
        cipher = DES.new(self.key, DES.MODE_CBC)
        iv = cipher.iv
        padded = pad(plaintext.encode("utf-8"), DES.block_size)
        ct = cipher.encrypt(padded)
        return iv + ct  # IV(8) + CT

    def decrypt(self, ciphertext: bytes) -> str:
        iv = ciphertext[:8]
        ct = ciphertext[8:]
        cipher = DES.new(self.key, DES.MODE_CBC, iv)
        pt = unpad(cipher.decrypt(ct), DES.block_size)
        return pt.decode("utf-8")
