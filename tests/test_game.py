import os, sys, unittest
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from parques_engine import GameError, ParquesGame, Phase, Rules, TurnStep
from parques_engine.board import safe_squares, square_of
from parques_engine.simulate import play_random_game

R = Rules()
GOAL, LANE = R.goal_progress, R.lane_start


class ScriptedRNG:
    """randint() devuelve valores predefinidos, para probar jugadas exactas."""
    def __init__(self, values=()): self.values = list(values)
    def randint(self, a, b): return self.values.pop(0)


def new_game(rng, rules=R):
    g = ParquesGame(rules=rules, rng=rng)
    g.add_player("ana", "amarillo")   # cuadrante 0, salida en la casilla 0
    g.add_player("beto", "azul")      # cuadrante 3, salida en la casilla 72
    return g


def begin(g, rng, first="ana"):
    """Arranca la partida; `first` gana el primer turno."""
    rng.values = ([6, 5, 1, 1] if first == "ana" else [1, 1, 6, 5]) + rng.values
    g.start()
    g.roll_for_first("ana")
    g.roll_for_first("beto")


def sq_progress(quadrant, square):
    """Progreso que tiene que tener una ficha del cuadrante para estar en `square`."""
    return (square - quadrant * R.quadrant_len) % R.circuit_len


class BoardTests(unittest.TestCase):
    def test_tablero_de_96_casillas_y_seguros_configurados(self):
        self.assertEqual((R.circuit_len, R.quadrant_len, R.lane_start, GOAL), (96, 24, 93, 101))
        self.assertEqual(len(safe_squares(R)), 12)       # 4 salidas + 8 seguros (2 por cuadrante)

    def test_la_entrada_al_pasillo_queda_4_casillas_antes_de_la_salida(self):
        for q in range(4):
            last = square_of(R, q, LANE - 1)
            self.assertEqual(last, (q * 24 - 4) % 96)
            self.assertIsNone(square_of(R, q, LANE))


class LobbyTests(unittest.TestCase):
    def test_color_y_nombre_unicos(self):
        g = new_game(ScriptedRNG())
        with self.assertRaises(GameError): g.add_player("ana", "rojo")
        with self.assertRaises(GameError): g.add_player("cami", "azul")

    def test_minimo_dos_jugadores(self):
        g = ParquesGame(rng=ScriptedRNG())
        g.add_player("ana", "amarillo")
        with self.assertRaises(GameError): g.start()

    def test_lobby_bloqueado_al_iniciar(self):
        rng = ScriptedRNG(); g = new_game(rng); begin(g, rng)
        with self.assertRaises(GameError): g.add_player("cami", "rojo")

    def test_empate_en_primer_turno_repite(self):
        rng = ScriptedRNG([3, 3, 4, 2, 6, 6, 1, 1]); g = new_game(rng)
        g.start(); g.roll_for_first("ana"); ev = g.roll_for_first("beto")
        self.assertEqual(ev[-1]["type"], "first_roll_tie")
        g.roll_for_first("ana"); g.roll_for_first("beto")
        self.assertEqual(g.current, "ana")

    def test_orden_de_turnos_antihorario(self):
        g = ParquesGame(rng=ScriptedRNG())
        for n, c in (("a", "azul"), ("b", "rojo"), ("c", "verde"), ("d", "amarillo")):
            g.add_player(n, c)
        g.start()
        self.assertEqual(g.order, ["d", "c", "b", "a"])  # amarillo, verde, rojo, azul


