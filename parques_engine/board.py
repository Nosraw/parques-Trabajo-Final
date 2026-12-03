"""Geometría del tablero.
"""
from .config import Rules

JAIL = -1


def start_square(rules: Rules, quadrant: int) -> int:
    return quadrant * rules.quadrant_len


def square_of(rules: Rules, quadrant: int, progress: int):
    """Casilla absoluta del circuito, o None si no está en el circuito."""
    if 0 <= progress < rules.lane_start:
        return (start_square(rules, quadrant) + progress) % rules.circuit_len
    return None


def safe_squares(rules: Rules) -> frozenset:
    """4 salidas + 8 seguros = 12 casillas donde no se puede capturar."""
    squares = set()
    for q in range(4):
        s = start_square(rules, q)
        squares.add(s)
        squares.update((s + off) % rules.circuit_len for off in rules.safe_offsets)
    return frozenset(squares)


def locate(rules: Rules, quadrant: int, progress: int) -> dict:
    """Descripción de la posición para que el cliente sepa dónde pintar."""
    if progress == JAIL:
        return {"zone": "jail"}
    if progress >= rules.goal_progress:
        return {"zone": "goal"}
    if progress >= rules.lane_start:
        return {"zone": "lane", "index": progress - rules.lane_start}
    return {"zone": "circuit", "square": square_of(rules, quadrant, progress)}
