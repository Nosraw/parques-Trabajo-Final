"""Cliente de consola para probar el servidor ."""
import getpass
import os
import socket
import threading

from parques_engine import COLORS

from .protocol import encode, read_messages


def fmt_piece(p):
    z = p["zone"]
    if z == "jail":    return "C"
    if z == "goal":    return "M"
    if z == "lane":    return f"P{p['index']}"
    return f"#{p['square']}"


def fmt_event(e):
    t = e["type"]
    if t == "player_joined":        return f"{e['player']} entró con {e['color']}"
    if t == "player_left":          return f"{e['player']} salió"
    if t == "player_disconnected":  return f"{e['player']} se desconectó (juega el servidor)"
    if t == "player_reconnected":   return f"{e['player']} volvió a la partida"
    if t == "game_recorded":        return f"Partida guardada en la base de datos (n.º {e['game_id']})"
    if t == "game_started":         return f"Partida iniciada. Orden: {', '.join(e['order'])}"
    if t == "first_roll":           return f"{e['player']} lanzó {e['dice']} = {e['total']}"
    if t == "first_roll_tie":       return f"Empate entre {', '.join(e['players'])}: repiten"
    if t == "turn":                 return f"--- Turno de {e['player']} ---"
    if t == "dice":                 return f"{e['player']} sacó {e['dice']}" + ("  ¡PAR!" if e["pair"] else "")
    if t == "move":
        uso = f"bono {e['steps']}" if e.get("bonus") else f"dado {e['die']}"
        return f"{e['player']} mueve ficha {e['piece_id']} ({e['kind']}, {uso}): {e['from_progress']} -> {e['to_progress']}"
    if t == "capture_bonus":        return f"{e['player']} gana {e['amount']} casillas de bono (le quedan {e['bonus_total']})"
    if t == "capture":              return f"¡{e['by']} captura una ficha de {e['victim']} en la casilla {e['square']}!"
    if t == "jail_retry":           return f"Sin par. Intentos restantes: {e['attempts_left']}"
    if t == "no_moves":             return "Sin jugadas posibles"
    if t == "extra_roll":           return f"{e['player']} lanza otra vez (par)"
    if t == "triple_pair_penalty":
        if e.get("piece_id") is None:
            return f"{e['player']} sacó 3 pares, pero no tiene fichas vulnerables para enviar a la cárcel."
        return f"{e['player']} sacó 3 pares: la ficha {e['piece_id']} (la más adelantada vulnerable) vuelve a la cárcel."
    if t == "win":                  return f"*** ¡{e['player']} GANÓ LA PARTIDA! ***"
    return str(e)


def show_update(msg, me):
    for e in msg["events"]:
        print(" *", fmt_event(e))
    s = msg["state"]
    print(f"[{s['phase']}]")
    for p in s["players"]:
        mark = "<-" if p["name"] == s["current"] else "  "
        print(f"  {mark} {p['color']:9} {p['name']:12}", " ".join(fmt_piece(x) for x in p["pieces"]))
    if s["phase"] == "first_roll" and me in s["first_roll"]["pending"]:
        print("  >> Escribe: roll")
    elif s["phase"] == "playing" and s["current"] == me:
        if s["step"] == "roll":
            print("  >> Tu turno. Escribe: roll")
        elif s["step"] == "move":
            print(f"  >> Dados disponibles: {s['remaining']}. Bono: {s.get('bonus', 0)}. Jugadas:")
            for m in msg["legal_moves"]:
                if m.get("bonus"):
                    if m["steps"] in (1, s["bonus"]):          # el bono admite cualquier cantidad de 1 a N
                        print(f"       bonus {m['piece_id']} <1..{s['bonus']}>   (ficha {m['piece_id']}, ej. con {m['steps']}: {m['from_progress']} -> {m['to_progress']})")
                else:
                    print(f"       move {m['piece_id']} {m['die']}   ({m['kind']}: {m['from_progress']} -> {m['to_progress']})")
    elif s["phase"] == "waiting":
        print("  >> Comandos: start | bot")
    elif s["phase"] == "finished":
        print("  >> Escribe: new  (para otra partida) o quit")


def pct(x):
    return f"{x * 100:.1f}%"


def show_ranking(m):
    if not m["rows"]:
        print("  Aún no hay partidas registradas.")
        return
    print("  Pos  Jugador         Partidas  Victorias  Tasa")
    for r in m["rows"]:
        print(f"  {r['rank']:>3}  {r['username']:<15}{r['games']:>8}{r['wins']:>11}  {pct(r['win_rate'])}")


def show_stats(m):
    print(f"  Estadísticas de {m['username']} (miembro desde {m['member_since'][:10]})")
    print(f"    Partidas: {m['games']}  Victorias: {m['wins']}  Derrotas: {m['losses']}  Tasa: {pct(m['win_rate'])}")
    print(f"    Capturas: {m['captures']}  Fichas perdidas: {m['captured']}  Fichas en meta (prom.): {m['avg_pieces_home']}")
    print(f"    Racha actual: {m['current_streak']}  Mejor racha: {m['best_streak']}  Color favorito: {m['favorite_color'] or '-'}")
    for r in m["by_players"]:
        print(f"    Mesas de {r['players']}: {r['wins']} de {r['games']}")