class TurnTests(unittest.TestCase):
    def test_solo_el_jugador_en_turno_actua(self):
        rng = ScriptedRNG([1, 2]); g = new_game(rng); begin(g, rng)
        with self.assertRaises(GameError): g.roll("beto")

    def test_tres_intentos_en_carcel_y_pasa_turno(self):
        rng = ScriptedRNG([1, 2, 3, 4, 5, 6]); g = new_game(rng); begin(g, rng)
        for _ in range(3): g.roll("ana")
        self.assertEqual(g.current, "beto")

    def test_par_saca_fichas_y_conserva_turno(self):
        rng = ScriptedRNG([2, 2]); g = new_game(rng); begin(g, rng)
        g.roll("ana")
        self.assertEqual(g.step, TurnStep.MOVE)
        g.move("ana", 0, 2); ev = g.move("ana", 1, 2)
        self.assertEqual([p.progress for p in g.players["ana"].pieces], [0, 0, -1, -1])
        self.assertEqual((g.current, g.step), ("ana", TurnStep.ROLL))
        self.assertEqual(ev[-1]["type"], "extra_roll")

    def test_sin_par_no_hay_salida(self):
        rng = ScriptedRNG([3, 4]); g = new_game(rng); begin(g, rng)
        g.roll("ana")
        self.assertEqual(g.legal_moves("ana"), [])

    def test_sin_captura_en_seguro(self):
        rng = ScriptedRNG(); g = new_game(rng)
        g.players["ana"].pieces[0].progress = 10                   # casilla 10
        g.players["beto"].pieces[0].progress = sq_progress(3, 14)  # casilla 14 = seguro
        begin(g, rng); rng.values = [4, 5]
        g.roll("ana"); ev = g.move("ana", 0, 4)
        self.assertFalse(any(e["type"] == "capture" for e in ev))
        self.assertEqual(g.bonus, 0)

    def test_pasillo_protegido(self):
        self.assertIsNone(square_of(R, 3, LANE + 2))

    def test_meta_exige_tiro_exacto(self):
        rng = ScriptedRNG(); g = new_game(rng)
        g.players["ana"].pieces[0].progress = GOAL - 2
        begin(g, rng); rng.values = [3, 2]
        g.roll("ana")
        moves = [(m.die, m.kind) for m in g.legal_moves("ana") if m.piece_id == 0]
        self.assertEqual(moves, [(2, "goal")])                     # el 3 se pasaría

    def test_entrar_a_meta_otorga_siete_pasos_para_otra_ficha(self):
        rng = ScriptedRNG(); g = new_game(rng)
        g.players["ana"].pieces[0].progress = GOAL - 2
        g.players["ana"].pieces[1].progress = 10
        begin(g, rng); rng.values = [2, 3]
        g.roll("ana")
        events = g.move("ana", 0, 2)
        self.assertTrue(any(e["type"] == "goal_bonus" and e["amount"] == 7 for e in events))
        self.assertEqual(g.goal_bonus, 7)
        self.assertFalse(any(m.bonus and m.piece_id == 0 for m in g.legal_moves("ana")))
        self.assertTrue(any(m.bonus and m.piece_id == 1 and m.steps == 7
                            for m in g.legal_moves("ana")))
        g.bonus_move("ana", 1, 7)
        self.assertEqual(g.players["ana"].pieces[1].progress, 17)
        self.assertEqual(g.goal_bonus, 0)

    def test_cada_ficha_que_llega_a_meta_otorga_otro_bono_de_siete(self):
        rng = ScriptedRNG(); g = new_game(rng)
        g.players["ana"].pieces[0].progress = GOAL - 2
        g.players["ana"].pieces[1].progress = GOAL - 2
        g.players["ana"].pieces[2].progress = 10
        begin(g, rng); rng.values = [2, 2]
        g.roll("ana")
        g.move("ana", 0, 2)
        # El segundo dado permite que la segunda ficha tambien llegue a meta.
        g.move("ana", 1, 2)
        self.assertEqual(g.goal_bonus, 14)

    def test_tres_pares_envia_a_la_carcel_la_ficha_mas_adelantada_vulnerable(self):
        rng = ScriptedRNG(); g = new_game(rng)
        pieces = g.players["ana"].pieces
        pieces[0].progress = 10
        pieces[1].progress = 62
        pieces[2].progress = LANE + 1  # ya entro al pasillo: queda protegida
        begin(g, rng)
        rng.values = [1, 1, 2, 2, 3, 3]
        g.roll("ana"); g.move("ana", 0, 1); g.move("ana", 0, 1)
        g.roll("ana"); g.move("ana", 0, 2); g.move("ana", 0, 2)
        events = g.roll("ana")
        penalty = next(e for e in events if e["type"] == "triple_pair_penalty")
        self.assertEqual(penalty["piece_id"], 1)
        self.assertEqual(pieces[1].progress, -1)
        self.assertGreaterEqual(pieces[2].progress, LANE)
        self.assertEqual(g.current, "beto")
        self.assertEqual(g.step, TurnStep.ROLL)

    def test_tres_pares_no_sacrifica_fichas_que_ya_entraron_al_pasillo(self):
        rng = ScriptedRNG(); g = new_game(rng)
        pieces = g.players["ana"].pieces
        pieces[0].progress = LANE
        pieces[1].progress = LANE + 2
        begin(g, rng); rng.values = [1, 1, 2, 2, 3, 3]
        g.roll("ana"); g.move("ana", 0, 1); g.move("ana", 0, 1)
        g.roll("ana"); g.move("ana", 0, 2); g.move("ana", 0, 2)
        events = g.roll("ana")
        penalty = next(e for e in events if e["type"] == "triple_pair_penalty")
        self.assertIsNone(penalty["piece_id"])
        self.assertTrue(all(p.progress >= LANE for p in pieces[:2]))
        self.assertEqual(g.current, "beto")

    def test_victoria(self):
        rng = ScriptedRNG(); g = new_game(rng)
        for p in g.players["ana"].pieces[:3]: p.progress = GOAL
        g.players["ana"].pieces[3].progress = GOAL - 1
        begin(g, rng); rng.values = [1, 4]
        g.roll("ana"); g.move("ana", 3, 1)
        self.assertEqual((g.phase, g.winner), (Phase.FINISHED, "ana"))


