"""Motor de reglas del parqués.

El servidor crea un `ParquesGame` por partida y solo llama a sus métodos
públicos. Cada método devuelve una lista de *eventos* (dicts JSON-serializables)
para hacer broadcast a los clientes. Los métodos públicos están protegidos con
un RLock, así varios hilos de cliente pueden llamarlos sin corromper el estado.
"""
import functools
import random
import threading

from .board import JAIL, locate, safe_squares, square_of
from .config import COLORS, DEFAULT_RULES, Rules
from .models import GameError, Move, Phase, Piece, Player, TurnStep


def _ev(type_, **data):
    return {"type": type_, **data}


def synchronized(fn):
    @functools.wraps(fn)
    def wrapper(self, *args, **kwargs):
        with self._lock:
            return fn(self, *args, **kwargs)
    return wrapper


class ParquesGame:
    def __init__(self, rules: Rules = DEFAULT_RULES, rng=None):
        self.rules = rules
        self.rng = rng or random.Random()
        self._lock = threading.RLock()
        self._safe = safe_squares(rules)

        self.phase = Phase.WAITING
        self.players: dict[str, Player] = {}
        self.order: list[str] = []          # orden de turnos (por cuadrante)
        self.current: str | None = None
        self.step: TurnStep | None = None
        self.dice: tuple | None = None
        self.remaining: list[int] = []      # dados aún sin usar en este lanzamiento
        self.bonus = 0                      # casillas de bono por capturas
        self.goal_bonus = 0               # casillas de bono por fichas que llegan a la meta
        self.pair_streak = 0
        self.jail_attempts_left = 0
        self.winner: str | None = None
        self._first_rolls: dict[str, int] = {}
        self._contenders: list[str] = []

    # ------------------------------------------------------------------ lobby
    @synchronized
    def add_player(self, name: str, color: str):
        if self.phase != Phase.WAITING:
            raise GameError("La partida ya está en curso")
        if len(self.players) >= self.rules.max_players:
            raise GameError("Partida llena")
        if name in self.players:
            raise GameError("Nombre de usuario ya en uso")
        if color not in COLORS:
            raise GameError(f"Color inválido: {color}")
        if any(p.color == color for p in self.players.values()):
            raise GameError("Ese color ya fue elegido")
        self.players[name] = Player(
            name=name, color=color, quadrant=COLORS.index(color),
            pieces=[Piece(i) for i in range(self.rules.pieces_per_player)],
        )
        return [_ev("player_joined", player=name, color=color)]

    @synchronized
    def remove_player(self, name: str):
        if self.phase != Phase.WAITING:
            raise GameError("No se puede salir del lobby con la partida en curso")
        self.players.pop(name, None)
        return [_ev("player_left", player=name)]

    @synchronized
    def start(self):
        if self.phase != Phase.WAITING:
            raise GameError("La partida ya inició")
        if len(self.players) < self.rules.min_players:
            raise GameError(f"Se necesitan mínimo {self.rules.min_players} jugadores")
        self.order = sorted(self.players, key=lambda n: self.players[n].quadrant)
        self.phase = Phase.ROLLING_FOR_FIRST
        self._contenders = list(self.order)
        self._first_rolls = {}
        return [_ev("game_started", order=self.order)]

    # --------------------------------------------------- primer turno (dados)
    @synchronized
    def pending_first_rollers(self) -> list:
        """Jugadores que aún deben lanzar para decidir el primer turno."""
        if self.phase != Phase.ROLLING_FOR_FIRST:
            return []
        return [n for n in self._contenders if n not in self._first_rolls]

    @synchronized
    def roll_for_first(self, name: str):
        if self.phase != Phase.ROLLING_FOR_FIRST:
            raise GameError("No se está decidiendo el primer turno")
        if name not in self._contenders or name in self._first_rolls:
            raise GameError("No te corresponde lanzar ahora")
        d = (self.rng.randint(1, 6), self.rng.randint(1, 6))
        self._first_rolls[name] = sum(d)
        events = [_ev("first_roll", player=name, dice=d, total=sum(d))]
        if len(self._first_rolls) < len(self._contenders):
            return events
        best = max(self._first_rolls.values())
        winners = [n for n in self._contenders if self._first_rolls[n] == best]
        if len(winners) > 1:                       # empate: repiten solo los empatados
            self._contenders, self._first_rolls = winners, {}
            events.append(_ev("first_roll_tie", players=winners))
            return events
        self.phase = Phase.PLAYING
        return events + self._begin_turn(winners[0])

    # ------------------------------------------------------------------ turno
    def _begin_turn(self, name: str):
        p = self.players[name]
        self.current, self.step = name, TurnStep.ROLL
        self.dice, self.remaining, self.pair_streak, self.bonus = None, [], 0, 0
        self.goal_bonus = 0
        goal = self.rules.goal_progress
        needs_exit = not p.in_play(goal) and p.in_jail(goal)
        self.jail_attempts_left = self.rules.jail_attempts if needs_exit else 0
        return [_ev("turn", player=name, jail_attempts=self.jail_attempts_left)]

    def _end_turn(self):
        i = self.order.index(self.current)
        return self._begin_turn(self.order[(i + 1) % len(self.order)])

    def _require(self, name: str, step: TurnStep):
        if self.phase != Phase.PLAYING:
            raise GameError("La partida no está en juego")
        if name != self.current:
            raise GameError("No es tu turno")
        if self.step != step:
            raise GameError(f"Acción inválida ahora (se esperaba: {self.step.value})")

    @property
    def _is_pair(self) -> bool:
        return self.dice is not None and self.dice[0] == self.dice[1]

    @synchronized
    def roll(self, name: str):
        self._require(name, TurnStep.ROLL)
        self.dice = (self.rng.randint(1, 6), self.rng.randint(1, 6))
        self.pair_streak = self.pair_streak + 1 if self._is_pair else 0
        events = [_ev("dice", player=name, dice=self.dice, pair=self._is_pair,
                      pair_streak=self.pair_streak)]

        if self._is_pair and self.pair_streak >= self.rules.pairs_for_penalty:
            # Tres pares consecutivos: se sacrifica automaticamente la ficha mas adelantada a menos de que este en casilla de color
            self.remaining = []
            events += self._apply_triple_pair_penalty(self.players[name])
            return events + self._end_turn()

        self.remaining = list(self.dice)
        if self.legal_moves(name):
            self.step = TurnStep.MOVE
            return events
        return events + self._on_no_moves()

    def _apply_triple_pair_penalty(self, player: Player):
        """Envia a la carcel la ficha mas adelantada que aun sea vulnerable."""
        eligible = [
            piece for piece in player.pieces
            if 0 <= piece.progress < self.rules.lane_start
        ]
        if not eligible:
            return [_ev("triple_pair_penalty", player=player.name,
                        piece_id=None, from_progress=None,
                        message="No hay fichas vulnerables para enviar a la carcel")]

        # max() conserva la primera ficha en caso de empate: desempate por id.
        piece = max(eligible, key=lambda candidate: (candidate.progress, -candidate.id))
        previous = piece.progress
        piece.progress = JAIL
        return [_ev("triple_pair_penalty", player=player.name,
                    piece_id=piece.id, from_progress=previous)]

    def _on_no_moves(self):
        """Sin jugadas posibles con el lanzamiento actual."""
        if self.jail_attempts_left > 0:            # modo cárcel: gastar intento
            self.jail_attempts_left -= 1
            if self.jail_attempts_left > 0:
                self.step, self.remaining = TurnStep.ROLL, []
                return [_ev("jail_retry", attempts_left=self.jail_attempts_left)]
            return [_ev("no_moves")] + self._end_turn()
        return [_ev("no_moves")] + self._finish_roll()

    def _finish_roll(self):
        """Terminó el lanzamiento: con pares se conserva el turno (el bono no usado se pierde)."""
        pair = self._is_pair
        self.remaining, self.bonus, self.goal_bonus = [], 0, 0
        if pair:
            self.step = TurnStep.ROLL
            return [_ev("extra_roll", player=self.current)]
        return self._end_turn()

    # ----------------------------------------------------- bloqueos (barreras)
    def _barriers_of(self, player: Player) -> set:
        """Casillas del circuito donde el jugador tiene 2 o más fichas."""
        counts = {}
        for pc in player.pieces:
            sq = square_of(self.rules, player.quadrant, pc.progress)
            if sq is not None:
                counts[sq] = counts.get(sq, 0) + 1
        return {sq for sq, n in counts.items() if n >= 2}

    def _enemy_barriers(self, mover: Player) -> set:
        """Casillas ocupadas por 2 o más fichas rivales, aunque sean de colores distintos."""
        counts = {}
        for pl in self.players.values():
            if pl is mover:
                continue
            for pc in pl.pieces:
                sq = square_of(self.rules, pl.quadrant, pc.progress)
                if sq is not None:
                    counts[sq] = counts.get(sq, 0) + 1
        return {sq for sq, n in counts.items() if n >= 2}

    def _own_count(self, player: Player, sq: int) -> int:
        return sum(1 for pc in player.pieces
                   if square_of(self.rules, player.quadrant, pc.progress) == sq)

    # ----------------------------------------------------------------- jugadas
    def _resolve(self, player: Player, piece: Piece, steps: int, bonus: bool = False):
        """Jugada resultante de avanzar `piece` `steps` casillas, o None si es ilegal."""
        r = self.rules
        goal = r.goal_progress
        if piece.progress >= goal:
            return None
        if piece.progress == JAIL:
            if bonus or not self._is_pair:          # solo se sale con pares (no con bono)
                return None
            kind, to, path = "exit", 0, [0]
        else:
            to = piece.progress + steps
            if to > goal:
                if r.exact_goal:
                    return None
                to = goal
            kind = "goal" if to == goal else "move"
            path = range(piece.progress + 1, to + 1)

        # La salida de la carcel tambien cuenta como una llegada a la
        # casilla de salida: nunca puede dejar tres fichas propias juntas.
        # Esta comprobacion debe estar fuera del bloque de barreras porque
        # las jugadas "exit" no recorren el circuito como un movimiento normal.
        if kind == "exit":
            exit_square = square_of(r, player.quadrant, to)
            if exit_square is not None and self._own_count(player, exit_square) >= 2:
                return None

        if r.barriers and kind != "exit":
            enemy, own = self._enemy_barriers(player), self._barriers_of(player)
            for p in path:
                sq = square_of(r, player.quadrant, p)
                if sq is None:
                    continue
                if sq in enemy:                      # no se puede pasar ni caer en un bloqueo ajeno
                    return None
                if r.barrier_blocks_owner and p < to and sq in own:
                    return None
            sq_to = square_of(r, player.quadrant, to)
            if sq_to is not None:
                own_at_target = self._own_count(player, sq_to)
                enemy_at_target = sum(
                    1
                    for other in self.players.values()
                    if other is not player
                    for op in other.pieces
                    if square_of(r, other.quadrant, op.progress) == sq_to
                )
                if own_at_target >= 2:
                    return None                      # máximo 2 fichas propias por casilla
                # No permitir formar una barrera de dos fichas propias
                # encima de una ficha rival (crearía 3 fichas en la casilla).
                if own_at_target >= 1 and enemy_at_target >= 1:
                    return None
        return Move(piece.id, None if bonus else steps, kind, piece.progress, to,
                    bonus=bonus, steps=steps)

    @synchronized
    def legal_moves(self, name: str):
        if self.phase != Phase.PLAYING or name != self.current:
            return []
        player = self.players[name]
        moves = []
        for die in sorted(set(self.remaining)):
            for piece in player.pieces:
                m = self._resolve(player, piece, die)
                if m:
                    moves.append(m)
        # El bono de captura se consume en bloques fijos de 10 casillas.
        # Si hay 20 puntos acumulados, se podrán realizar dos movimientos de 10.
        bonus_steps = self.rules.capture_bonus
        if bonus_steps > 0 and self.bonus >= bonus_steps:
            for piece in player.pieces:
                m = self._resolve(player, piece, bonus_steps, bonus=True)
                if m:
                    moves.append(m)
        # Cada ficha que llega a la meta concede un movimiento independiente de 7.
        if self.goal_bonus >= 7:
            for piece in player.pieces:
                m = self._resolve(player, piece, 7, bonus=True)
                if m:
                    moves.append(m)
        return moves

    def _find_piece(self, player: Player, piece_id: int) -> Piece:
        piece = next((p for p in player.pieces if p.id == piece_id), None)
        if piece is None:
            raise GameError("Ficha inexistente")
        return piece

    @synchronized
    def move(self, name: str, piece_id: int, die: int):
        self._require(name, TurnStep.MOVE)
        player = self.players[name]
        if die not in self.remaining:
            raise GameError("Ese dado no está disponible")
        piece = self._find_piece(player, piece_id)
        mv = self._resolve(player, piece, die)
        if mv is None:
            raise GameError("Jugada ilegal")
        self.remaining.remove(die)
        if mv.kind == "exit":
            self.jail_attempts_left = 0
        return self._apply(player, piece, mv)

    @synchronized
    def bonus_move(self, name: str, piece_id: int, steps: int):
        """Gasta `steps` casillas del bono de captura moviendo la ficha indicada."""
        self._require(name, TurnStep.MOVE)
        player = self.players[name]
        if not isinstance(steps, int):
            raise GameError("Cantidad de bono inválida")
        if steps == self.rules.capture_bonus and self.bonus >= steps and steps > 0:
            source = "capture"
        elif steps == 7 and self.goal_bonus >= 7:
            source = "goal"
        else:
            raise GameError("No tienes ese bono disponible")
        piece = self._find_piece(player, piece_id)
        mv = self._resolve(player, piece, steps, bonus=True)
        if mv is None:
            raise GameError("Jugada ilegal")
        if source == "capture":
            self.bonus -= steps
        else:
            self.goal_bonus -= steps
        return self._apply(player, piece, mv)

    def _apply(self, player: Player, piece: Piece, mv: Move):
        piece.progress = mv.to_progress
        events = [_ev("move", player=player.name, **mv.to_dict())]
        if mv.kind == "goal":
            self.goal_bonus += 7
            events.append(_ev("goal_bonus", player=player.name, piece_id=piece.id,
                              amount=7, goal_bonus_total=self.goal_bonus))
        if mv.kind == "exit":
            events += self._resolve_exit_capture(player, piece)
        else:
            events += self._resolve_captures(player, piece)
        if self._check_win(player):
            return events + [_ev("win", player=player.name)]
        if (not self.remaining and self.bonus == 0 and self.goal_bonus == 0) or not self.legal_moves(player.name):
            events += self._finish_roll()
        return events

    def _resolve_exit_capture(self, mover: Player, piece: Piece):
        """Al salir con pares, captura a todos los rivales en la casilla de salida.

        Las fichas aliadas no se capturan ni protegen a los rivales: si hay una
        aliada y una o mas rivales, todas las rivales vuelven a la carcel.
        """
        sq = square_of(self.rules, mover.quadrant, piece.progress)
        if sq is None:
            return []

        events = []
        for other in self.players.values():
            if other is mover:
                continue
            for op in other.pieces:
                if square_of(self.rules, other.quadrant, op.progress) == sq:
                    op.progress = JAIL
                    events.append(_ev("capture", by=mover.name, victim=other.name,
                                      victim_piece=op.id, square=sq, reason="exit"))

        if events and self.rules.capture_bonus > 0:
            amount = self.rules.capture_bonus * len(events)
            self.bonus += amount
            events.append(_ev("capture_bonus", player=mover.name, amount=amount,
                              bonus_total=self.bonus))
        return events

    def _resolve_captures(self, mover: Player, piece: Piece):
        sq = square_of(self.rules, mover.quadrant, piece.progress)
        if sq is None or sq in self._safe:          # seguros, salidas, pasillo: sin efecto
            return []
        events = []
        for other in self.players.values():
            if other is mover:
                continue
            for op in other.pieces:
                if square_of(self.rules, other.quadrant, op.progress) == sq:
                    op.progress = JAIL
                    events.append(_ev("capture", by=mover.name, victim=other.name,
                                      victim_piece=op.id, square=sq))
        if events and self.rules.capture_bonus > 0:
            amount = self.rules.capture_bonus * len(events)
            self.bonus += amount
            events.append(_ev("capture_bonus", player=mover.name, amount=amount,
                              bonus_total=self.bonus))
        return events


    def _check_win(self, player: Player) -> bool:
        goal = self.rules.goal_progress
        if len(player.at_goal(goal)) == len(player.pieces):
            self.phase, self.winner, self.step = Phase.FINISHED, player.name, None
            return True
        return False

    # ---------------------------------------------------------------- estado
    @synchronized
    def snapshot(self) -> dict:
        """Estado completo serializable (para enviar a los clientes)."""
        return {
            "phase": self.phase.value,
            "current": self.current,
            "step": self.step.value if self.step else None,
            "dice": self.dice,
            "remaining": list(self.remaining),
            "bonus": self.bonus,
            "goal_bonus": self.goal_bonus,
            "pair_streak": self.pair_streak,
            "jail_attempts_left": self.jail_attempts_left,
            "winner": self.winner,
            "order": list(self.order),
            "first_roll": {"pending": self.pending_first_rollers(),
                           "rolled": dict(self._first_rolls)},
            "players": [
                {"name": p.name, "color": p.color, "quadrant": p.quadrant,
                 "pieces": [{"id": pc.id, "progress": pc.progress,
                             **locate(self.rules, p.quadrant, pc.progress)}
                            for pc in p.pieces]}
                for p in self.players.values()
            ],
        }
