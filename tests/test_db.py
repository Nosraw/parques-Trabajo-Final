import os, sqlite3, sys, tempfile, unittest
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from parques_db import AuthError, Database, NotFoundError
from parques_db import stats


def nueva_db(**kw):
    return Database(":memory:", iterations=1000, **kw)


def partida(winner, jugadores, **extra):
    """Registro mínimo de una partida. `jugadores`: lista de (nombre, user_id)."""
    colores = ["amarillo", "verde", "rojo", "azul"]
    return {"started_at": "2026-12-02T10:00:00+00:00", "finished_at": "2026-12-02T10:20:00+00:00",
            "duration_s": 1200.0, "turns": 80, "bot_difficulty": "medio", "winner_name": winner,
            "winner_user_id": dict(jugadores).get(winner),
            "players": [{"seat": i, "name": n, "user_id": uid, "is_bot": uid is None, "color": colores[i],
                         "won": n == winner, "pieces_home": 4 if n == winner else 1,
                         "captures": extra.get("captures", 2), "captured": 1, "turns": 20}
                        for i, (n, uid) in enumerate(jugadores)]}


class EstadisticaPuraTests(unittest.TestCase):
    def test_wilson_sin_partidas_es_todo_el_rango(self):
        self.assertEqual(stats.wilson_interval(0, 0), (0.0, 1.0))

    def test_wilson_contiene_la_tasa_y_se_estrecha_con_mas_datos(self):
        lo1, hi1 = stats.wilson_interval(5, 10)
        lo2, hi2 = stats.wilson_interval(50, 100)
        self.assertTrue(lo1 < 0.5 < hi1 and lo2 < 0.5 < hi2)
        self.assertLess(hi2 - lo2, hi1 - lo1)
        self.assertTrue(0.0 <= lo1 and hi1 <= 1.0)

    def test_suavizado_sin_partidas_es_el_azar(self):
        self.assertAlmostEqual(stats.smoothed_rate(0, 0, 0.25), 0.25)

    def test_suavizado_se_acerca_a_la_tasa_real_con_muchas_partidas(self):
        self.assertAlmostEqual(stats.smoothed_rate(90, 100, 0.25), (90 + 5 * 0.25) / 105)
        self.assertGreater(stats.smoothed_rate(90, 100, 0.25), stats.smoothed_rate(9, 10, 0.25) - 0.1)

    def test_mesa_igual_da_azar(self):
        self.assertAlmostEqual(stats.table_probability(1000, [1000, 1000, 1000]), 0.25)
        self.assertAlmostEqual(stats.table_probability(1000, [1000]), 0.5)

    def test_mejor_calificacion_mas_probabilidad(self):
        self.assertGreater(stats.table_probability(1200, [1000] * 3), 0.25)
        self.assertLess(stats.table_probability(800, [1000] * 3), 0.25)

    def test_elo_es_de_suma_cero_y_el_ganador_sube(self):
        r = {1: 1000.0, 2: 1000.0, 3: 1000.0, 4: 1000.0}
        stats.elo_update(r, [1, 2, 3, 4], 0)
        self.assertGreater(r[1], 1000)
        self.assertTrue(all(r[i] < 1000 for i in (2, 3, 4)))
        self.assertAlmostEqual(sum(r.values()), 4000.0)

    def test_elo_ignora_a_los_no_registrados(self):
        r = {1: 1000.0}
        stats.elo_update(r, [1, None, None], 1)          # gana un bot
        self.assertLess(r[1], 1000)
        self.assertEqual(list(r), [1])

    def test_el_favorito_que_pierde_baja_mas(self):
        r = {1: 1200.0, 2: 1000.0}
        stats.elo_update(r, [1, 2], 1)
        self.assertLess(r[1], 1200 - 16)

    def test_rachas(self):
        self.assertEqual(stats.streaks([True, True, False, True, True, True]), (2, 3))
        self.assertEqual(stats.streaks([False, True]), (0, 1))
        self.assertEqual(stats.streaks([]), (0, 0))


