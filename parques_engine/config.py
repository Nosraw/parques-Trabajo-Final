"""Configuración del tablero y reglas.
"""
from dataclasses import dataclass

# El índice de cada color es su cuadrante en el tablero (0..3) y también el orden
# de los turnos. Sentido antihorario: arriba (amarillo), izquierda (verde),
# abajo (rojo), derecha (azul).
COLORS = ("amarillo", "verde", "rojo", "azul")


@dataclass(frozen=True)
class Rules:
    circuit_len: int = 96          # casillas del circuito común 
    lane_len: int = 8              # casillas del pasillo final de cada color
    entry_gap: int = 4             # la entrada al pasillo queda 4 casillas antes de la propia salida
    pieces_per_player: int = 4
    jail_attempts: int = 3         # intentos de sacar pares si todas están en la cárcel
    pairs_for_penalty: int = 3  # 3 pares seguidos -> envia una ficha vulnerable a la carcel
    safe_offsets: tuple = (14, 20)  # dos seguros relativos a la salida de cada cuadrante
    exact_goal: bool = True        # exige tiro exacto para llegar a la meta
    barriers: bool = True          # 2 fichas rivales en una casilla forman un bloqueo
    barrier_blocks_owner: bool = True  # el bloqueo también detiene a sus propias fichas
    capture_bonus: int = 10        # casillas de bono al capturar
    min_players: int = 2
    max_players: int = 4

    @property
    def quadrant_len(self) -> int:
        return self.circuit_len // 4

    @property
    def lane_start(self) -> int:
        """Primer progreso dentro del pasillo (la última casilla del circuito es lane_start - 1)."""
        return self.circuit_len - self.entry_gap + 1

    @property
    def goal_progress(self) -> int:
        """Progreso de una ficha que ya llegó a la meta."""
        return self.lane_start + self.lane_len


DEFAULT_RULES = Rules()
