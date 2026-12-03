from parques_engine.game import ParquesGame
from parques_engine.simulate import play_random_game

# Partida automática completa
print(play_random_game(num_players=4, seed=1))   # (ganador, pasos)

# Control manual paso a paso
g = ParquesGame()
g.add_player("ana", "amarillo")
g.add_player("beto", "azul")
g.start()
g.roll_for_first("ana")
g.roll_for_first("beto")        # si hay empate, repiten

print(g.snapshot()["current"])  # a quién le toca
print(g.roll(g.current))        # lanza los dados -> lista de eventos
print(g.legal_moves(g.current)) # jugadas posibles