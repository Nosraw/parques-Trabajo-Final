"""Servidor TCP del parqués
"""

import os
import queue
import re
import select
import socket
import threading
import time

from parques_engine import COLORS, DEFAULT_RULES, GameError, ParquesGame, Phase, TurnStep
from parques_engine.board import square_of
from parques_db import DatabaseError, GameRecorder

from .protocol import ProtocolError, encode, read_json_lines
from .websocket import encode_json, handshake_response, read_ws_messages

WEB_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "web")
CONTENT_TYPES = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8",
                 ".css": "text/css; charset=utf-8", ".svg": "image/svg+xml",
                 ".png": "image/png", ".ico": "image/x-icon", ".json": "application/json"}


class Connection:
    def __init__(self, sock, addr):
        self.sock, self.addr = sock, addr
        self.name = None                      # None = aún no se ha unido a la partida
        self.user = None                      # {"id", "username"} si inició sesión
        self.auth_failures = 0
        self.mode = "tcp"                     # "tcp" (JSON por línea) o "ws" (WebSocket)
        self.outbox = queue.Queue()
        self.alive = True
        threading.Thread(target=self._writer, daemon=True).start()

    def send(self, msg):
        """msg: dict (se codifica según el modo) o bytes ya listos para enviar."""
        if self.alive:
            self.outbox.put(msg)

    def close(self):
        self.outbox.put(None)                 # el hilo escritor vacía la cola y cierra

    def _writer(self):
        try:
            while True:
                msg = self.outbox.get()
                if msg is None:
                    break
                if isinstance(msg, bytes):
                    data = msg
                else:
                    data = encode_json(msg) if self.mode == "ws" else encode(msg)
                self.sock.sendall(data)
        except OSError:
            pass
        finally:
            self.alive = False
            try:
                self.sock.shutdown(socket.SHUT_RDWR)   # cierra de verdad aunque el hilo lector tenga makefile()
            except OSError:
                pass
            try:
                self.sock.close()
            except OSError:
                pass


