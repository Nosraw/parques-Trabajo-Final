import argparse
from dataclasses import replace

from parques_db import Database
from parques_engine import DEFAULT_RULES
from parques_net.server import ParquesServer

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="0.0.0.0")
    ap.add_argument("--port", type=int, default=5050)
    ap.add_argument("--bot-delay", type=float, default=1.15, help="segundos entre acciones de bots")
    ap.add_argument("--capture-bonus", type=int, default=DEFAULT_RULES.capture_bonus,
                    help="casillas de bono al capturar una ficha (0 = sin bono)")
    ap.add_argument("--no-barriers", action="store_true",
                    help="desactiva los bloqueos de 2 fichas en una casilla")
    ap.add_argument("--db", default="parques.db", help="archivo SQLite con usuarios y estadísticas")
    ap.add_argument("--no-db", action="store_true", help="sin cuentas ni estadísticas (solo invitados)")
    ap.add_argument("--allow-guests", action="store_true",
                    help="permite jugar sin iniciar sesión (por defecto hay que registrarse)")
    a = ap.parse_args()
    rules = replace(DEFAULT_RULES, capture_bonus=a.capture_bonus, barriers=not a.no_barriers)
    db = None if a.no_db else Database(a.db)
    require_login = db is not None and not a.allow_guests
    print(f"[servidor] bono de captura: {rules.capture_bonus} | bloqueos: {'sí' if rules.barriers else 'no'}"
          f" | base de datos: {a.db if db else 'desactivada'} | inicio de sesión obligatorio: {'sí' if require_login else 'no'}")
    try:
        ParquesServer(a.host, a.port, rules=rules, bot_delay=a.bot_delay, db=db, require_login=require_login).start()
    except KeyboardInterrupt:
        print("\n[servidor] detenido")
    finally:
        if db:
            db.close()
