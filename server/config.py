# server/config.py

# Sunucu ağ ayarları
HOST = "127.0.0.1"
PORT = 5000

# Socket ayarları
BUFFER_SIZE = 4096

# Steganografi / crypto ayarları
# (Bu ödevde şifre resmin içinden çıktığı için
# aktif olarak kullanılmayabilir ama yapı hazır kalsın)
FERNET_KEY = "CHANGE_ME_IF_NEEDED"

# "Gerçek DB yok" → JSON dosyası DB gibi davranır
USERS_FILE = "users.json"

# Debug çıktıları
DEBUG = True