class ParquesServer:
    MAX_AUTH_FAILURES = 5

    def __init__(self, host="0.0.0.0", port=5050, rules=DEFAULT_RULES, bot_delay=1.15, rng=None,
                 db=None, require_login=False):
        self.host, self.port = host, port
        self.rules, self.rng, self.bot_delay = rules, rng, bot_delay
        self.db = db                         
        self.require_login = bool(require_login and db is not None)
        self.recorder = GameRecorder(db) if db is not None else None
        self.user_ids: dict = {}               # nombre en la partida -> id de usuario
        self.lock = threading.RLock()
        self.conns: set = set()
        self.by_name: dict = {}
        self.bots: set = set()                # nombres que juega el servidor
        self.bot_difficulty = "medio"          # facil | medio | extremo
        self.disconnected: set = set()        # humanos caídos (pueden volver con el mismo nombre)
        self.game = ParquesGame(rules=rules, rng=rng)
        self._autoplaying = False
        self._stop = threading.Event()
        self._sock = None

    # ------------------------------------------------------------- ciclo de vida
    def start(self, background=False):
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._sock.bind((self.host, self.port))
        self._sock.listen()
        self._sock.settimeout(0.5)
        self.port = self._sock.getsockname()[1]
        if background:
            threading.Thread(target=self._accept_loop, daemon=True).start()
        else:
            self._accept_loop()
        return self.port

    def stop(self):
        self._stop.set()
        with self.lock:
            for c in list(self.conns):
                c.close()
        if self._sock:
            self._sock.close()

    def _accept_loop(self):
        print(f"[servidor] escuchando en {self.host}:{self.port}")
        while not self._stop.is_set():
            try:
                sock, addr = self._sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            sock.settimeout(None)
            conn = Connection(sock, addr)
            with self.lock:
                self.conns.add(conn)
            threading.Thread(target=self._client_loop, args=(conn,), daemon=True).start()

    # ------------------------------------------------------------- hilo por cliente
    def _client_loop(self, conn):
        f = conn.sock.makefile("rb")
        try:
            hablo_primero = bool(select.select([conn.sock], [], [], 0.3)[0])
            if hablo_primero and f.peek(1)[:1] == b"G":         # petición HTTP (navegador)
                if not self._handle_http(conn, f):
                    return
            else:
                print(f"[servidor] conexión TCP de {conn.addr}")
            conn.send({"type": "hello", "accounts": self.db is not None, "require_login": self.require_login})
            msgs = read_ws_messages(f, conn.send) if conn.mode == "ws" else read_json_lines(f)
            for msg in msgs:
                try:
                    self._dispatch(conn, msg)
                except GameError as e:
                    conn.send({"type": "error", "message": str(e)})
        except ProtocolError as e:
            conn.send({"type": "error", "message": str(e)})
        except OSError:
            pass
        finally:
            self._on_disconnect(conn)

    def _handle_http(self, conn, f):
        """Atiende GET: handshake WebSocket en /ws o archivos estáticos de web/.
        Devuelve True si la conexión pasó a WebSocket."""
        request = f.readline(8192).decode("latin-1").strip().split()
        headers = {}
        for _ in range(100):
            line = f.readline(8192).decode("latin-1").strip()
            if not line:
                break
            k, _, v = line.partition(":")
            headers[k.strip().lower()] = v.strip()
        path = request[1].split("?")[0] if len(request) >= 2 else "/"

        if path == "/ws" and headers.get("upgrade", "").lower() == "websocket" \
                and "sec-websocket-key" in headers:
            conn.mode = "ws"
            conn.send(handshake_response(headers["sec-websocket-key"]))
            print(f"[servidor] conexión WebSocket de {conn.addr}")
            return True

        name = "index.html" if path == "/" else path.lstrip("/")
        full = os.path.join(WEB_DIR, name)
        if re.fullmatch(r"[\w.\-]+", name) and os.path.isfile(full):
            with open(full, "rb") as fh:
                body = fh.read()
            ctype = CONTENT_TYPES.get(os.path.splitext(name)[1], "application/octet-stream")
            status = "200 OK"
        else:
            body, ctype, status = "No encontrado".encode(), "text/plain; charset=utf-8", "404 Not Found"
        conn.send((f"HTTP/1.1 {status}\r\nContent-Type: {ctype}\r\n"
                   f"Content-Length: {len(body)}\r\nCache-Control: no-cache\r\n"
                   "Connection: close\r\n\r\n").encode() + body)
        conn.close()
        return False

    def _dispatch(self, conn, msg):
        t = msg["type"]
        if t == "ping":
            return conn.send({"type": "pong"})
        if t == "state":
            with self.lock:
                return self._send_update(conn, [], self.game.snapshot())
        if t in ("register", "login"):
            return self._auth(conn, msg, register=(t == "register"))
        if t == "logout":
            return self._logout(conn)
        if t in ("ranking", "stats", "history", "win_probability"):
            return self._query(conn, t, msg)
        if t == "join":
            return self._join(conn, msg)
        if conn.name is None:
            raise GameError("Primero debes unirte con 'join'")

        g, me = self.game, conn.name
        if t == "start":
            return self._act(lambda: g.start())
        if t == "add_bot":
            return self._add_bot()
        if t == "set_bot_difficulty":
            return self._set_bot_difficulty(conn, msg)
        if t == "roll":
            if g.phase == Phase.ROLLING_FOR_FIRST:
                return self._act(lambda: g.roll_for_first(me))
            return self._act(lambda: g.roll(me))
        if t == "move":
            piece, die = self._int(msg, "piece"), self._int(msg, "die")
            return self._act(lambda: g.move(me, piece, die))
        if t == "bonus":
            piece, steps = self._int(msg, "piece"), self._int(msg, "steps")
            return self._act(lambda: g.bonus_move(me, piece, steps))
        if t == "new_game":
            return self._new_game()
        raise GameError(f"Tipo de mensaje desconocido: {t}")

    @staticmethod
    def _int(msg, key):
        v = msg.get(key)
        if not isinstance(v, int) or isinstance(v, bool):
            raise GameError(f"Falta el campo entero '{key}'")
        return v

    # ------------------------------------------------------------- acciones
    def _act(self, fn):
        """Aplica una acción del motor y la difunde; luego deja jugar a los bots."""
        with self.lock:
            events = fn()
            self._broadcast(events)
        self._autoplay()

    def _join(self, conn, msg):
        color = msg.get("color")
        user = conn.user
        if user is not None:
            name = user["username"]                       # con sesión, el nombre en la mesa es el usuario
        else:
            if self.require_login:
                raise GameError("Debes iniciar sesión o registrarte para jugar")
            name = str(msg.get("name", "")).strip()
            if not (1 <= len(name) <= 20):
                raise GameError("El nombre debe tener entre 1 y 20 caracteres")
            if self.db is not None and self.db.user_exists(name):
                raise GameError("Ese nombre pertenece a un usuario registrado: inicia sesión para usarlo")
        with self.lock:
            if conn.name is not None:
                raise GameError("Ya estás en la partida")
            if name in self.disconnected and name not in self.by_name:   # vuelve a su puesto
                self.disconnected.discard(name)
                self.bots.discard(name)
                conn.name = name
                self.by_name[name] = conn
                if user is not None:
                    self.user_ids[name] = user["id"]
                color = self.game.players[name].color
                conn.send({"type": "joined", "you": name, "color": color, "config": self._config()})
                self._broadcast([{"type": "player_reconnected", "player": name}])
                return
            events = self.game.add_player(name, color)   # lanza GameError si hay bloqueo
            conn.name = name
            self.by_name[name] = conn
            if user is not None:
                self.user_ids[name] = user["id"]
            conn.send({"type": "joined", "you": name, "color": color, "config": self._config()})
            events += self._maybe_autostart()
            self._broadcast(events)
        self._autoplay()

    # ------------------------------------------------------------- cuentas y estadísticas
    def _need_db(self):
        if self.db is None:
            raise GameError("Las cuentas y estadísticas no están habilitadas en este servidor")

    def _auth(self, conn, msg, register):
        self._need_db()
        if conn.name is not None:
            raise GameError("No puedes cambiar de cuenta durante una partida")
        if conn.auth_failures >= self.MAX_AUTH_FAILURES:
            conn.send({"type": "error", "message": "Demasiados intentos fallidos. Vuelve a conectarte."})
            conn.close()
            return
        try:
            if register:
                user = self.db.register(msg.get("username"), msg.get("password"))
            else:
                user = self.db.authenticate(msg.get("username"), msg.get("password"))
        except DatabaseError as e:
            conn.auth_failures += 1
            raise GameError(str(e))
        conn.auth_failures = 0
        conn.user = user
        conn.send({"type": "auth_ok", "username": user["username"], "created": register})

    def _logout(self, conn):
        if conn.name is not None:
            raise GameError("No puedes cerrar sesión durante una partida")
        conn.user = None
        conn.send({"type": "logged_out"})

    def _query(self, conn, t, msg):
        self._need_db()
        try:
            limit = max(1, min(int(msg.get("limit", 10)), 50))
        except (TypeError, ValueError):
            raise GameError("'limit' debe ser un número")
        username = msg.get("username") or (conn.user["username"] if conn.user else None)
        try:
            if t == "ranking":
                conn.send({"type": "ranking", "rows": self.db.ranking(limit)})
                return
            if not username:
                raise GameError("Indica un usuario o inicia sesión")
            if t == "stats":
                conn.send({"type": "stats", **self.db.user_stats(username)})
            elif t == "history":
                conn.send({"type": "history", "username": self.db.get_user(username)["username"]
                           if self.db.get_user(username) else username,
                           "games": self.db.history(username, limit)})
            else:
                opponents = msg.get("opponents")
                if opponents is not None and (not isinstance(opponents, list) or len(opponents) > 3
                                              or not all(isinstance(o, str) for o in opponents)):
                    raise GameError("'opponents' debe ser una lista de hasta 3 nombres")
                players = msg.get("players")
                if players is not None and (not isinstance(players, int) or isinstance(players, bool)):
                    raise GameError("'players' debe ser un entero")
                conn.send({"type": "win_probability",
                           **self.db.win_probability(username, opponents or None, players)})
        except DatabaseError as e:
            raise GameError(str(e))

    def _config(self):
        r = self.rules
        return {"circuit_len": r.circuit_len, "lane_len": r.lane_len,
                "quadrant_len": r.quadrant_len, "lane_start": r.lane_start,
                "goal_progress": r.goal_progress, "safe_offsets": list(r.safe_offsets),
                "capture_bonus": r.capture_bonus, "barriers": r.barriers,
                "colors": list(COLORS)}

    def _set_bot_difficulty(self, conn, msg):
        """Cambia el nivel compartido de los bots mientras la sala está en lobby."""
        difficulty = str(msg.get("difficulty", "")).strip().lower()
        labels = {"facil": "Fácil", "medio": "Medio", "extremo": "Extremo"}
        if difficulty not in labels:
            raise GameError("Dificultad inválida. Usa fácil, medio o extremo.")
        with self.lock:
            if self.game.phase != Phase.WAITING:
                raise GameError("La dificultad solo se puede cambiar antes de iniciar la partida.")
            self.bot_difficulty = difficulty
            self._broadcast([{"type": "bot_difficulty", "difficulty": difficulty,
                              "label": labels[difficulty]}])
            conn.send({"type": "bot_difficulty_set", "difficulty": difficulty,
                       "label": labels[difficulty]})

    def _add_bot(self):
        with self.lock:
            if self.game.phase != Phase.WAITING:
                raise GameError("Solo se pueden añadir bots en el lobby")
            taken = {p.color for p in self.game.players.values()}
            color = next((c for c in COLORS if c not in taken), None)
            if color is None:
                raise GameError("Partida llena")
            name = f"Bot-{color}"
            events = self.game.add_player(name, color)
            self.bots.add(name)
            events += self._maybe_autostart()
            self._broadcast(events)
        self._autoplay()

    def _maybe_autostart(self):
        if len(self.game.players) == self.rules.max_players:
            return self.game.start()
        return []

    def _new_game(self):
        with self.lock:
            if self.game.phase != Phase.FINISHED:
                raise GameError("La partida actual no ha terminado")
            self._reset()

    def _reset(self):
        if self.recorder is not None:
            self.recorder.abandon()                   # una partida sin terminar no se registra
        self.user_ids.clear()
        self.game = ParquesGame(rules=self.rules, rng=self.rng)
        self.bots.clear()
        self.disconnected.clear()
        self.by_name.clear()
        for c in self.conns:
            c.name = None
            c.send({"type": "reset"})

    def _on_disconnect(self, conn):
        with self.lock:
            self.conns.discard(conn)
            conn.close()
            name = conn.name
            if name is not None:
                print(f"[servidor] desconexión de {conn.addr} ({name})")
            if name is not None:
                self.by_name.pop(name, None)
                if self.game.phase == Phase.WAITING:
                    self._broadcast(self.game.remove_player(name))
                else:                                   # el servidor juega por él
                    self.bots.add(name)
                    self.disconnected.add(name)
                    self._broadcast([{"type": "player_disconnected", "player": name}])
            if not any(c.name for c in self.conns) and self.game.players:
                self._reset()                           # no quedan humanos: partida nueva
        self._autoplay()

    # ------------------------------------------------------------- difusión
    def _send_update(self, conn, events, snapshot):
        snapshot = dict(snapshot)
        snapshot["bot_difficulty"] = self.bot_difficulty
        legal = []
        if conn.name and self.game.phase == Phase.PLAYING and conn.name == self.game.current:
            legal = [m.to_dict() for m in self.game.legal_moves(conn.name)]
        conn.send({"type": "update", "events": events, "state": snapshot, "legal_moves": legal})

    def _record(self, events):
        """Guarda la partida en la base de datos cuando termina (un fallo aquí no detiene el juego)."""
        if self.recorder is None:
            return
        try:
            if any(e["type"] == "game_started" for e in events):
                self.recorder.begin(self.game, self.user_ids, self.bots, self.bot_difficulty)
            game_id = self.recorder.observe(self.game, events)
            if game_id is not None:
                events.append({"type": "game_recorded", "game_id": game_id})
        except Exception as ex:                      # noqa: BLE001
            print(f"[servidor] no se pudo guardar la partida: {ex}")
            self.recorder.abandon()

    def _broadcast(self, events):
        self._record(events)
        snap = self.game.snapshot()
        snap["bot_difficulty"] = self.bot_difficulty
        for c in list(self.conns):
            if c.name is not None:
                self._send_update(c, events, snap)

    # ------------------------------------------------------------- bots
    def _bot_move_score(self, player, move):
        """Puntúa una jugada según el nivel elegido para los bots."""
        g = self.game
        rules = self.rules
        goal = rules.goal_progress
        difficulty = self.bot_difficulty
        piece = next(p for p in player.pieces if p.id == move.piece_id)

        # Fácil: estrategia sencilla y algo de aleatoriedad para que cometa errores.
        if difficulty == "facil":
            score = 0.0
            if move.kind == "goal":
                score += 125
            elif move.kind == "exit":
                score += 24
            score += max(0, move.to_progress - move.from_progress) * 1.15
            target = square_of(rules, player.quadrant, move.to_progress)
            if target is not None and target not in g._safe:
                captured = sum(
                    1 for enemy in g.players.values() if enemy is not player
                    for enemy_piece in enemy.pieces
                    if square_of(rules, enemy.quadrant, enemy_piece.progress) == target
                )
                score += captured * 42
            # Variación intencional: el bot fácil no siempre elige la jugada óptima.
            score += g.rng.uniform(-22, 22)
            return score

        # Medio: heurística equilibrada, con capturas y seguridad como prioridades.
        if difficulty == "medio":
            score = 0.0
            if move.kind == "goal":
                score += 260
            elif move.kind == "exit":
                score += 55
            score += max(0, move.to_progress - move.from_progress) * 1.8

            target_square = square_of(rules, player.quadrant, move.to_progress)
            if target_square is not None and target_square not in g._safe:
                captured = sum(
                    1 for enemy in g.players.values() if enemy is not player
                    for enemy_piece in enemy.pieces
                    if square_of(rules, enemy.quadrant, enemy_piece.progress) == target_square
                )
                score += captured * 230
                danger = any(
                    enemy_square is not None and 1 <= (target_square - enemy_square) % rules.circuit_len <= 6
                    for enemy in g.players.values() if enemy is not player
                    for enemy_piece in enemy.pieces
                    for enemy_square in [square_of(rules, enemy.quadrant, enemy_piece.progress)]
                )
                if danger:
                    score -= 85
            else:
                score += 18

            origin_square = square_of(rules, player.quadrant, move.from_progress)
            if origin_square is not None and origin_square not in g._safe:
                threatened = any(
                    enemy_square is not None and 1 <= (origin_square - enemy_square) % rules.circuit_len <= 6
                    for enemy in g.players.values() if enemy is not player
                    for enemy_piece in enemy.pieces
                    for enemy_square in [square_of(rules, enemy.quadrant, enemy_piece.progress)]
                )
                if threatened:
                    score += 45

            furthest = max((p.progress for p in player.pieces if p.progress >= 0), default=0)
            if move.from_progress >= 0 and move.to_progress < goal:
                score += min(18, max(0, furthest - move.from_progress) * 0.35)
            score += (move.to_progress - move.from_progress) * 0.01
            return score

        # Extremo: más agresivo, calcula amenazas concretas y valora bloqueos.
        score = 0.0
        if move.kind == "goal":
            score += 520
        elif move.kind == "exit":
            score += 78
        score += max(0, move.to_progress - move.from_progress) * 2.15

        target_square = square_of(rules, player.quadrant, move.to_progress)
        if target_square is not None and target_square not in g._safe:
            captured = sum(
                1 for enemy in g.players.values() if enemy is not player
                for enemy_piece in enemy.pieces
                if square_of(rules, enemy.quadrant, enemy_piece.progress) == target_square
            )
            score += captured * 390

            # Una pareja propia forma un bloqueo: es mucho más difícil de capturar.
            own_after = g._own_count(player, target_square) + (0 if piece.progress >= 0 and square_of(rules, player.quadrant, piece.progress) == target_square else 1)
            if own_after >= 2:
                score += 105
            else:
                threats = 0
                for enemy in g.players.values():
                    if enemy is player:
                        continue
                    enemy_barriers = g._barriers_of(enemy)
                    for enemy_piece in enemy.pieces:
                        enemy_square = square_of(rules, enemy.quadrant, enemy_piece.progress)
                        if enemy_square is None:
                            continue
                        distance = (target_square - enemy_square) % rules.circuit_len
                        if not 1 <= distance <= 6:
                            continue
                        # No cuenta una amenaza si un bloqueo ajeno corta el recorrido.
                        blocked = any(
                            ((enemy_square + step) % rules.circuit_len) in enemy_barriers
                            for step in range(1, distance)
                        )
                        if not blocked:
                            threats += 1
                score -= threats * 155
        else:
            score += 28

        # Premia escapar de una amenaza y evita romper bloqueos propios útiles.
        origin_square = square_of(rules, player.quadrant, move.from_progress)
        if origin_square is not None and origin_square not in g._safe:
            origin_threats = 0
            for enemy in g.players.values():
                if enemy is player:
                    continue
                for enemy_piece in enemy.pieces:
                    enemy_square = square_of(rules, enemy.quadrant, enemy_piece.progress)
                    if enemy_square is not None and 1 <= (origin_square - enemy_square) % rules.circuit_len <= 6:
                        origin_threats += 1
            score += min(origin_threats, 3) * 85
            if g._own_count(player, origin_square) >= 2:
                score -= 55  # no deshace un bloqueo salvo que haya una buena razón

        # Favorece desarrollar fichas rezagadas sin abandonar las más avanzadas.
        active = [p.progress for p in player.pieces if 0 <= p.progress < goal]
        if active and move.from_progress >= 0 and move.to_progress < goal:
            furthest = max(active)
            score += min(30, max(0, furthest - move.from_progress) * 0.65)
        score += (move.to_progress - move.from_progress) * 0.02
        # Desempate pequeño y reproducible usando el RNG de la partida.
        score += g.rng.random() * 0.05
        return score

    def _bot_choose_move(self, player, moves):
        if not moves:
            return None
        return max(moves, key=lambda m: self._bot_move_score(player, m))

    def _bot_step(self):
        g = self.game
        if g.phase == Phase.ROLLING_FOR_FIRST:
            for n in g.pending_first_rollers():
                if n in self.bots:
                    return g.roll_for_first(n)
        elif g.phase == Phase.PLAYING and g.current in self.bots:
            me = g.current
            if g.step == TurnStep.ROLL:
                return g.roll(me)
            if g.step == TurnStep.MOVE:
                player = g.players[me]
                move = self._bot_choose_move(player, g.legal_moves(me))
                if move is None:
                    return None
                if move.bonus:
                    return g.bonus_move(me, move.piece_id, move.steps)
                return g.move(me, move.piece_id, move.die)
        return None

    def _autoplay(self):
        with self.lock:
            if self._autoplaying:
                return
            self._autoplaying = True
        try:
            while True:
                with self.lock:
                    events = self._bot_step()
                    if events is None:
                        self._autoplaying = False
                        return
                    self._broadcast(events)
                if self.bot_delay:
                    time.sleep(self.bot_delay)
        except BaseException:
            with self.lock:
                self._autoplaying = False
            raise