class BarrierTests(unittest.TestCase):
    def setup_barrera(self):
        """ana tiene 2 fichas juntas en la casilla 10; beto está en la casilla 8."""
        rng = ScriptedRNG(); g = new_game(rng)
        g.players["ana"].pieces[0].progress = 10
        g.players["ana"].pieces[1].progress = 10
        g.players["beto"].pieces[0].progress = sq_progress(3, 8)
        begin(g, rng, first="beto")
        return g, rng

    def test_no_se_puede_pasar_ni_caer_en_un_bloqueo(self):
        g, rng = self.setup_barrera()
        rng.values = [1, 3]
        g.roll("beto")
        dados = {m.die for m in g.legal_moves("beto") if m.piece_id == 0}
        self.assertEqual(dados, {1})                  # el 3 atraviesa la casilla 10
        rng.values = []

    def test_dos_rivales_de_colores_distintos_forman_bloqueo(self):
        rng = ScriptedRNG(); g = new_game(rng)
        g.add_player("cami", "rojo")
        # Beto (azul) y Cami (rojo) ocupan juntos la casilla 21.
        g.players["beto"].pieces[0].progress = sq_progress(3, 21)
        g.players["cami"].pieces[0].progress = sq_progress(2, 21)
        # Ana está tres casillas antes: el dado 3 intentaría atravesar el bloqueo.
        g.players["ana"].pieces[0].progress = 18
        g.start()
        rng.values = [6, 5, 1, 1, 2, 2]  # Ana gana la elección del primer turno.
        for name in ("ana", "beto", "cami"):
            g.roll_for_first(name)
        rng.values = [3, 4]
        g.roll("ana")
        self.assertIn(21, g._enemy_barriers(g.players["ana"]))
        self.assertNotIn(3, {m.die for m in g.legal_moves("ana") if m.piece_id == 0})
        with self.assertRaises(GameError):
            g.move("ana", 0, 3)

    def test_caer_justo_en_el_bloqueo_es_ilegal(self):
        g, rng = self.setup_barrera()
        rng.values = [2, 5]
        g.roll("beto")
        self.assertNotIn(2, {m.die for m in g.legal_moves("beto") if m.piece_id == 0})
        with self.assertRaises(GameError): g.move("beto", 0, 2)

    def test_un_bloqueo_no_es_capturable(self):
        g, rng = self.setup_barrera()
        rng.values = [2, 1]
        g.roll("beto")
        self.assertEqual(g.players["ana"].pieces[0].progress, 10)

    def test_el_bloqueo_se_forma_y_desaparece(self):
        rng = ScriptedRNG(); g = new_game(rng)
        g.players["ana"].pieces[0].progress = 10
        g.players["ana"].pieces[1].progress = 6
        g.players["beto"].pieces[0].progress = sq_progress(3, 8)
        begin(g, rng); rng.values = [4, 6]
        g.roll("ana"); g.move("ana", 1, 4)            # ana forma el bloqueo en la casilla 10
        self.assertEqual(g._barriers_of(g.players["ana"]), {10})
        g.move("ana", 0, 6)                           # y lo deshace
        self.assertEqual(g._barriers_of(g.players["ana"]), set())

    def test_maximo_dos_fichas_propias_por_casilla(self):
        rng = ScriptedRNG(); g = new_game(rng)
        for i, p in enumerate((10, 10, 7)): g.players["ana"].pieces[i].progress = p
        begin(g, rng); rng.values = [3, 6]
        g.roll("ana")
        self.assertNotIn((2, 3), {(m.piece_id, m.die) for m in g.legal_moves("ana")})

    def test_bloqueos_desactivables(self):
        rng = ScriptedRNG(); g = new_game(rng, Rules(barriers=False))
        g.players["ana"].pieces[0].progress = 10
        g.players["ana"].pieces[1].progress = 10
        g.players["beto"].pieces[0].progress = sq_progress(3, 8)
        begin(g, rng, first="beto"); rng.values = [3, 1]
        g.roll("beto")
        self.assertIn(3, {m.die for m in g.legal_moves("beto") if m.piece_id == 0})

    def test_el_bloqueo_propio_tambien_frena_a_las_propias_fichas(self):
        # regla por defecto: barrier_blocks_owner=True
        rng = ScriptedRNG(); g = new_game(rng)
        for i, p in enumerate((10, 10, 7)): g.players["ana"].pieces[i].progress = p
        begin(g, rng); rng.values = [5, 6]
        g.roll("ana")
        self.assertNotIn((2, 5), {(m.piece_id, m.die) for m in g.legal_moves("ana")})   # 7 + 5 pasa por la 10

    def test_el_bloqueo_propio_no_frena_si_la_regla_se_desactiva(self):
        rng = ScriptedRNG(); g = new_game(rng, Rules(barrier_blocks_owner=False))
        for i, p in enumerate((10, 10, 7)): g.players["ana"].pieces[i].progress = p
        begin(g, rng); rng.values = [5, 6]
        g.roll("ana")
        self.assertIn((2, 5), {(m.piece_id, m.die) for m in g.legal_moves("ana")})

    def test_no_se_forma_bloqueo_encima_de_una_ficha_rival(self):
        # casilla 14 = seguro: ana y beto pueden coincidir ahí, pero una segunda ficha de ana no
        rng = ScriptedRNG(); g = new_game(rng)
        g.players["ana"].pieces[0].progress = 14
        g.players["ana"].pieces[1].progress = 10
        g.players["beto"].pieces[0].progress = sq_progress(3, 14)
        begin(g, rng); rng.values = [4, 6]
        g.roll("ana")
        self.assertNotIn((1, 4), {(m.piece_id, m.die) for m in g.legal_moves("ana")})
        with self.assertRaises(GameError): g.move("ana", 1, 4)

    def test_la_barrera_no_aplica_en_el_pasillo(self):
        rng = ScriptedRNG(); g = new_game(rng)
        for i in (0, 1): g.players["ana"].pieces[i].progress = LANE + 2
        self.assertEqual(g._barriers_of(g.players["ana"]), set())

    def test_la_salida_no_admite_tres_fichas_propias(self):
        rng = ScriptedRNG(); g = new_game(rng)
        g.players["ana"].pieces[0].progress = 0
        g.players["ana"].pieces[1].progress = 0
        begin(g, rng); rng.values = [2, 2]
        g.roll("ana")
        self.assertEqual([m for m in g.legal_moves("ana") if m.kind == "exit"], [])


