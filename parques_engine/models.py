from dataclasses import dataclass, field, asdict
from enum import Enum

from .board import JAIL


class GameError(Exception):
    """Acción inválida (turno equivocado, jugada ilegal, fase incorrecta...)."""


class Phase(str, Enum):
    WAITING = "waiting"                # lobby, aceptando jugadores
    ROLLING_FOR_FIRST = "first_roll"   # dados para decidir quién empieza
    PLAYING = "playing"
    FINISHED = "finished"


class TurnStep(str, Enum):
    ROLL = "roll"              # el jugador en turno debe lanzar
    MOVE = "move"              # debe mover con los dados que le quedan


@dataclass
class Piece:
    id: int
    progress: int = JAIL


@dataclass
class Player:
    name: str
    color: str
    quadrant: int
    pieces: list = field(default_factory=list)

    def in_jail(self, goal):   return [p for p in self.pieces if p.progress == JAIL]
    def in_play(self, goal):   return [p for p in self.pieces if 0 <= p.progress < goal]
    def at_goal(self, goal):   return [p for p in self.pieces if p.progress >= goal]


@dataclass(frozen=True)
class Move:
    piece_id: int
    die: object          # valor del dado usado, o None si es una jugada de bono
    kind: str            # "exit" | "move" | "goal"
    from_progress: int
    to_progress: int
    bonus: bool = False  # True si se paga con el bono de captura
    steps: int = 0       # casillas que avanza (igual al dado en jugadas normales)

    def to_dict(self):
        return asdict(self)
