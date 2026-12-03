"""WebSocket para el navegador.

Soporta lo que el juego necesita: mensajes de
texto, ping/pong y cierre.
"""
import base64
import hashlib
import json
import struct

from .protocol import MAX_LINE, ProtocolError

GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


def accept_key(client_key: str) -> str:
    return base64.b64encode(hashlib.sha1((client_key + GUID).encode()).digest()).decode()


def handshake_response(client_key: str) -> bytes:
    return ("HTTP/1.1 101 Switching Protocols\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            f"Sec-WebSocket-Accept: {accept_key(client_key)}\r\n\r\n").encode()


def encode_frame(payload: bytes, opcode: int = 0x1) -> bytes:
    """Trama del servidor (sin máscara)."""
    n = len(payload)
    if n < 126:
        head = struct.pack("!BB", 0x80 | opcode, n)
    elif n < 65536:
        head = struct.pack("!BBH", 0x80 | opcode, 126, n)
    else:
        head = struct.pack("!BBQ", 0x80 | opcode, 127, n)
    return head + payload


def encode_json(msg: dict) -> bytes:
    return encode_frame(json.dumps(msg, separators=(",", ":"), ensure_ascii=False).encode("utf-8"))


def _read_exact(f, n):
    data = f.read(n)
    if data is None or len(data) < n:
        raise EOFError
    return data


def read_ws_messages(f, send_raw):
    """Generador de mensajes (dict) de un cliente WebSocket ya conectado.

    `send_raw(bytes)` se usa para responder ping y cierre.
    """
    buf, buf_opcode = b"", None
    try:
        while True:
            b0, b1 = _read_exact(f, 2)
            fin, opcode = b0 & 0x80, b0 & 0x0F
            masked, n = b1 & 0x80, b1 & 0x7F
            if n == 126:
                n = struct.unpack("!H", _read_exact(f, 2))[0]
            elif n == 127:
                n = struct.unpack("!Q", _read_exact(f, 8))[0]
            if n > MAX_LINE:
                raise ProtocolError("Mensaje demasiado largo")
            if not masked:
                raise ProtocolError("Las tramas del cliente deben ir enmascaradas")
            mask = _read_exact(f, 4)
            data = bytearray(_read_exact(f, n))
            for i in range(n):
                data[i] ^= mask[i % 4]
            data = bytes(data)

            if opcode == 0x8:                          # cierre
                send_raw(encode_frame(data[:2], 0x8))
                return
            if opcode == 0x9:                          # ping -> pong
                send_raw(encode_frame(data, 0xA))
                continue
            if opcode == 0xA:                          # pong
                continue
            if opcode in (0x1, 0x2):
                buf, buf_opcode = data, opcode
            elif opcode == 0x0:
                buf += data
            else:
                raise ProtocolError("Opcode no soportado")
            if not fin:
                continue
            try:
                msg = json.loads(buf.decode("utf-8"))
            except (ValueError, UnicodeDecodeError):
                raise ProtocolError("JSON inválido")
            if not isinstance(msg, dict) or "type" not in msg:
                raise ProtocolError("Cada mensaje debe ser un objeto con campo 'type'")
            yield msg
    except EOFError:
        return