class ExitCaptureTests(unittest.TestCase):
    """Salir de la cárcel con un par captura a una ficha rival que esté en la salida."""

    def salida_ocupada(self, rivales):
        rng = ScriptedRNG(); g = new_game(rng)
        for i in range(rivales):
            g.players["beto"].pieces[i].progress = sq_progress(3, 0)      # casilla 0 = salida de ana
        begin(g, rng); rng.values = [2, 2]
        g.roll("ana")
        return g

    def test_salir_captura_la_ficha_rival_de_la_salida(self):
        g = self.salida_ocupada(1)
        ev = g.move("ana", 0, 2)
        cap = [e for e in ev if e["type"] == "capture"]
        self.assertEqual(len(cap), 1)
        self.assertEqual((cap[0]["by"], cap[0]["victim"], cap[0].get("reason")), ("ana", "beto", "exit"))
        self.assertEqual(g.players["beto"].pieces[0].progress, -1)
        self.assertEqual(g.players["ana"].pieces[0].progress, 0)

    def test_salir_da_bono_de_captura(self):
        g = self.salida_ocupada(1)
        ev = g.move("ana", 0, 2)
        self.assertTrue(any(e["type"] == "capture_bonus" and e["amount"] == 10 for e in ev))
        self.assertEqual(g.bonus, 10)

    def test_salir_contra_un_bloqueo_rival_captura_solo_una_ficha(self):
        g = self.salida_ocupada(2)
        ev = g.move("ana", 0, 2)
        self.assertEqual(len([e for e in ev if e["type"] == "capture"]), 1)
        quedan = [p.progress for p in g.players["beto"].pieces[:2]]
        self.assertEqual(sorted(quedan), [-1, sq_progress(3, 0)])        # una a la cárcel, la otra sigue ahí

    def test_el_bloqueo_rival_no_impide_salir(self):
        g = self.salida_ocupada(2)
        self.assertTrue(any(m.kind == "exit" for m in g.legal_moves("ana")))

    def test_salir_sin_rival_no_captura(self):
        rng = ScriptedRNG(); g = new_game(rng)
        begin(g, rng); rng.values = [2, 2]
        g.roll("ana")
        ev = g.move("ana", 0, 2)
        self.assertFalse(any(e["type"] == "capture" for e in ev))
        self.assertEqual(g.bonus, 0)

    def test_sin_bono_configurado_salir_captura_pero_no_da_bono(self):
        rng = ScriptedRNG(); g = new_game(rng, Rules(capture_bonus=0))
        g.players["beto"].pieces[0].progress = sq_progress(3, 0)
        begin(g, rng); rng.values = [2, 2]
        g.roll("ana")
        ev = g.move("ana", 0, 2)
        self.assertTrue(any(e["type"] == "capture" for e in ev))
        self.assertEqual(g.bonus, 0)


