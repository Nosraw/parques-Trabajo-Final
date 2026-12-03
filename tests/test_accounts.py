import os, sys, time, unittest
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from parques_db import Database
from parques_net.server import ParquesServer
from tests.test_server import TestClient
from tests.test_web import WSClient


def hacer_servidor(require_login=True, con_db=True):
    db = Database(":memory:", iterations=1000) if con_db else None
    srv = ParquesServer("127.0.0.1", 0, bot_delay=0, db=db, require_login=require_login)
    srv.start(background=True)
    return srv, db


def registrar(port, usuario, clave="secreto1"):
    c = TestClient(port)
    c.send(type="register", username=usuario, password=clave)
    c.next_of("auth_ok")
    c.name = usuario
    return c


class CuentasEnElServidorTests(unittest.TestCase):
    def setUp(self): self.srv, self.db = hacer_servidor()
    def tearDown(self): self.srv.stop(); self.db.close()

    def test_hello_informa_las_condiciones_del_servidor(self):
        c = TestClient(self.srv.port)
        h = c.next_of("hello")
        self.assertEqual((h["accounts"], h["require_login"]), (True, True))
        c.close()

    def test_registro_y_login_por_tcp(self):
        a = registrar(self.srv.port, "ana_01")
        a.close()
        b = TestClient(self.srv.port)
        b.send(type="login", username="ana_01", password="secreto1")
        self.assertEqual(b.next_of("auth_ok")["username"], "ana_01")
        b.close()

    def test_registro_y_login_por_websocket(self):
        w = WSClient(self.srv.port)
        w.send(type="register", username="web_01", password="secreto1")
        self.assertEqual(w.recv_type("auth_ok")["created"], True)
        w.send(type="logout"); w.recv_type("logged_out")
        w.send(type="login", username="web_01", password="secreto1")
        self.assertEqual(w.recv_type("auth_ok")["created"], False)
        w.close()

    def test_errores_de_autenticacion(self):
        c = TestClient(self.srv.port)
        c.send(type="register", username="ab", password="secreto1")
        self.assertIn("usuario", c.next_of("error")["message"].lower())
        c.send(type="register", username="ana_01", password="corta")
        self.assertIn("contraseña", c.next_of("error")["message"].lower())
        c.send(type="login", username="nadie", password="secreto1")
        self.assertIn("incorrectos", c.next_of("error")["message"])
        a = registrar(self.srv.port, "ana_01")
        c.send(type="register", username="ANA_01", password="secreto1")
        self.assertIn("registrado", c.next_of("error")["message"])
        a.close(); c.close()

    def test_la_contrasena_no_aparece_en_ninguna_respuesta(self):
        c = TestClient(self.srv.port)
        c.send(type="register", username="ana_01", password="secreto1")
        resp = c.next_of("auth_ok")
        self.assertNotIn("secreto1", str(resp))
        c.close()

    def test_demasiados_intentos_cierran_la_conexion(self):
        registrar(self.srv.port, "ana_01").close()
        c = TestClient(self.srv.port)
        for _ in range(ParquesServer.MAX_AUTH_FAILURES):
            c.send(type="login", username="ana_01", password="incorrecta")
            c.next_of("error")
        c.send(type="login", username="ana_01", password="secreto1")      # ni la correcta pasa ya
        self.assertIn("Demasiados", c.next_of("error")["message"])
        with self.assertRaises(Exception):
            while True: c.next()
        c.close()

    def test_sin_iniciar_sesion_no_se_puede_jugar(self):
        c = TestClient(self.srv.port)
        c.send(type="join", name="invitado", color="rojo")
        self.assertIn("iniciar sesión", c.next_of("error")["message"])
        c.close()

    def test_con_sesion_el_nombre_en_la_mesa_es_el_usuario(self):
        a = registrar(self.srv.port, "ana_01")
        a.send(type="join", name="otro_nombre", color="rojo")
        self.assertEqual(a.next_of("joined")["you"], "ana_01")
        a.close()

    def test_no_se_puede_cerrar_sesion_ni_cambiar_de_cuenta_en_partida(self):
        a = registrar(self.srv.port, "ana_01")
        a.send(type="join", name="x", color="rojo"); a.next_of("joined")
        a.send(type="logout")
        self.assertIn("durante una partida", a.next_of("error")["message"])
        a.send(type="login", username="ana_01", password="secreto1")
        self.assertIn("durante una partida", a.next_of("error")["message"])
        a.close()

    def test_el_mismo_usuario_no_puede_sentarse_dos_veces(self):
        a = registrar(self.srv.port, "ana_01")
        a.send(type="join", name="x", color="rojo"); a.next_of("joined")
        b = TestClient(self.srv.port)
        b.send(type="login", username="ana_01", password="secreto1"); b.next_of("auth_ok")
        b.send(type="join", name="x", color="azul")
        self.assertIn("uso", b.next_of("error")["message"])
        a.close(); b.close()


