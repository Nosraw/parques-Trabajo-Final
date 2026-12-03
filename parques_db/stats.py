
import math

DEFAULT_RATING = 1000.0
K_FACTOR = 32.0
PRIOR_GAMES = 5


def strength(rating: float) -> float:
    return 10 ** (rating / 400.0)


def table_probability(my_rating: float, opponent_ratings) -> float:
    """Probabilidad de ganar una mesa con los rivales dados."""
    mine = strength(my_rating)
    return mine / (mine + sum(strength(r) for r in opponent_ratings))


def elo_update(ratings: dict, participants: list, winner_index: int, k: float = K_FACTOR) -> None:
    """Actualiza `ratings` (id de usuario -> calificación) tras una partida.

    `participants` lista el id de usuario de cada jugador, o None si no está
    registrado (bots, invitados)
    """
    rs = [ratings.get(p, DEFAULT_RATING) if p is not None else DEFAULT_RATING for p in participants]
    ss = [strength(r) for r in rs]
    total = sum(ss)
    for i, p in enumerate(participants):
        if p is None:
            continue
        expected = ss[i] / total
        actual = 1.0 if i == winner_index else 0.0
        ratings[p] = rs[i] + k * (actual - expected)


def wilson_interval(wins: int, games: int, z: float = 1.96):
    if games == 0:
        return (0.0, 1.0)
    p = wins / games
    denom = 1 + z * z / games
    center = (p + z * z / (2 * games)) / denom
    half = z * math.sqrt(p * (1 - p) / games + z * z / (4 * games * games)) / denom
    return (max(0.0, center - half), min(1.0, center + half))


def smoothed_rate(wins: int, games: int, baseline: float, prior: int = PRIOR_GAMES) -> float:
    return (wins + prior * baseline) / (games + prior)


def streaks(results) -> tuple:
    """(racha actual de victorias, mejor racha) a partir de resultados de más reciente a más antiguo."""
    current = 0
    for r in results:
        if r:
            current += 1
        else:
            break
    best = run = 0
    for r in results:
        run = run + 1 if r else 0
        best = max(best, run)
    return current, best
