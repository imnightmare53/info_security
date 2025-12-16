# server/stego_handler.py
from PIL import Image
from io import BytesIO

END_MARK = "###"

def decode_password_from_image_bytes(image_bytes: bytes) -> str:
    """
    Client'taki encode_rgb ile LSB'ye gomulen mesaji (parolayi) bytes uzerinden okur.
    END_MARK gorunce durur.
    """
    img = Image.open(BytesIO(image_bytes)).convert("RGB")
    pixels = img.load()
    w, h = img.size

    bits = []
    for y in range(h):
        for x in range(w):
            r, g, b = pixels[x, y]
            bits.append(str(r & 1))
            bits.append(str(g & 1))
            bits.append(str(b & 1))

    chars = []
    for i in range(0, len(bits), 8):
        byte = bits[i:i+8]
        if len(byte) < 8:
            break

        ch = chr(int("".join(byte), 2))
        chars.append(ch)

        # marker kontrol (client ile ayni mantik)
        if "".join(chars).endswith(END_MARK):
            msg = "".join(chars)
            return msg[:-len(END_MARK)]

    return ""  # marker bulunmazsa bos don
