"""Base de datos SQLite: usuarios, partidas y estadísticas.

- Una sola conexión compartida protegida por un RLock.
- Contraseñas con PBKDF2-HMAC-SHA256.
- Todas las consultas usan parámetros.
"""
import hashlib
import hmac
import os
import re
import sqlite3
import threading
from datetime import datetime, timezone

from . import stats

USERNAME_RE = re.compile(r"[\w.\-]{3,20}")
PASSWORD_MIN, PASSWORD_MAX = 6, 128
DEFAULT_ITERATIONS = 200_000

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    username    TEXT    NOT NULL UNIQUE COLLATE NOCASE,
    salt        BLOB    NOT NULL,
    pw_hash     BLOB    NOT NULL,
    iterations  INTEGER NOT NULL,
    created_at  TEXT    NOT NULL
);
CREATE TABLE IF NOT EXISTS games (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at     TEXT    NOT NULL,
    finished_at    TEXT    NOT NULL,
    duration_s     REAL    NOT NULL,
    num_players    INTEGER NOT NULL,
    turns          INTEGER NOT NULL,
    bot_difficulty TEXT,
    winner_name    TEXT    NOT NULL,
    winner_user_id INTEGER REFERENCES users(id)
);
CREATE TABLE IF NOT EXISTS game_players (
    game_id     INTEGER NOT NULL REFERENCES games(id) ON DELETE CASCADE,
    seat        INTEGER NOT NULL,
    name        TEXT    NOT NULL,
    user_id     INTEGER REFERENCES users(id),
    is_bot      INTEGER NOT NULL,
    color       TEXT    NOT NULL,
    won         INTEGER NOT NULL,
    pieces_home INTEGER NOT NULL,
    captures    INTEGER NOT NULL,
    captured    INTEGER NOT NULL,
    turns       INTEGER NOT NULL,
    PRIMARY KEY (game_id, seat)
);
CREATE INDEX IF NOT EXISTS idx_game_players_user ON game_players(user_id);
"""


class DatabaseError(Exception):
    """Error que se le puede mostrar al usuario."""


class AuthError(DatabaseError):
    pass


class NotFoundError(DatabaseError):
    pass


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Database:
    def __init__(self, path: str = "parques.db", iterations: int = DEFAULT_ITERATIONS):
        self.path, self.iterations = path, iterations
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.execute("PRAGMA foreign_keys = ON")
            self._conn.execute("PRAGMA busy_timeout = 5000")
            if path != ":memory:":
                self._conn.execute("PRAGMA journal_mode = WAL")
            self._conn.executescript(SCHEMA)
            self._conn.commit()
        # hash falso para igualar el tiempo de respuesta cuando el usuario no existe
        self._dummy = self._hash("contraseña-falsa", b"\x00" * 16, self.iterations)

    def close(self):
        with self._lock:
            self._conn.close()




    @staticmethod
    def _hash(password: str, salt: bytes, iterations: int) -> bytes:
        return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)

    @staticmethod
    def _check_credentials(username, password):
        if not isinstance(username, str) or not USERNAME_RE.fullmatch(username.strip()):
            raise AuthError("El usuario debe tener de 3 a 20 caracteres: letras, números, punto, guion o guion bajo")
        if not isinstance(password, str) or not PASSWORD_MIN <= len(password) <= PASSWORD_MAX:
            raise AuthError(f"La contraseña debe tener entre {PASSWORD_MIN} y {PASSWORD_MAX} caracteres")
        return username.strip()

    def register(self, username, password) -> dict:
        username = self._check_credentials(username, password)
        salt = os.urandom(16)
        pw_hash = self._hash(password, salt, self.iterations)
        with self._lock:
            try:
                cur = self._conn.execute(
                    "INSERT INTO users (username, salt, pw_hash, iterations, created_at) VALUES (?,?,?,?,?)",
                    (username, salt, pw_hash, self.iterations, _now()))
                self._conn.commit()
            except sqlite3.IntegrityError:
                raise AuthError("Ese nombre de usuario ya está registrado")
            return {"id": cur.lastrowid, "username": username}

    def authenticate(self, username, password) -> dict:
        generic = AuthError("Usuario o contraseña incorrectos")
        if not isinstance(username, str) or not isinstance(password, str) or len(password) > PASSWORD_MAX:
            raise generic
        with self._lock:
            row = self._conn.execute(
                "SELECT id, username, salt, pw_hash, iterations FROM users WHERE username = ?",
                (username.strip(),)).fetchone()
        if row is None:
            hmac.compare_digest(self._hash(password, b"\x00" * 16, self.iterations), self._dummy)
            raise generic
        candidate = self._hash(password, row["salt"], row["iterations"])
        if not hmac.compare_digest(candidate, row["pw_hash"]):
            raise generic
        return {"id": row["id"], "username": row["username"]}

    def get_user(self, username):
        with self._lock:
            row = self._conn.execute("SELECT id, username, created_at FROM users WHERE username = ?",
                                     (str(username).strip(),)).fetchone()
        return dict(row) if row else None

    def user_exists(self, username) -> bool:
        return self.get_user(username) is not None

    # ------------------------------------------------------------- partidas
    def record_game(self, rec: dict) -> int:
        """Guarda una partida terminada. `rec` trae los datos de la partida y la lista `players`."""
        with self._lock:
            cur = self._conn.execute(
                "INSERT INTO games (started_at, finished_at, duration_s, num_players, turns, bot_difficulty,"
                " winner_name, winner_user_id) VALUES (?,?,?,?,?,?,?,?)",
                (rec["started_at"], rec["finished_at"], rec["duration_s"], len(rec["players"]), rec["turns"],
                 rec.get("bot_difficulty"), rec["winner_name"], rec.get("winner_user_id")))
            game_id = cur.lastrowid
            self._conn.executemany(
                "INSERT INTO game_players (game_id, seat, name, user_id, is_bot, color, won, pieces_home,"
                " captures, captured, turns) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                [(game_id, p["seat"], p["name"], p["user_id"], int(p["is_bot"]), p["color"], int(p["won"]),
                  p["pieces_home"], p["captures"], p["captured"], p["turns"]) for p in rec["players"]])
            self._conn.commit()
            return game_id

    # ------------------------------------------------------------- consultas
    def _need_user(self, username) -> dict:
        user = self.get_user(username)
        if user is None:
            raise NotFoundError(f"No existe el usuario '{username}'")
        return user

    @staticmethod
    def _rate(wins, games):
        return round(wins / games, 4) if games else 0.0

    def ranking(self, limit: int = 10) -> list:
        """Jugadores con más victorias (desempata por tasa de victorias y luego por menos partidas)."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT u.username AS username, COUNT(*) AS games, SUM(gp.won) AS wins,"
                " SUM(gp.captures) AS captures"
                " FROM game_players gp JOIN users u ON u.id = gp.user_id"
                " GROUP BY u.id"
                " ORDER BY wins DESC, (1.0 * SUM(gp.won) / COUNT(*)) DESC, games ASC, u.username COLLATE NOCASE"
                " LIMIT ?", (int(limit),)).fetchall()
        return [{"rank": i + 1, "username": r["username"], "games": r["games"], "wins": r["wins"],
                 "win_rate": self._rate(r["wins"], r["games"]), "captures": r["captures"]}
                for i, r in enumerate(rows)]

    def user_stats(self, username) -> dict:
        user = self._need_user(username)
        with self._lock:
            total = self._conn.execute(
                "SELECT COUNT(*) AS games, COALESCE(SUM(won),0) AS wins, COALESCE(SUM(captures),0) AS captures,"
                " COALESCE(SUM(captured),0) AS captured, COALESCE(SUM(pieces_home),0) AS pieces_home,"
                " COALESCE(SUM(turns),0) AS turns FROM game_players WHERE user_id = ?", (user["id"],)).fetchone()
            by_color = self._conn.execute(
                "SELECT color, COUNT(*) AS games, SUM(won) AS wins FROM game_players WHERE user_id = ?"
                " GROUP BY color ORDER BY games DESC, color", (user["id"],)).fetchall()
            by_size = self._conn.execute(
                "SELECT g.num_players AS n, COUNT(*) AS games, SUM(gp.won) AS wins FROM game_players gp"
                " JOIN games g ON g.id = gp.game_id WHERE gp.user_id = ? GROUP BY g.num_players ORDER BY n",
                (user["id"],)).fetchall()
            results = [bool(r["won"]) for r in self._conn.execute(
                "SELECT won FROM game_players WHERE user_id = ? ORDER BY game_id DESC", (user["id"],))]
        games, wins = total["games"], total["wins"]
        current, best = stats.streaks(results)
        return {
            "username": user["username"], "member_since": user["created_at"],
            "games": games, "wins": wins, "losses": games - wins, "win_rate": self._rate(wins, games),
            "captures": total["captures"], "captured": total["captured"],
            "avg_pieces_home": round(total["pieces_home"] / games, 2) if games else 0.0,
            "avg_turns": round(total["turns"] / games, 1) if games else 0.0,
            "favorite_color": by_color[0]["color"] if by_color else None,
            "by_color": [{"color": r["color"], "games": r["games"], "wins": r["wins"]} for r in by_color],
            "by_players": [{"players": r["n"], "games": r["games"], "wins": r["wins"]} for r in by_size],
            "current_streak": current, "best_streak": best,
        }

    def history(self, username, limit: int = 10) -> list:
        """Últimas partidas del usuario, de la más reciente a la más antigua."""
        user = self._need_user(username)
        with self._lock:
            rows = self._conn.execute(
                "SELECT g.id AS game_id, g.finished_at, g.duration_s, g.num_players, g.winner_name,"
                " gp.color, gp.won, gp.pieces_home, gp.captures, gp.captured, gp.turns"
                " FROM game_players gp JOIN games g ON g.id = gp.game_id WHERE gp.user_id = ?"
                " ORDER BY g.id DESC LIMIT ?", (user["id"], int(limit))).fetchall()
        return [{**dict(r), "won": bool(r["won"]), "duration_s": round(r["duration_s"], 1)} for r in rows]

    def ratings(self) -> dict:
        """Calificación de cada usuario (por id), recalculada con todo el historial."""
        ratings: dict = {}
        with self._lock:
            rows = self._conn.execute(
                "SELECT game_id, user_id, won FROM game_players ORDER BY game_id, seat").fetchall()
        game, participants, winner = None, [], -1
        def flush():
            if participants and winner >= 0:
                stats.elo_update(ratings, participants, winner)
        for r in rows:
            if r["game_id"] != game:
                flush()
                game, participants, winner = r["game_id"], [], -1
            participants.append(r["user_id"])
            if r["won"]:
                winner = len(participants) - 1
        flush()
        return ratings

    def win_probability(self, username, opponents=None, players=None) -> dict:
        """Probabilidad de que `username` gane.

        `opponents`: nombres de los rivales (usuarios registrados usan su calificación; los demás, la
        calificación media). Si no se dan, se supone una mesa de `players` jugadores (4 por defecto)
        con rivales promedio.
        """
        user = self._need_user(username)
        ratings = self.ratings()
        mine = ratings.get(user["id"], stats.DEFAULT_RATING)
        with self._lock:
            rows = self._conn.execute(
                "SELECT gp.won AS won, g.num_players AS n FROM game_players gp JOIN games g ON g.id = gp.game_id"
                " WHERE gp.user_id = ?", (user["id"],)).fetchall()
        games, wins = len(rows), sum(r["won"] for r in rows)
        baseline = sum(1 / r["n"] for r in rows) / games if games else None

        rivals = []
        if opponents:
            for name in opponents:
                other = self.get_user(name)
                rivals.append({"username": other["username"] if other else str(name),
                               "registered": bool(other),
                               "rating": round(ratings.get(other["id"], stats.DEFAULT_RATING), 1) if other
                               else stats.DEFAULT_RATING})
            table = len(rivals) + 1
        else:
            table = int(players) if players else 4
            rivals = [{"username": None, "registered": False, "rating": stats.DEFAULT_RATING}
                      for _ in range(table - 1)]
        if not 2 <= table <= 4:
            raise DatabaseError("Una mesa tiene de 2 a 4 jugadores")
        low, high = stats.wilson_interval(wins, games)
        base = baseline if baseline is not None else 1 / table
        return {
            "username": user["username"], "games": games, "wins": wins,
            "win_rate": self._rate(wins, games), "ci95": [round(low, 4), round(high, 4)],
            "baseline": round(base, 4),
            "smoothed_rate": round(stats.smoothed_rate(wins, games, base), 4),
            "rating": round(mine, 1), "players": table, "opponents": rivals,
            "probability": round(stats.table_probability(mine, [r["rating"] for r in rivals]), 4),
            "equal_odds": round(1 / table, 4),
        }
