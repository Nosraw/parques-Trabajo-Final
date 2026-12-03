# Protocolo cliente-servidor del Parqués

**Transporte:** el servidor escucha en un solo puerto (por defecto 5050) y acepta dos tipos de cliente:
- **TCP crudo:** un objeto JSON por línea (UTF-8, terminado en `\n`). Lo usa el cliente de consola.
- **WebSocket** en la ruta `/ws`: un objeto JSON por mensaje de texto. Lo usa el cliente web.

Los mensajes son idénticos en ambos casos, y los dos tipos de cliente pueden jugar en la misma partida.
Además, el mismo puerto sirve por HTTP la carpeta `web/` (`GET /` devuelve `index.html`).
Todo mensaje tiene un campo `type`. El servidor es autoritativo: el cliente solo
envía *intenciones* y pinta lo que el servidor le dice.

## Cliente → servidor

| `type`       | Campos               | Cuándo / efecto |
|--------------|----------------------|-----------------|
| `join`       | `name`, `color`      | Entrar al lobby. Colores: `amarillo`, `azul`, `rojo`, `verde`. Nombre y color únicos. |
| `add_bot`    | —                    | Solo en lobby. El servidor añade un bot con el primer color libre. |
| `start`      | —                    | Inicia con 2 a 4 jugadores (se inicia solo al llegar a 4). |
| `roll`       | —                    | Lanza dados: en la fase `first_roll` decide el primer turno; en `playing` es el lanzamiento normal. |
| `move`       | `piece`, `die`       | Mueve la ficha `piece` (0 a 3) usando el dado `die` (valor de uno de los dados disponibles). |
| `bonus`      | `piece`, `steps`     | Gasta un bono disponible: el de captura (`capture_bonus`, 10 por defecto) o el de llegada a meta (7 pasos). |
| `new_game`   | —                    | Solo con la partida terminada: reinicia (todos deben volver a hacer `join`). |
| `state`      | —                    | Pide el estado actual (resincronización). |
| `ping`       | —                    | El servidor responde `pong`. |

## Servidor → cliente

| `type`    | Campos | Significado |
|-----------|--------|-------------|
| `joined`  | `you`, `color`, `config` | Confirmación de `join` (solo a quien se unió). `config` trae las constantes del tablero: `circuit_len` (96), `quadrant_len` (24), `lane_start` (93), `lane_len` (8), `goal_progress` (101), `safe_offsets`, `capture_bonus`, `barriers` y `colors`. |
| `update`  | `events`, `state`, `legal_moves` | Se envía a **todos** tras cada acción. `legal_moves` solo viene lleno para quien tiene el turno en la fase `move`. |
| `error`   | `message` | La acción fue rechazada (turno equivocado, jugada ilegal, partida en curso...). Solo a quien la envió. |
| `reset`   | — | La partida se reinició; hay que volver a unirse. |
| `pong`    | — | Respuesta a `ping`. |

### `state` (dentro de `update`)

```json
{
  "phase": "waiting | first_roll | playing | finished",
  "current": "ana",
  "step": "roll | move | null",
  "dice": [4, 4],
  "remaining": [4, 4],
  "bonus": 0,
  "pair_streak": 1,
  "jail_attempts_left": 0,
  "winner": null,
  "order": ["ana", "beto"],
  "first_roll": {"pending": ["beto"], "rolled": {"ana": 9}},
  "players": [
    {"name": "ana", "color": "amarillo", "quadrant": 0,
     "pieces": [
       {"id": 0, "progress": -1, "zone": "jail"},
       {"id": 1, "progress": 10, "zone": "circuit", "square": 10},
       {"id": 2, "progress": 95, "zone": "lane", "index": 2},
       {"id": 3, "progress": 101, "zone": "goal"}
     ]}
  ]
}
```

`zone` le dice al cliente dónde pintar la ficha: `jail` (cárcel de su color),
`circuit` (casilla absoluta `square`, 0 a 95), `lane` (pasillo final, casilla `index`)
o `goal` (meta).

### `legal_moves`

```json
[{"piece_id": 1, "die": 4, "kind": "move", "from_progress": 10, "to_progress": 14, "bonus": false, "steps": 4},
 {"piece_id": 1, "die": null, "kind": "move", "from_progress": 10, "to_progress": 20, "bonus": true, "steps": 10}]
```
`kind`: `exit` (sale de la cárcel), `move` (avanza) o `goal` (llega a la meta).
Las jugadas con `"bonus": true` se envían con el mensaje `bonus` (no `move`). Pueden avanzar exactamente `capture_bonus` casillas por captura o 7 casillas por cada ficha que llegue a la meta. El bono de meta se puede usar con cualquiera de las otras fichas que sigan en juego. Solo aparecen jugadas legales: descartan los bloqueos propios y ajenos, y el servidor vuelve a validar el recorrido al recibir la acción.