class ExitCaptureTests(unittest.TestCase):
    def _exit_game(self, rival_progresses, ally_progress=None):
        rng = ScriptedRNG(); g = new_game(rng)
        ana = g.players["ana"]
        beto = g.players["beto"]
        for i, progress in enumerate(rival_progresses):
            beto.pieces[i].progress = progress
        if ally_progress is not None:
            ana.pieces[1].progress = ally_progress
        begin(g, rng); rng.values = [2, 2]
        g.roll("ana")
        return g

    def test_salir_captura_dos_rivales_en_la_casilla_de_salida(self):
        rival = sq_progress(3, 0)
        g = self._exit_game([rival, rival])
        events = g.move("ana", 0, 2)
        captures = [e for e in events if e["type"] == "capture"]
        self.assertEqual(len(captures), 2)
        self.assertTrue(all(e.get("reason") == "exit" for e in captures))
        self.assertEqual([p.progress for p in g.players["beto"].pieces[:2]], [-1, -1])
        self.assertEqual(g.bonus, 20)

    def test_salir_captura_al_rival_pero_conserva_la_ficha_aliada(self):
        rival = sq_progress(3, 0)
        g = self._exit_game([rival], ally_progress=0)
        events = g.move("ana", 0, 2)
        captures = [e for e in events if e["type"] == "capture"]
        self.assertEqual(len(captures), 1)
        self.assertEqual(g.players["beto"].pieces[0].progress, -1)
        self.assertEqual(g.players["ana"].pieces[1].progress, 0)


