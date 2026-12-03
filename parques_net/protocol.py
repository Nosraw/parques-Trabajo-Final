"""Formato de cable: un objeto JSON por línea (UTF-8, terminado en \\n) sobre TCP."""
import json

MAX_LINE = 64 * 1024


class ProtocolError(Exception):
    pass


def encode(msg: dict) -> bytes:
    return (json.dumps(msg, separators=(",", ":"), ensure_ascii=False) + "\n").encode("utf-8")


def read_json_lines(f):
    """Generador de mensajes (dict) a partir de un archivo binario con un JSON por línea."""
    while True:
        raw = f.readline(MAX_LINE + 1)
        if not raw:
            return
        if len(raw) > MAX_LINE:
            raise ProtocolError("Mensaje demasiado largo")
        raw = raw.strip()
        if not raw:
            continue
        try:
            msg = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            raise ProtocolError("JSON inválido")
        if not isinstance(msg, dict) or "type" not in msg:
            raise ProtocolError("Cada mensaje debe ser un objeto con campo 'type'")
        yield msg


def read_messages(sock):
    """Generador de mensajes recibidos por un socket TCP; termina al cerrarse."""
    f = sock.makefile("rb")
    try:
        yield from read_json_lines(f)
    finally:
        f.close()
