import os, sys, unittest
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from parques_engine import GameError, ParquesGame, Rules
from parques_net.server import ParquesServer

R = Rules()
GOAL = R.goal_progress


class ScriptedRNG:
    """Dados predefinidos; uniform() y random() devuelven 0 para que los bots sean deterministas."""
    def __init__(self, values=()): self.values = list(values)
    def randint(self, a, b): return self.values.pop(0)
    def uniform(self, a, b): return 0.0
    def random(self): return 0.0


def sq_progress(quadrant, square):
    return (square - quadrant * R.quadrant_len) % R.circuit_len


def servidor_con_partida(setup, dados):
    """Servidor sin red con una partida ana (amarillo) contra beto (azul); ana juega primero."""
    srv = ParquesServer("127.0.0.1", 0, bot_delay=0)
    rng = ScriptedRNG()
    g = ParquesGame(rules=R, rng=rng)
    g.add_player("ana", "amarillo"); g.add_player("beto", "azul")
    setup(g)
    rng.values = [6, 5, 1, 1] + list(dados)
    g.start(); g.roll_for_first("ana"); g.roll_for_first("beto")
    srv.game, srv.rng = g, rng
    srv.bots = {"ana"}
    g.roll("ana")
    return srv, g


def elige(srv, g):
    ana = g.players["ana"]
    return srv._bot_choose_move(ana, g.legal_moves("ana"))


class DificultadTests(unittest.TestCase):
    def test_dificultad_inicial_es_medio(self):
        self.assertEqual(ParquesServer("127.0.0.1", 0).bot_difficulty, "medio")

    def test_cambiar_dificultad_en_el_lobby(self):
        srv = ParquesServer("127.0.0.1", 0)
        class Falso:
            name = None
            def __init__(self): self.enviados = []
            def send(self, m): self.enviados.append(m)
        c = Falso()
        srv._set_bot_difficulty(c, {"difficulty": "extremo"})
        self.assertEqual(srv.bot_difficulty, "extremo")
        self.assertEqual(c.enviados[-1]["type"], "bot_difficulty_set")

    def test_dificultad_invalida_o_con_la_partida_en_curso(self):
        srv = ParquesServer("127.0.0.1", 0)
        with self.assertRaises(GameError): srv._set_bot_difficulty(object(), {"difficulty": "imposible"})
        srv, g = servidor_con_partida(lambda g: None, [1, 2])
        with self.assertRaises(GameError): srv._set_bot_difficulty(object(), {"difficulty": "facil"})
        self.assertEqual(srv.bot_difficulty, "medio")

    def test_sin_jugadas_no_elige_nada(self):
        srv = ParquesServer("127.0.0.1", 0)
        self.assertIsNone(srv._bot_choose_move(None, []))


class DecisionesTests(unittest.TestCase):
    def prueba_en_todos_los_niveles(self, setup, dados, comprobar, niveles=("facil", "medio", "extremo")):
        for nivel in niveles:
            with self.subTest(nivel=nivel):
                srv, g = servidor_con_partida(setup, dados)
                srv.bot_difficulty = nivel
                comprobar(elige(srv, g), g)

    def test_siempre_prefiere_llegar_a_la_meta(self):
        def setup(g):
            g.players["ana"].pieces[0].progress = GOAL - 2     # el 2 la lleva exacto a la meta
            g.players["ana"].pieces[1].progress = 30
        self.prueba_en_todos_los_niveles(setup, [2, 5],
            lambda m, g: self.assertEqual((m.piece_id, m.kind), (0, "goal")))

    def test_medio_y_extremo_prefieren_capturar(self):
        def setup(g):
            g.players["ana"].pieces[0].progress = 10                       # 10 + 3 = casilla 13
            g.players["ana"].pieces[1].progress = 40
            g.players["beto"].pieces[0].progress = sq_progress(3, 13)      # rival indefenso en la 13
        self.prueba_en_todos_los_niveles(setup, [3, 1],
            lambda m, g: self.assertEqual((m.piece_id, m.die), (0, 3)), niveles=("medio", "extremo"))

    def test_con_par_prefiere_sacar_ficha_de_la_carcel(self):
        self.prueba_en_todos_los_niveles(lambda g: None, [4, 4],
            lambda m, g: self.assertEqual(m.kind, "exit"))

    def test_extremo_no_cae_en_casilla_amenazada_si_puede_evitarlo(self):
        def setup(g):
            g.players["ana"].pieces[0].progress = 10     # +3 -> casilla 13, con un rival a 5 casillas
            g.players["ana"].pieces[1].progress = 30     # +3 -> casilla 33, tranquila
            g.players["beto"].pieces[0].progress = sq_progress(3, 8)      # rival 5 casillas detrás de la 13
        def comprobar(m, g):
            self.assertEqual(m.piece_id, 1)
        self.prueba_en_todos_los_niveles(setup, [3, 1], comprobar, niveles=("extremo",))

    def test_cada_nivel_devuelve_una_jugada_legal(self):
        for nivel in ("facil", "medio", "extremo"):
            with self.subTest(nivel=nivel):
                srv, g = servidor_con_partida(lambda g: None, [2, 2])
                srv.bot_difficulty = nivel
                self.assertIn(elige(srv, g), g.legal_moves("ana"))


class PartidaCompletaTests(unittest.TestCase):
    def test_partidas_de_bots_terminan_en_cada_nivel(self):
        import random
        from parques_engine import COLORS, Phase
        for nivel in ("facil", "medio", "extremo"):
            for semilla in range(4):
                with self.subTest(nivel=nivel, semilla=semilla):
                    srv = ParquesServer("127.0.0.1", 0, bot_delay=0, rng=random.Random(semilla))
                    srv.bot_difficulty = nivel
                    for color in COLORS[:3]:
                        srv.game.add_player(f"Bot-{color}", color)
                        srv.bots.add(f"Bot-{color}")
                    srv.game.start()
                    pasos = 0
                    while srv.game.phase != Phase.FINISHED and pasos < 20000:
                        self.assertIsNotNone(srv._bot_step()); pasos += 1
                    self.assertEqual(srv.game.phase, Phase.FINISHED)


if __name__ == "__main__":
    unittest.main(verbosity=2)