class CaptureBonusTests(unittest.TestCase):
    def setup_captura(self, rules=R):
        rng = ScriptedRNG(); g = new_game(rng, rules)
        g.players["ana"].pieces[0].progress = 10                    # casilla 10
        g.players["ana"].pieces[1].progress = 20
        g.players["beto"].pieces[0].progress = sq_progress(3, 13)   # casilla 13, no segura
        begin(g, rng); rng.values = [3, 5]
        g.roll("ana")
        return g

    def test_captura_manda_a_la_carcel_y_da_10_de_bono(self):
        g = self.setup_captura()
        ev = g.move("ana", 0, 3)
        types = [e["type"] for e in ev]
        self.assertIn("capture", types); self.assertIn("capture_bonus", types)
        self.assertEqual(g.players["beto"].pieces[0].progress, -1)
        self.assertEqual((g.bonus, g.step), (10, TurnStep.MOVE))

    def test_el_bono_se_gasta_en_un_bloque_de_10_con_cualquier_ficha(self):
        g = self.setup_captura()
        g.move("ana", 0, 3)
        g.bonus_move("ana", 1, 10)                   # el bono completo a la ficha 1
        self.assertEqual((g.bonus, g.players["ana"].pieces[1].progress), (0, 30))
        self.assertEqual(g.current, "ana")           # aún queda el dado 5
        g.move("ana", 0, 5)
        self.assertEqual(g.current, "beto")

    def test_el_bono_no_se_puede_repartir_en_partes(self):
        g = self.setup_captura()
        g.move("ana", 0, 3)
        for pasos in (1, 4, 5, 9, 11, 0, -10):
            with self.assertRaises(GameError, msg=f"pasos={pasos}"):
                g.bonus_move("ana", 1, pasos)
        self.assertEqual(g.bonus, 10)

    def test_las_jugadas_legales_de_bono_son_solo_de_10_casillas(self):
        g = self.setup_captura()
        g.move("ana", 0, 3)
        bonos = [m for m in g.legal_moves("ana") if m.bonus]
        self.assertTrue(bonos)
        self.assertEqual({m.steps for m in bonos}, {10})

    def test_dos_capturas_dan_dos_bloques_de_10(self):
        rng = ScriptedRNG(); g = new_game(rng)
        g.players["ana"].pieces[0].progress = 10
        g.players["ana"].pieces[1].progress = 20
        g.players["beto"].pieces[0].progress = sq_progress(3, 13)
        g.players["beto"].pieces[1].progress = sq_progress(3, 25)
        begin(g, rng); rng.values = [3, 5]
        g.roll("ana")
        g.move("ana", 0, 3); g.move("ana", 1, 5)            # captura dos veces
        self.assertEqual(g.bonus, 20)
        g.bonus_move("ana", 0, 10)
        g.bonus_move("ana", 1, 10)
        self.assertEqual((g.bonus, g.current), (0, "beto"))
        self.assertEqual([p.progress for p in g.players["ana"].pieces[:2]], [23, 35])

    def test_sin_captura_no_hay_bono(self):
        g = self.setup_captura()
        with self.assertRaises(GameError): g.bonus_move("ana", 1, 10)

    def test_el_bono_no_sale_de_la_carcel(self):
        g = self.setup_captura()
        g.move("ana", 0, 3)
        self.assertFalse(any(m.bonus and m.piece_id in (2, 3) for m in g.legal_moves("ana")))

    def test_bono_desactivable(self):
        g = self.setup_captura(Rules(capture_bonus=0))
        ev = g.move("ana", 0, 3)
        self.assertEqual(g.bonus, 0)
        self.assertFalse(any(e["type"] == "capture_bonus" for e in ev))

    def test_bono_de_otro_tamano(self):
        g = self.setup_captura(Rules(capture_bonus=6))
        g.move("ana", 0, 3)
        self.assertEqual(g.bonus, 6)
        with self.assertRaises(GameError): g.bonus_move("ana", 1, 10)
        g.bonus_move("ana", 1, 6)
        self.assertEqual(g.bonus, 0)

    def test_el_bono_no_puede_atravesar_un_bloqueo_rival(self):
        rng = ScriptedRNG(); g = new_game(rng)
        g.players["ana"].pieces[0].progress = 10
        g.players["ana"].pieces[1].progress = 15
        g.players["beto"].pieces[0].progress = sq_progress(3, 13)
        g.players["beto"].pieces[1].progress = sq_progress(3, 20)
        g.players["beto"].pieces[2].progress = sq_progress(3, 20)
        begin(g, rng); rng.values = [3, 5]
        g.roll("ana")
        g.move("ana", 0, 3)  # captura y obtiene 10 de bono
        self.assertEqual(g.bonus, 10)
        self.assertFalse(any(m.bonus and m.piece_id == 1 for m in g.legal_moves("ana")))
        with self.assertRaises(GameError):
            g.bonus_move("ana", 1, 10)
        self.assertEqual(g.bonus, 10)

    def test_el_bono_sin_usar_se_pierde_al_terminar_el_turno(self):
        rng = ScriptedRNG(); g = new_game(rng)
        g.players["ana"].pieces[0].progress = 10
        g.players["beto"].pieces[0].progress = sq_progress(3, 13)        # será capturada
        for i in (1, 2): g.players["beto"].pieces[i].progress = sq_progress(3, 20)   # bloqueo rival más adelante
        begin(g, rng); rng.values = [3, 5]
        g.roll("ana")
        g.move("ana", 0, 3)                                              # captura: 10 de bono
        self.assertEqual(g.bonus, 10)
        g.move("ana", 0, 5)                                              # 13 + 5 = 18, antes del bloqueo
        # con el bono (10) habría que atravesar la casilla 20: no hay jugada, el bono se pierde
        self.assertEqual((g.bonus, g.current), (0, "beto"))

    def test_ganar_con_el_bono(self):
        g = self.setup_captura()
        g.move("ana", 0, 3)
        for p in g.players["ana"].pieces[1:]: p.progress = GOAL
        g.players["ana"].pieces[0].progress = GOAL - 10
        g.bonus_move("ana", 0, 10)
        self.assertEqual((g.phase, g.winner), (Phase.FINISHED, "ana"))


class SimulationTests(unittest.TestCase):
    def test_partidas_aleatorias_terminan(self):
        for seed in range(25):
            for n in (2, 3, 4):
                winner, _ = play_random_game(n, seed=seed)
                self.assertTrue(winner.startswith("bot"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
