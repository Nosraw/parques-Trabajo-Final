import os, socket, sys, threading, unittest
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from parques_net.protocol import encode, read_messages
from parques_net.server import ParquesServer


class TestClient:
    """Cliente de prueba que juega solo, usando únicamente el protocolo."""
    def __init__(self, port):
        self.sock = socket.create_connection(("127.0.0.1", port))
        self.sock.settimeout(20)
        self.msgs = read_messages(self.sock)
        self.name = None
        self.last_state = None

    def send(self, **m): self.sock.sendall(encode(m))

    def next(self):
        return next(self.msgs)

    def next_of(self, type_):
        while True:
            m = self.next()
            if m["type"] == type_:
                return m

    def play_until_finished(self):
        while True:
            m = self.next()
            if m["type"] != "update":
                continue
            s = self.last_state = m["state"]
            if s["phase"] == "finished":
                return s["winner"]
            if s["phase"] == "first_roll" and self.name in s["first_roll"]["pending"]:
                self.send(type="roll")
            elif s["phase"] == "playing" and s["current"] == self.name:
                if s["step"] == "roll":
                    self.send(type="roll")
                elif s["step"] == "move":
                    mv = m["legal_moves"][0]
                    if mv.get("bonus"):
                        self.send(type="bonus", piece=mv["piece_id"], steps=mv["steps"])
                    else:
                        self.send(type="move", piece=mv["piece_id"], die=mv["die"])

    def close(self):
        try: self.sock.shutdown(socket.SHUT_RDWR)
        except OSError: pass
        self.sock.close()


def make_server():
    srv = ParquesServer("127.0.0.1", 0, bot_delay=0)
    srv.start(background=True)
    return srv


class ServerTests(unittest.TestCase):
    def setUp(self):  self.srv = make_server()
    def tearDown(self): self.srv.stop()

    def test_dos_humanos_juegan_partida_completa(self):
        a, b = TestClient(self.srv.port), TestClient(self.srv.port)
        for c, n, col in ((a, "ana", "amarillo"), (b, "beto", "azul")):
            c.send(type="join", name=n, color=col)
            c.name = c.next_of("joined")["you"]
        a.send(type="start")
        res = {}
        ts = [threading.Thread(target=lambda c=c: res.setdefault(c.name, c.play_until_finished()))
              for c in (a, b)]
        [t.start() for t in ts]; [t.join(30) for t in ts]
        self.assertEqual(res.get("ana"), res.get("beto"))
        self.assertIn(res["ana"], ("ana", "beto"))
        a.close(); b.close()

    def test_dificultad_de_bots_seleccionable_en_lobby(self):
        a = TestClient(self.srv.port)
        a.send(type="join", name="ana", color="rojo")
        a.name = a.next_of("joined")["you"]
        a.next_of("update")  # descarta la actualización inicial del lobby
        a.send(type="set_bot_difficulty", difficulty="extremo")
        update = a.next_of("update")
        self.assertEqual(update["state"]["bot_difficulty"], "extremo")
        ack = a.next_of("bot_difficulty_set")
        self.assertEqual(ack["difficulty"], "extremo")
        a.close()

    def test_humano_contra_bots(self):
        a = TestClient(self.srv.port)
        a.send(type="join", name="ana", color="rojo"); a.name = a.next_of("joined")["you"]
        a.send(type="add_bot"); a.send(type="add_bot"); a.send(type="start")
        winner = a.play_until_finished()
        self.assertTrue(winner == "ana" or winner.startswith("Bot-"))
        a.close()

    def test_bloqueo_de_partida_en_curso(self):
        a, b = TestClient(self.srv.port), TestClient(self.srv.port)
        a.send(type="join", name="ana", color="rojo"); a.next_of("joined")
        a.send(type="add_bot"); a.send(type="start")
        while a.next_of("update")["state"]["phase"] == "waiting":
            pass                                   # esperar a que la partida realmente inicie
        b.send(type="join", name="intruso", color="verde")
        err = b.next_of("error")
        self.assertIn("en curso", err["message"])
        a.close(); b.close()

    def test_errores(self):
        a = TestClient(self.srv.port)
        a.send(type="roll")
        self.assertIn("unirte", a.next_of("error")["message"])
        a.send(type="join", name="ana", color="magenta")
        self.assertIn("Color", a.next_of("error")["message"])
        a.sock.sendall(b"esto no es json\n")
        self.assertIn("JSON", a.next_of("error")["message"])
        a.close()

    def test_color_repetido(self):
        a, b = TestClient(self.srv.port), TestClient(self.srv.port)
        a.send(type="join", name="ana", color="rojo"); a.next_of("joined")
        b.send(type="join", name="beto", color="rojo")
        self.assertIn("color", b.next_of("error")["message"])
        a.close(); b.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)
