"""Partidas automáticas con jugadores aleatorios.

Sirve para probar el motor y como base del bot y de las estadísticas.
"""
import random

from .config import COLORS
from .game import ParquesGame
from .models import Phase, TurnStep


def play_random_game(num_players=4, seed=None, max_steps=200_000):
    rng = random.Random(seed)
    g = ParquesGame(rng=rng)
    names = [f"bot{i}" for i in range(num_players)]
    for n, c in zip(names, COLORS):
        g.add_player(n, c)
    g.start()
    while g.phase == Phase.ROLLING_FOR_FIRST:      # se repite si hay empate
        for n in list(g._contenders):
            if n not in g._first_rolls:
                g.roll_for_first(n)
    steps = 0
    while g.phase == Phase.PLAYING:
        steps += 1
        if steps > max_steps:
            raise RuntimeError("La partida no terminó")
        who = g.current
        if g.step == TurnStep.ROLL:
            g.roll(who)
        elif g.step == TurnStep.MOVE:
            m = rng.choice(g.legal_moves(who))
            if m.bonus:
                g.bonus_move(who, m.piece_id, m.steps)
            else:
                g.move(who, m.piece_id, m.die)
    return g.winner, steps