class InvitadosTests(unittest.TestCase):
    def test_invitado_permitido_si_no_se_exige_sesion(self):
        srv, db = hacer_servidor(require_login=False)
        try:
            c = TestClient(srv.port)
            c.send(type="join", name="invitado", color="rojo")
            self.assertEqual(c.next_of("joined")["you"], "invitado")
            c.close()
        finally: srv.stop(); db.close()

    def test_un_invitado_no_puede_usar_el_nombre_de_un_usuario_registrado(self):
        srv, db = hacer_servidor(require_login=False)
        try:
            registrar(srv.port, "ana_01").close()
            c = TestClient(srv.port)
            c.send(type="join", name="ana_01", color="rojo")
            self.assertIn("registrado", c.next_of("error")["message"])
            c.close()
        finally: srv.stop(); db.close()

    def test_sin_base_de_datos_todo_sigue_funcionando_como_antes(self):
        srv, _ = hacer_servidor(con_db=False)
        try:
            c = TestClient(srv.port)
            self.assertEqual(c.next_of("hello")["accounts"], False)
            c.send(type="register", username="ana_01", password="secreto1")
            self.assertIn("no están habilitadas", c.next_of("error")["message"])
            c.send(type="ranking")
            self.assertIn("no están habilitadas", c.next_of("error")["message"])
            c.send(type="join", name="invitado", color="rojo")
            self.assertEqual(c.next_of("joined")["you"], "invitado")
            c.close()
        finally: srv.stop()


class RegistroDePartidasTests(unittest.TestCase):
    def setUp(self): self.srv, self.db = hacer_servidor()
    def tearDown(self): self.srv.stop(); self.db.close()

    def jugar_contra_bots(self, usuario, bots=2):
        a = registrar(self.srv.port, usuario)
        a.send(type="join", name="x", color="rojo"); a.next_of("joined")
        for _ in range(bots): a.send(type="add_bot")
        a.send(type="start")
        ganador = a.play_until_finished()
        return a, ganador

    def esperar_registro(self, n=1):
        for _ in range(100):
            if self.db._conn.execute("SELECT COUNT(*) FROM games").fetchone()[0] >= n: return
            time.sleep(0.05)

    def test_una_partida_terminada_queda_registrada(self):
        a, ganador = self.jugar_contra_bots("ana_01")
        self.esperar_registro()
        s = self.db.user_stats("ana_01")
        self.assertEqual((s["games"], s["wins"]), (1, int(ganador == "ana_01")))
        fila = self.db._conn.execute("SELECT num_players, winner_name, turns, bot_difficulty FROM games").fetchone()
        self.assertEqual((fila["num_players"], fila["winner_name"]), (3, ganador))
        self.assertGreater(fila["turns"], 0)
        self.assertEqual(fila["bot_difficulty"], "medio")
        a.close()

    def test_los_bots_se_marcan_y_no_cuentan_como_usuarios(self):
        a, _ = self.jugar_contra_bots("ana_01")
        self.esperar_registro()
        filas = self.db._conn.execute("SELECT name, user_id, is_bot FROM game_players ORDER BY seat").fetchall()
        self.assertEqual(sorted(f["is_bot"] for f in filas), [0, 1, 1])
        self.assertEqual([f["user_id"] is None for f in filas].count(False), 1)
        self.assertEqual(len(self.db.ranking()), 1)
        a.close()

    def test_los_eventos_de_captura_alimentan_las_estadisticas(self):
        a, _ = self.jugar_contra_bots("ana_01", bots=3)
        self.esperar_registro()
        total_cap = self.db._conn.execute("SELECT SUM(captures), SUM(captured) FROM game_players").fetchone()
        self.assertEqual(total_cap[0], total_cap[1])           # cada captura tiene un capturador y una víctima
        a.close()

    def test_el_cliente_recibe_el_evento_de_partida_guardada(self):
        a = registrar(self.srv.port, "ana_01")
        a.send(type="join", name="x", color="rojo"); a.next_of("joined")
        a.send(type="add_bot"); a.send(type="start")
        vistos = []
        while True:
            m = a.next()
            if m["type"] != "update": continue
            vistos += [e["type"] for e in m["events"]]
            s = m["state"]
            if s["phase"] == "finished": break
            if s["phase"] == "first_roll" and "ana_01" in s["first_roll"]["pending"]: a.send(type="roll")
            elif s["phase"] == "playing" and s["current"] == "ana_01":
                if s["step"] == "roll": a.send(type="roll")
                elif s["step"] == "move":
                    mv = m["legal_moves"][0]
                    if mv.get("bonus"): a.send(type="bonus", piece=mv["piece_id"], steps=mv["steps"])
                    else: a.send(type="move", piece=mv["piece_id"], die=mv["die"])
        self.assertIn("win", vistos); self.assertIn("game_recorded", vistos)
        a.close()

    def test_una_partida_abandonada_no_se_registra(self):
        a = registrar(self.srv.port, "ana_01")
        a.send(type="join", name="x", color="rojo"); a.next_of("joined")
        a.send(type="add_bot"); a.send(type="start")
        time.sleep(0.2); a.close(); time.sleep(0.3)
        self.assertEqual(self.db._conn.execute("SELECT COUNT(*) FROM games").fetchone()[0], 0)

    def test_dos_partidas_seguidas_se_registran_por_separado(self):
        a, _ = self.jugar_contra_bots("ana_01")
        self.esperar_registro(1)
        a.send(type="new_game"); a.next_of("reset")
        a.send(type="join", name="x", color="rojo"); a.next_of("joined")
        a.send(type="add_bot"); a.send(type="start")
        a.play_until_finished(); self.esperar_registro(2)
        self.assertEqual(self.db.user_stats("ana_01")["games"], 2)
        a.close()


