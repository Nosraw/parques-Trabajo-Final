import base64, json, os, socket, struct, sys, unittest
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from parques_net.server import ParquesServer
from parques_net.websocket import accept_key


class WSClient:
    """Cliente WebSocket mínimo (tramas enmascaradas, como un navegador)."""
    def __init__(self, port):
        self.sock = socket.create_connection(("127.0.0.1", port))
        self.sock.settimeout(10)
        key = base64.b64encode(os.urandom(16)).decode()
        self.sock.sendall((f"GET /ws HTTP/1.1\r\nHost: x\r\nUpgrade: websocket\r\n"
                           f"Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\n"
                           f"Sec-WebSocket-Version: 13\r\n\r\n").encode())
        self.f = self.sock.makefile("rb")
        status = self.f.readline()
        assert b"101" in status, status
        headers = {}
        while True:
            line = self.f.readline().strip()
            if not line: break
            k, _, v = line.decode().partition(":"); headers[k.lower()] = v.strip()
        assert headers["sec-websocket-accept"] == accept_key(key)

    def close(self):
        try: self.sock.shutdown(socket.SHUT_RDWR)       # makefile() mantiene vivo el socket: forzar cierre
        except OSError: pass
        self.f.close(); self.sock.close()

    def send(self, **msg):
        data = json.dumps(msg).encode()
        mask = os.urandom(4)
        n = len(data)
        head = bytes([0x81]) + (bytes([0x80 | n]) if n < 126 else bytes([0x80 | 126]) + struct.pack("!H", n))
        self.sock.sendall(head + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(data)))

    def recv(self):
        b0, b1 = self.f.read(2)
        n = b1 & 0x7F
        if n == 126: n = struct.unpack("!H", self.f.read(2))[0]
        elif n == 127: n = struct.unpack("!Q", self.f.read(8))[0]
        return json.loads(self.f.read(n).decode())

    def recv_type(self, t):
        while True:
            m = self.recv()
            if m["type"] == t: return m


class WebTests(unittest.TestCase):
    def setUp(self):
        self.srv = ParquesServer("127.0.0.1", 0, bot_delay=0); self.srv.start(background=True)
    def tearDown(self): self.srv.stop()

    def http_get(self, path):
        s = socket.create_connection(("127.0.0.1", self.srv.port)); s.settimeout(5)
        s.sendall(f"GET {path} HTTP/1.1\r\nHost: x\r\n\r\n".encode())
        data = b""
        while True:
            chunk = s.recv(65536)
            if not chunk: break
            data += chunk
        s.close(); return data

    def test_sirve_index_y_404(self):
        r = self.http_get("/")
        self.assertIn(b"200 OK", r); self.assertIn(b"Parqu", r)
        self.assertIn(b"404", self.http_get("/nada.html"))
        self.assertIn(b"404", self.http_get("/../server.py"))

    def test_websocket_lobby_y_bots(self):
        w = WSClient(self.srv.port)
        w.send(type="join", name="ana", color="rojo")
        j = w.recv_type("joined")
        self.assertEqual((j["config"]["circuit_len"], j["config"]["lane_start"]), (96, 93))
        w.send(type="add_bot"); w.send(type="start")
        while True:
            u = w.recv_type("update")
            if u["state"]["phase"] != "waiting": break
        self.assertEqual(len(u["state"]["players"]), 2)
        w.close()

    def test_ws_y_tcp_comparten_partida(self):
        from tests.test_server import TestClient
        w = WSClient(self.srv.port); t = TestClient(self.srv.port)
        w.send(type="join", name="web", color="azul"); w.recv_type("joined")
        t.send(type="join", name="tcp", color="verde"); t.next_of("joined")
        u = w.recv_type("update")
        while len(u["state"]["players"]) < 2: u = w.recv_type("update")
        self.assertEqual({p["name"] for p in u["state"]["players"]}, {"web", "tcp"})
        w.close(); t.close()

    def test_reconexion_con_mismo_nombre(self):
        w = WSClient(self.srv.port)
        w.send(type="join", name="ana", color="rojo"); w.recv_type("joined")
        w.send(type="add_bot"); w.send(type="start")
        while w.recv_type("update")["state"]["phase"] == "waiting": pass
        w2 = WSClient(self.srv.port)                       # segundo humano para que no se reinicie
        w2.send(type="join", name="otro", color="verde")
        self.assertIn("en curso", w2.recv_type("error")["message"])
        w.close()
        import time; time.sleep(0.3)
        # no quedan humanos -> la partida se reinicia; probamos reconexión con 2 humanos
        w3 = WSClient(self.srv.port); w3.send(type="join", name="luz", color="amarillo"); w3.recv_type("joined")
        w4 = WSClient(self.srv.port); w4.send(type="join", name="ivo", color="azul"); w4.recv_type("joined")
        w3.send(type="start")
        while w4.recv_type("update")["state"]["phase"] == "waiting": pass
        w3.close(); time.sleep(0.3)
        w5 = WSClient(self.srv.port); w5.send(type="join", name="luz", color="amarillo")
        self.assertEqual(w5.recv_type("joined")["you"], "luz")


if __name__ == "__main__":
    unittest.main(verbosity=2)