### `events` (qué pasó; sirven para animaciones y el historial)

`player_joined`, `player_left`, `player_disconnected`, `player_reconnected`, `game_started`, `first_roll`,
`first_roll_tie`, `turn`, `dice`, `move`, `capture`, `jail_retry`, `no_moves`,
`extra_roll`, `triple_pair_penalty`, `capture_bonus`, `goal_bonus`, `win`.

## Cuentas, estadísticas y base de datos

El servidor guarda usuarios y partidas en SQLite (`parques.db`, opción `--db`). Con `--no-db` no hay cuentas ni
estadísticas. Por defecto **hay que iniciar sesión para jugar**; con `--allow-guests` también se puede jugar de invitado.

Al conectarse, el servidor envía `{"type":"hello","accounts":true,"require_login":true}`. Un cliente TCP debe
esperar ese mensaje antes de empezar a escribir.

### Cliente → servidor

| `type`            | Campos                                   | Efecto |
|-------------------|------------------------------------------|--------|
| `register`        | `username`, `password`                   | Crea la cuenta e inicia sesión. Usuario: 3 a 20 caracteres (letras, números, `.`, `-`, `_`), sin distinguir mayúsculas. Contraseña: 6 a 128. |
| `login`           | `username`, `password`                   | Inicia sesión. Tras 5 intentos fallidos el servidor cierra la conexión. |
| `logout`          | —                                        | Cierra la sesión (no se puede durante una partida). |
| `ranking`         | `limit` (opcional, 1 a 50, por defecto 10) | Jugadores con más victorias. Es público. |
| `stats`           | `username` (opcional: por defecto el de la sesión) | Estadísticas de un jugador. |
| `history`         | `username` (opcional), `limit`           | Últimas partidas del jugador. |
| `win_probability` | `username` (opcional), `opponents` (lista de hasta 3 nombres), `players` (2 a 4) | Probabilidad de que el jugador gane una mesa. |

Con sesión iniciada, `join` usa el nombre de usuario (el campo `name` se ignora). Un invitado no puede usar el nombre
de un usuario registrado.

### Servidor → cliente

| `type`            | Campos principales |
|-------------------|--------------------|
| `hello`           | `accounts`, `require_login` |
| `auth_ok`         | `username`, `created` (true si fue un registro) |
| `logged_out`      | — |
| `ranking`         | `rows`: lista de `{rank, username, games, wins, win_rate, captures}` |
| `stats`           | `username`, `member_since`, `games`, `wins`, `losses`, `win_rate`, `captures`, `captured`, `avg_pieces_home`, `avg_turns`, `favorite_color`, `by_color`, `by_players`, `current_streak`, `best_streak` |
| `history`         | `username`, `games`: lista de `{game_id, finished_at, duration_s, num_players, winner_name, color, won, pieces_home, captures, captured, turns}` |
| `win_probability` | `username`, `games`, `wins`, `win_rate`, `ci95`, `baseline`, `smoothed_rate`, `rating`, `players`, `opponents`, `probability`, `equal_odds` |

Los errores (contraseña incorrecta, usuario inexistente, parámetros inválidos) llegan como `error`. Al terminar una
partida con un ganador, el servidor la guarda y emite el evento `game_recorded` con su `game_id`. Las partidas
abandonadas (sin ganador) no se registran.

### Cómo se calcula la probabilidad de ganar

1. **Tasa observada:** victorias entre partidas, con intervalo de Wilson al 95 %.
2. **Tasa suavizada:** mezcla la tasa observada con la de un jugador promedio (1/n en una mesa de n) con un peso de 5
   partidas. Con pocas partidas se acerca al azar.
3. **Calificación tipo Elo para varias personas:** cada jugador parte de 1000. La probabilidad de que `i` gane una mesa es
   `s_i / suma(s_j)` con `s = 10^(calificación/400)`. Tras cada partida el ganador sube y los demás bajan (suma cero, K = 32).
   Los bots e invitados cuentan con 1000 y no se actualizan.
   El campo `probability` usa este modelo con los rivales indicados (o rivales promedio).

### Tablas

`users(id, username, salt, pw_hash, iterations, created_at)`,
`games(id, started_at, finished_at, duration_s, num_players, turns, bot_difficulty, winner_name, winner_user_id)` y
`game_players(game_id, seat, name, user_id, is_bot, color, won, pieces_home, captures, captured, turns)`.
Las contraseñas se guardan con PBKDF2-HMAC-SHA256 (sal propia por usuario); nunca en claro.

