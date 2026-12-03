"""Convierte los eventos de una partida en un registro para la base de datos."""
import time
from datetime import datetime, timezone


class GameRecorder:
    def __init__(self, db):
        self.db = db
        self._g = None

    @property
    def active(self) -> bool:
        return self._g is not None

    def begin(self, game, user_ids: dict, bots: set, difficulty: str):
        players = {}
        for seat, name in enumerate(game.order):
            uid = user_ids.get(name)
            players[name] = {"seat": seat, "name": name, "user_id": uid,
                             "is_bot": uid is None and name in bots, "color": game.players[name].color,
                             "captures": 0, "captured": 0, "turns": 0}
        self._g = {"players": players, "t0": time.time(), "turns": 0, "difficulty": difficulty,
                   "started_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}

    def observe(self, game, events):
        """Procesa los eventos de una acción. Devuelve el id de la partida guardada si terminó."""
        for e in events:
            t = e["type"]
            if t == "game_started":
                continue                     
            if self._g is None:
                continue
            p = self._g["players"]
            if t == "turn" and e["player"] in p:
                p[e["player"]]["turns"] += 1
                self._g["turns"] += 1
            elif t == "capture":
                if e["by"] in p: p[e["by"]]["captures"] += 1
                if e["victim"] in p: p[e["victim"]]["captured"] += 1
            elif t == "win":
                return self._finish(game, e["player"])
        return None

    def _finish(self, game, winner):
        g, self._g = self._g, None
        goal = game.rules.goal_progress
        rows = []
        for name, info in g["players"].items():
            pl = game.players[name]
            rows.append({**info, "won": name == winner, "pieces_home": len(pl.at_goal(goal))})
        rec = {"started_at": g["started_at"],
               "finished_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
               "duration_s": time.time() - g["t0"], "turns": g["turns"], "bot_difficulty": g["difficulty"],
               "winner_name": winner, "winner_user_id": g["players"][winner]["user_id"], "players": rows}
        return self.db.record_game(rec)

    def abandon(self):
        self._g = None