class ConsultasTests(unittest.TestCase):
    def setUp(self):
        self.srv, self.db = hacer_servidor()
        ana, beto = self.db.register("ana_01", "secreto1")["id"], self.db.register("beto_1", "secreto1")["id"]
        from tests.test_db import partida
        for g in ("ana_01", "ana_01", "beto_1"):
            self.db.record_game(partida(g, [("ana_01", ana), ("beto_1", beto)]))
        self.c = registrar(self.srv.port, "cami_1")
    def tearDown(self): self.c.close(); self.srv.stop(); self.db.close()

    def test_ranking_es_publico_y_no_exige_estar_en_una_partida(self):
        self.c.send(type="ranking", limit=5)
        rows = self.c.next_of("ranking")["rows"]
        self.assertEqual([r["username"] for r in rows], ["ana_01", "beto_1"])

    def test_estadisticas_de_otro_usuario_y_de_si_mismo(self):
        self.c.send(type="stats", username="ana_01")
        s = self.c.next_of("stats")
        self.assertEqual((s["username"], s["games"], s["wins"]), ("ana_01", 3, 2))
        self.c.send(type="stats")                                   # sin usuario: el de la sesión
        self.assertEqual(self.c.next_of("stats")["username"], "cami_1")

    def test_estadisticas_sin_sesion_ni_usuario(self):
        d = TestClient(self.srv.port)
        d.send(type="stats")
        self.assertIn("Indica un usuario", d.next_of("error")["message"])
        d.send(type="stats", username="fantasma")
        self.assertIn("No existe", d.next_of("error")["message"])
        d.close()

    def test_historial(self):
        self.c.send(type="history", username="ana_01", limit=2)
        h = self.c.next_of("history")
        self.assertEqual((h["username"], len(h["games"])), ("ana_01", 2))

    def test_probabilidad_con_y_sin_rivales(self):
        self.c.send(type="win_probability", username="ana_01")
        p = self.c.next_of("win_probability")
        self.assertEqual(p["players"], 4)
        self.assertGreater(p["probability"], 0.25)
        self.c.send(type="win_probability", username="ana_01", opponents=["beto_1"])
        self.assertEqual(self.c.next_of("win_probability")["players"], 2)

    def test_parametros_invalidos(self):
        self.c.send(type="ranking", limit="mucho")
        self.assertIn("número", self.c.next_of("error")["message"])
        self.c.send(type="win_probability", username="ana_01", opponents="beto_1")
        self.assertIn("lista", self.c.next_of("error")["message"])
        self.c.send(type="win_probability", username="ana_01", opponents=["a", "b", "c", "d"])
        self.assertIn("lista", self.c.next_of("error")["message"])
        self.c.send(type="win_probability", username="ana_01", players="4")
        self.assertIn("entero", self.c.next_of("error")["message"])

    def test_el_limite_se_acota(self):
        self.c.send(type="ranking", limit=100000)
        self.assertLessEqual(len(self.c.next_of("ranking")["rows"]), 50)


if __name__ == "__main__":
    unittest.main(verbosity=2)