> Aviso: sobre TCP o WebSocket sin cifrar la contraseña viaja en claro. Para una instalación real hay que poner el
> servidor detrás de TLS (`wss://`), por ejemplo con un proxy inverso.

## Reglas que afectan al protocolo

- **Tablero:** 96 casillas de circuito (24 por cuadrante). Orden de colores y de turnos, en sentido antihorario:
  `amarillo` (cuadrante 0), `verde` (1), `rojo` (2), `azul` (3). La casilla `square` de un evento es absoluta (0 a 95).
- **Tres pares consecutivos:** al obtener el tercer par seguido, el servidor envía automáticamente a la cárcel la ficha más adelantada que siga en el circuito común. Las fichas que ya entraron al pasillo de su color están protegidas. Si no hay fichas vulnerables, no se sacrifica ninguna.
- **Salida de cárcel:** al salir con pares, se capturan todas las fichas rivales que estén en la casilla de salida. Las fichas aliadas que compartan esa casilla permanecen allí.
- **Bloqueo:** dos fichas rivales en una misma casilla del circuito forman un bloqueo, aunque sean de colores distintos. Ninguna ficha ajena puede
  pasar por esa casilla ni caer en ella, y una casilla admite como máximo 2 fichas propias. Un bloqueo no se puede capturar.
- **Captura y bono:** al caer en una casilla con una ficha rival (que no sea seguro, salida ni bloqueo), la ficha
  rival vuelve a la cárcel y el jugador recibe `capture_bonus` casillas (10). Aparece el evento `capture_bonus` y
  `state.bonus` sube. Mientras `bonus > 0` y haya jugadas, el turno sigue en `step = move`. Capturar con el bono da más bono.
  Lo que no se pueda jugar se pierde al terminar el turno.
- Ambas opciones se desactivan al arrancar el servidor: `python run_server.py --capture-bonus 0 --no-barriers`.

## Flujo de una partida

1. Cada cliente conecta y envía `join`; recibe `joined` y luego `update`s del lobby.
2. Alguien envía `start` (o se llena con 4). Quien intente `join` después recibe `error` (bloqueo).
3. Fase `first_roll`: cada jugador en `state.first_roll.pending` envía `roll`. Si hay empate, repiten los empatados.
4. Fase `playing`, solo el jugador `current` puede actuar (los demás reciben `error: No es tu turno`):
   - `step = roll` → `roll`.
   - `step = move` → `move` con cada dado de `remaining` y/o `bonus` con las casillas del bono, escogiendo de `legal_moves`.
   - Con par se conserva el turno (`step` vuelve a `roll`).
5. Al ganar: `phase = finished`, `winner` con el nombre. Cualquiera puede enviar `new_game`.

## Desconexiones y bots

- Si alguien se desconecta en el lobby, se retira. En partida, **el servidor juega por él** (evento `player_disconnected`).
- Quien se cayó puede **volver con `join` usando el mismo nombre** (evento `player_reconnected`) y retoma sus fichas. Por eso refrescar el navegador no pierde el puesto.
- Si no queda ningún humano conectado, la partida se descarta y el servidor queda listo para una nueva.
- Los bots (`add_bot`) los juega el servidor. En el lobby se puede elegir dificultad compartida (`set_bot_difficulty`): `facil`, `medio` o `extremo`. Fácil usa una heurística sencilla con variación; Medio prioriza meta, capturas y seguridad; Extremo evalúa amenazas, bloqueos y oportunidades de captura con mayor peso.

## Cómo ejecutarlo

Desde la carpeta raíz (`pqs/`):

```bash
python run_server.py                        # crea parques.db la primera vez; exige iniciar sesión
python run_server.py --allow-guests         # también deja jugar de invitado
python run_server.py --no-db                # sin cuentas ni estadísticas (como antes)
python run_server.py --db otra.db --capture-bonus 0 --no-barriers
python run_client.py                        # cliente de consola (uno por jugador)
python run_client.py --host 192.168.1.20    # desde otra máquina de la red
```

Opciones del servidor: `--port`, `--bot-delay`, `--capture-bonus N`, `--no-barriers`, `--db archivo`, `--no-db`, `--allow-guests`.

**Cliente web:** con el servidor en marcha, abre `http://localhost:5050` en el navegador (o `http://IP-DEL-SERVIDOR:5050`
desde otro equipo de la red). No hay que instalar nada: SQLite viene con Python.

**Comandos de consola nuevos:** `ranking [n]`, `stats [usuario]`, `history [usuario]` y `prob [usuario] [rivales...]`.

Pruebas (desde la raíz):

```bash
python -m unittest tests.test_game tests.test_bots tests.test_db tests.test_server tests.test_web tests.test_accounts
```
