from PIL import Image

END_MARK = "###"

def encode_rgb(image_path, message, output_path):
    """
    message'i LSB ile image_path icindeki resme gomup output_path'e PNG olarak kaydeder.
    """
    img = Image.open(image_path).convert("RGB")
    pixels = img.load()

    message = message + END_MARK
    bits = "".join(format(ord(c), "08b") for c in message)
    bit_index = 0

    w, h = img.size

    for y in range(h):
        for x in range(w):
            if bit_index >= len(bits):
                img.save(output_path, format="PNG")
                return

            r, g, b = pixels[x, y]

            if bit_index < len(bits):
                r = (r & ~1) | int(bits[bit_index])
                bit_index += 1
            if bit_index < len(bits):
                g = (g & ~1) | int(bits[bit_index])
                bit_index += 1
            if bit_index < len(bits):
                b = (b & ~1) | int(bits[bit_index])
                bit_index += 1

            pixels[x, y] = (r, g, b)

    img.save(output_path, format="PNG")


def decode_rgb(image_path):
    """
    LSB ile gomulmus mesajı okur ve END_MARK gorunce durur.
    """
    img = Image.open(image_path).convert("RGB")
    pixels = img.load()
    w, h = img.size

    bits = []
    for y in range(h):
        for x in range(w):
            r, g, b = pixels[x, y]
            bits.append(str(r & 1))
            bits.append(str(g & 1))
            bits.append(str(b & 1))

    # 8-bitlik parcalara ayir
    chars = []
    for i in range(0, len(bits), 8):
        byte = bits[i:i+8]
        if len(byte) < 8:
            break
        ch = chr(int("".join(byte), 2))
        chars.append(ch)

        # marker kontrol
        if "".join(chars).endswith(END_MARK):
            msg = "".join(chars)
            return msg[:-len(END_MARK)]

    return "".join(chars)