def show_history(m):
    print(f"  Últimas partidas de {m['username']}")
    if not m["games"]:
        print("    (sin partidas)")
    for g in m["games"]:
        res = "GANÓ " if g["won"] else "perdió"
        print(f"    #{g['game_id']:<4} {g['finished_at'][:16]}  {res}  {g['color']:<9} {g['num_players']} jug.  "
              f"capturas {g['captures']}  meta {g['pieces_home']}/4  ganador: {g['winner_name']}")


def show_prob(m):
    lo, hi = m["ci95"]
    print(f"  Probabilidad de que {m['username']} gane una mesa de {m['players']}: {pct(m['probability'])}"
          f"  (al azar sería {pct(m['equal_odds'])})")
    print(f"    Tasa observada: {pct(m['win_rate'])} en {m['games']} partidas (intervalo 95%: {pct(lo)} a {pct(hi)})")
    print(f"    Tasa suavizada: {pct(m['smoothed_rate'])}  Calificación: {m['rating']}")
    rivales = ", ".join(f"{r['username'] or 'promedio'} ({r['rating']})" for r in m["opponents"])
    print(f"    Rivales: {rivales}")


HELP = "Comandos: start, bot, roll, move <ficha> <dado>, bonus <ficha> <casillas>, new, state, ranking [n], stats [usuario], history [usuario], prob [usuario] [rivales...], quit"


def main(host="localhost", port=5050):
    sock = socket.create_connection((host, port))
    me = {"name": None}
    info, estado = {}, {"user": None}
    hello_evt, auth_evt = threading.Event(), threading.Event()

    def reader():
        try:
            for msg in read_messages(sock):
                t = msg["type"]
                if t == "update":      show_update(msg, me["name"])
                elif t == "joined":    me["name"] = msg["you"]; print(f"Unido como {msg['you']} ({msg['color']})")
                elif t == "hello":     info.update(msg); hello_evt.set()
                elif t == "auth_ok":   estado["user"] = msg["username"]; print(f"Sesión iniciada como {msg['username']}" + (" (cuenta creada)" if msg.get("created") else "")); auth_evt.set()
                elif t == "ranking":   show_ranking(msg)
                elif t == "stats":     show_stats(msg)
                elif t == "history":   show_history(msg)
                elif t == "win_probability": show_prob(msg)
                elif t == "reset":     me["name"] = None; print("Partida reiniciada. Vuelve a unirte (reinicia el cliente).")
                elif t == "error":     print("ERROR:", msg["message"]); auth_evt.set()
        except Exception as e:
            print("Error de lectura:", e)
        print("Conexión cerrada")
        os._exit(0)

    threading.Thread(target=reader, daemon=True).start()

    hello_evt.wait(3)
    name = ""
    if info.get("accounts"):
        while True:
            opciones = "l = iniciar sesión, r = registrarme" + ("" if info.get("require_login") else ", g = invitado")
            op = input(f"[{opciones}] ").strip().lower()
            if op == "g" and not info.get("require_login"):
                break
            if op not in ("l", "r"):
                continue
            usuario = input("Usuario: ").strip()
            clave = getpass.getpass("Contraseña: ")
            auth_evt.clear()
            sock.sendall(encode({"type": "register" if op == "r" else "login", "username": usuario, "password": clave}))
            auth_evt.wait(8)
            if estado["user"]:
                name = estado["user"]
                break
    if not estado["user"]:
        name = input("Nombre de invitado: ").strip()
    color = ""
    while color not in COLORS:
        color = input(f"Color {COLORS}: ").strip().lower()
    sock.sendall(encode({"type": "join", "name": name, "color": color}))
    print(HELP)

    while True:
        try:
            parts = input().split()
        except EOFError:
            break
        if not parts:
            continue
        cmd, args = parts[0], parts[1:]
        try:
            if cmd == "quit":            break
            elif cmd == "help":          print(HELP)
            elif cmd in ("start", "roll", "state", "new"):
                sock.sendall(encode({"type": {"new": "new_game"}.get(cmd, cmd)}))
            elif cmd == "bot":           sock.sendall(encode({"type": "add_bot"}))
            elif cmd == "move":          sock.sendall(encode({"type": "move", "piece": int(args[0]), "die": int(args[1])}))
            elif cmd == "bonus":         sock.sendall(encode({"type": "bonus", "piece": int(args[0]), "steps": int(args[1])}))
            elif cmd == "ranking":       sock.sendall(encode({"type": "ranking", "limit": int(args[0]) if args else 10}))
            elif cmd == "stats":         sock.sendall(encode({"type": "stats", **({"username": args[0]} if args else {})}))
            elif cmd == "history":       sock.sendall(encode({"type": "history", **({"username": args[0]} if args else {})}))
            elif cmd == "prob":
                m = {"type": "win_probability", "username": args[0] if args else estado["user"] or name}
                if len(args) > 1: m["opponents"] = args[1:]
                sock.sendall(encode(m))
            else:                        print("Comando desconocido. " + HELP)
        except (IndexError, ValueError):
            print("Argumentos inválidos. " + HELP)
    sock.close()