class CuentasTests(unittest.TestCase):
    def setUp(self): self.db = nueva_db()

    def test_registro_y_login(self):
        u = self.db.register("ana_01", "secreto1")
        self.assertEqual(self.db.authenticate("ana_01", "secreto1"), u)

    def test_el_usuario_no_distingue_mayusculas_y_conserva_el_nombre_original(self):
        self.db.register("Ana_01", "secreto1")
        self.assertEqual(self.db.authenticate("ANA_01", "secreto1")["username"], "Ana_01")
        with self.assertRaises(AuthError): self.db.register("ana_01", "otraclave")

    def test_contrasena_incorrecta_o_usuario_inexistente_dan_el_mismo_error(self):
        self.db.register("ana_01", "secreto1")
        with self.assertRaises(AuthError) as a: self.db.authenticate("ana_01", "mala-clave")
        with self.assertRaises(AuthError) as b: self.db.authenticate("nadie", "mala-clave")
        self.assertEqual(str(a.exception), str(b.exception))

    def test_validacion_de_usuario_y_contrasena(self):
        for usuario in ("ab", "x" * 21, "con espacio", "a;DROP", "", None, 5):
            with self.subTest(usuario=usuario), self.assertRaises(AuthError):
                self.db.register(usuario, "secreto1")
        for clave in ("corta", "x" * 129, "", None):
            with self.subTest(clave=clave), self.assertRaises(AuthError):
                self.db.register("usuario1", clave)

    def test_la_contrasena_no_se_guarda_en_claro(self):
        self.db.register("ana_01", "secreto1")
        fila = self.db._conn.execute("SELECT salt, pw_hash FROM users").fetchone()
        self.assertNotIn(b"secreto1", bytes(fila["pw_hash"]) + bytes(fila["salt"]))
        self.assertEqual(len(fila["pw_hash"]), 32)

    def test_cada_usuario_tiene_su_propia_sal(self):
        self.db.register("ana_01", "secreto1"); self.db.register("beto_1", "secreto1")
        filas = self.db._conn.execute("SELECT salt, pw_hash FROM users").fetchall()
        self.assertNotEqual(filas[0]["salt"], filas[1]["salt"])
        self.assertNotEqual(filas[0]["pw_hash"], filas[1]["pw_hash"])

    def test_inyeccion_sql_no_funciona(self):
        self.db.register("ana_01", "secreto1")
        with self.assertRaises(AuthError): self.db.authenticate("ana_01' OR '1'='1", "x' OR '1'='1")
        self.assertEqual(self.db._conn.execute("SELECT COUNT(*) FROM users").fetchone()[0], 1)

    def test_persistencia_en_archivo(self):
        with tempfile.TemporaryDirectory() as d:
            ruta = os.path.join(d, "p.db")
            a = Database(ruta, iterations=1000); a.register("ana_01", "secreto1"); a.close()
            b = Database(ruta, iterations=1000)
            self.assertEqual(b.authenticate("ana_01", "secreto1")["username"], "ana_01")
            b.close()


class EstadisticasTests(unittest.TestCase):
    def setUp(self):
        self.db = nueva_db()
        self.ana = self.db.register("ana_01", "secreto1")["id"]
        self.beto = self.db.register("beto_1", "secreto1")["id"]
        self.cami = self.db.register("cami_1", "secreto1")["id"]

    def jugar(self, ganador, *, bots=1):
        jug = [("ana_01", self.ana), ("beto_1", self.beto)] + [(f"Bot-{i}", None) for i in range(bots)]
        self.db.record_game(partida(ganador, jug))

    def test_ranking_ordena_por_victorias_y_desempata_por_tasa(self):
        self.jugar("ana_01"); self.jugar("ana_01"); self.jugar("beto_1"); self.jugar("Bot-0")
        r = self.db.ranking()
        self.assertEqual([x["username"] for x in r], ["ana_01", "beto_1"])
        self.assertEqual((r[0]["rank"], r[0]["wins"], r[0]["games"], r[0]["win_rate"]), (1, 2, 4, 0.5))
        self.assertNotIn("cami_1", [x["username"] for x in r])      # sin partidas no aparece

    def test_ranking_respeta_el_limite(self):
        self.jugar("ana_01"); self.jugar("beto_1")
        self.assertEqual(len(self.db.ranking(1)), 1)

    def test_empate_en_victorias_gana_la_mejor_tasa(self):
        for g in ("ana_01", "ana_01", "Bot-0", "Bot-0"):                 # ana: 2 victorias en 4 partidas
            self.db.record_game(partida(g, [("ana_01", self.ana), ("Bot-0", None)]))
        for g in ("beto_1", "beto_1", "Bot-0"):                          # beto: 2 victorias en 3 partidas
            self.db.record_game(partida(g, [("beto_1", self.beto), ("Bot-0", None)]))
        r = self.db.ranking()
        self.assertEqual([(x["username"], x["wins"], x["games"]) for x in r],
                         [("beto_1", 2, 3), ("ana_01", 2, 4)])

    def test_estadisticas_de_un_usuario(self):
        self.jugar("ana_01"); self.jugar("beto_1"); self.jugar("ana_01")
        s = self.db.user_stats("ana_01")
        self.assertEqual((s["games"], s["wins"], s["losses"], s["win_rate"]), (3, 2, 1, 0.6667))
        self.assertEqual((s["captures"], s["captured"]), (6, 3))
        self.assertEqual((s["current_streak"], s["best_streak"]), (1, 1))
        self.assertEqual(s["favorite_color"], "amarillo")
        self.assertEqual(s["by_players"], [{"players": 3, "games": 3, "wins": 2}])
        self.assertAlmostEqual(s["avg_pieces_home"], (4 + 1 + 4) / 3, places=2)

    def test_estadisticas_sin_partidas(self):
        s = self.db.user_stats("cami_1")
        self.assertEqual((s["games"], s["wins"], s["win_rate"], s["favorite_color"]), (0, 0, 0.0, None))

    def test_usuario_inexistente(self):
        for f in (self.db.user_stats, self.db.history, self.db.win_probability):
            with self.assertRaises(NotFoundError): f("fantasma")

    def test_historial_de_mas_reciente_a_mas_antigua(self):
        self.jugar("ana_01"); self.jugar("beto_1"); self.jugar("ana_01")
        h = self.db.history("ana_01", 2)
        self.assertEqual(len(h), 2)
        self.assertGreater(h[0]["game_id"], h[1]["game_id"])
        self.assertEqual([g["won"] for g in h], [True, False])
        self.assertEqual(h[0]["num_players"], 3)

    def test_probabilidad_sin_historial_es_azar(self):
        p = self.db.win_probability("cami_1")
        self.assertEqual((p["games"], p["players"]), (0, 4))
        self.assertAlmostEqual(p["probability"], 0.25)
        self.assertAlmostEqual(p["smoothed_rate"], 0.25)
        self.assertEqual(p["ci95"], [0.0, 1.0])

    def test_quien_gana_mas_tiene_mayor_probabilidad(self):
        for _ in range(6): self.jugar("ana_01")
        for _ in range(6): self.jugar("Bot-0")
        pa, pb = self.db.win_probability("ana_01"), self.db.win_probability("beto_1")
        self.assertGreater(pa["probability"], pb["probability"])
        self.assertGreater(pa["rating"], 1000)
        self.assertLess(pb["rating"], 1000)
        self.assertGreater(pa["smoothed_rate"], pb["smoothed_rate"])

    def test_probabilidad_contra_rivales_concretos(self):
        for _ in range(8): self.jugar("ana_01")
        fuerte = self.db.win_probability("beto_1", opponents=["ana_01"])
        debil = self.db.win_probability("beto_1", opponents=["cami_1"])
        self.assertEqual(fuerte["players"], 2)
        self.assertLess(fuerte["probability"], debil["probability"])
        self.assertEqual(fuerte["opponents"][0]["username"], "ana_01")

    def test_rival_no_registrado_cuenta_como_promedio(self):
        p = self.db.win_probability("cami_1", opponents=["Alguien", "Otro"])
        self.assertEqual(p["players"], 3)
        self.assertAlmostEqual(p["probability"], 1 / 3, places=3)
        self.assertFalse(p["opponents"][0]["registered"])

    def test_mesa_invalida(self):
        with self.assertRaises(Exception): self.db.win_probability("ana_01", players=7)
        with self.assertRaises(Exception): self.db.win_probability("ana_01", opponents=["a", "b", "c", "d"])

    def test_las_calificaciones_suman_cero_entre_registrados(self):
        for g in ("ana_01", "beto_1", "ana_01", "beto_1", "ana_01"):
            self.db.record_game(partida(g, [("ana_01", self.ana), ("beto_1", self.beto)]))
        r = self.db.ratings()
        self.assertAlmostEqual(sum(r.values()), 2000.0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
