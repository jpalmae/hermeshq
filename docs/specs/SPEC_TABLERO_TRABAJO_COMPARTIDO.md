# SPEC — Tablero de trabajo compartido (personas + agentes), v1

## Objetivo
Canales de trabajo donde personas y agentes crean tareas con hilo (pedido, avances, resultado). La plataforma asigna cada tarea a un agente miembro que esté libre, respeta dependencias entre tareas y muestra todo en la V2. Inspirado en la idea de "board" de coordinación de flotas de agentes (referencia: Vercel Board), construido nativo sobre la cola durable de HermesHQ.

## Decisiones tomadas
- Quién recibe trabajo: agentes de la instancia. Los Desktop enrolados quedan para una v2.
- Alcance v1: canales, hilos, asignación y cierre, dependencias. Quedan para v2: seguimientos agendados por el agente, despertar agentes por eventos, datos estructurados con esquema, hilo espejo en Teams/Slack.
- Interfaz: solo V2.
- Validación: batería en VM limpia antes de producción.

## Decisión de arquitectura
`tasks.agent_id` es NOT NULL y existe el índice único `uq_tasks_one_running_per_agent`: una tarea de tablero no puede ser una fila de `tasks` sin agente. Ese índice hoy es por `(agent_id, execution_lane)` con `status = 'running'`: una ejecución en curso por agente y clase.

- Una tarea de tablero es una entidad propia (`board_tasks`).
- Al asignarla, el **asignador** crea una `tasks` normal para el agente elegido, con `metadata.board_task_id`. Esa tarea corre por la cola durable sin cambios: lease, heartbeats, recuperación (#307), carriles y admisión.
- `_claim_next_task` (el despachador) no se modifica. El riesgo queda acotado al asignador y al reflejo de estado.
- Por qué asigna la plataforma y no "toma" el agente: un agente de la instancia solo corre cuando se le despacha una tarea; no hay proceso vivo que pida trabajo. El modelo pull llega con los Desktop en v2.
- Las ejecuciones de tablero entran como clase `SEGUNDO_PLANO`: ceden ante el chat y respetan `CONCURRENCY_BACKGROUND_MAX`. Se identifica por `metadata.board_task_id` en `task_lanes.py`, sin marcar `background_job` (para no activar la continuación automática del chat).
- Los carriles por clase vienen activados por defecto (`TASK_PARALLEL_LANES=true`): un chat del mismo agente corre junto a su ejecución de tablero. El tablero sigue con una ejecución a la vez por agente, porque todas comparten clase.

## Modelo de datos (migración `f2b3c4d5e6f7`, después de `e1a2b3c4d5f8`)
```
board_channels:        id, slug (UNIQUE), name, description, created_by_user_id, timestamps
board_channel_agents:  channel_id FK, agent_id FK            (PK compuesta)
board_channel_users:   channel_id FK, user_id FK             (PK compuesta)
board_tasks:           id, channel_id FK, number (secuencial por canal), title, body,
                       status, priority (menor = antes), labels (JSON),
                       created_by_user_id, created_by_agent_id,
                       assigned_agent_id, attempt_count, last_execution_task_id,
                       result, blocked_reason, queued_at, last_activity_at, completed_at, timestamps
board_task_deps:       task_id FK, depends_on_task_id FK     (PK compuesta, task_id <> depends_on_task_id)
board_posts:           id, board_task_id FK, author_type ('user'|'agent'|'system'),
                       author_user_id, author_agent_id, kind ('report'|'update'|'result'|'system'),
                       body, created_at
```
- `status` de `board_tasks`: `ready | assigned | in_progress | blocked | done | failed | cancelled` (CHECK).
- Índices: `board_tasks (channel_id, status, priority, queued_at)`, `board_posts (board_task_id, created_at)`.
- Invariante: una tarea de tablero tiene a lo sumo una ejecución viva (`last_execution_task_id` con estado `assigned` o `in_progress`).
- La primera entrada del hilo es un post `report` con el `body` (el pedido).

## Estados
```
ready ──asignador──▶ assigned ──la ejecución arranca──▶ in_progress ──completa──▶ done
  ▲                      │                                 │────bloquea (agente)──▶ blocked ──desbloqueo──▶ ready
  │                      │                                 └────falla y quedan intentos──▶ ready
  └──────────────────────┴──cancela (con ejecución viva: se cancela la ejecución)──▶ cancelled
                                                           └────falla sin intentos──▶ failed ──requeue (admin/creador)──▶ ready
```
- Una tarea se puede asignar solo si está `ready` y todas sus dependencias están `done`.
- Si una dependencia termina `failed` o `cancelled`, la dependiente pasa a `blocked` con un post de sistema que lo explica.
- Se rechazan dependencias circulares al crearlas.

## Asignador (`services/board_assigner.py`, bucle cada `BOARD_ASSIGN_INTERVAL_SECONDS`, arranca con el supervisor)
1. Selecciona tareas `ready` con dependencias satisfechas, `FOR UPDATE SKIP LOCKED`, por `priority`, `queued_at`.
2. Candidatos: agentes del canal con `status = running` y no archivados. Se excluye a los que ya tienen una ejecución de tablero viva (una a la vez por agente). Entre los restantes, el que menos tareas pendientes tenga. Si no hay candidato, la tarea espera al siguiente tick.
3. Crea la `tasks` para el candidato (mismo camino que la delegación: `source_agent_id`, `board_column`, `submit_task`) y actualiza la tarea de tablero a `assigned` con `assigned_agent_id` y `last_execution_task_id`. Post de sistema "asignada a X".
4. Tope por tick: `BOARD_MAX_ASSIGNMENTS_PER_TICK`.

## Prompt de ejecución
Título, cuerpo, dependencias (título y resultado de cada una), hilo previo (posts) y la instrucción de usar `hq_board_publicar` para avances, `hq_board_entregar` para el resultado y `hq_board_bloquear` si no puede continuar.

## Reflejo del estado (`task_board.sync_board_with_runtime`)
Ya se llama en todos los puntos donde cambia el estado de una `tasks`. Si `metadata.board_task_id` está presente:
- `running` → `in_progress`.
- `completed` → post `result` con la respuesta de la tarea (solo si el agente no llamó a `hq_board_entregar`), `done`, `result`.
- `failed` → `attempt_count + 1`; si es menor que `BOARD_MAX_ATTEMPTS` vuelve a `ready` con un post de sistema con el error; si no, `failed`.
- `cancelled` → `cancelled`.
- Idempotente: si la tarea de tablero ya está en estado terminal no hace nada (evita duplicar el resultado tras una recuperación).
- Al arrancar el backend se reconcilian las `assigned` / `in_progress` cuya ejecución ya no existe o terminó.

## Herramientas del agente (plugin `hermeshq_board`, registrado en `managed_capabilities`)
- `hq_board_listar(canal?, estado?, limite?)`: tareas de los canales del agente.
- `hq_board_crear_tarea(canal, titulo, descripcion, prioridad?, depende_de?)`.
- `hq_board_publicar(tarea, mensaje)`: avances en el hilo.
- `hq_board_bloquear(tarea, motivo)`.
- `hq_board_entregar(tarea, resultado)`.

Servidor: `/api/internal/control/board/*`.
- Listar y crear exigen membresía del canal.
- Publicar, bloquear y entregar exigen además `require_live_attempt`: solo el agente asignado, desde el intento vivo de esa ejecución.
- El toolset se habilita en el agente al añadirlo a un canal. Un agente sin canales no lo tiene activo.

## API REST (`/api/board`, OpenAPI + regenerar `openapi.d.ts`)
- Canales: `GET/POST /channels`, `GET/PATCH/DELETE /channels/{id}`.
- Miembros: `GET/PUT /channels/{id}/agents`, `GET/PUT /channels/{id}/users`.
- Tareas: `GET /channels/{id}/tasks?estado=`, `POST /channels/{id}/tasks`, `GET /tasks/{id}` (con hilo), `PATCH /tasks/{id}` (solo `ready`).
- Acciones: `POST /tasks/{id}/posts`, `POST /tasks/{id}/dependencies`, `DELETE /tasks/{id}/dependencies/{dep}`, `POST /tasks/{id}/unblock`, `POST /tasks/{id}/cancel`, `POST /tasks/{id}/requeue`.

Permisos:
- Admin: todo.
- Usuario miembro: leer el canal, crear tareas, comentar, desbloquear.
- Solo admin o el creador: editar, cancelar, volver a listo, gestionar miembros.

## hq-operator
`hq_control_board_list_channels`, `hq_control_board_create_channel`, `hq_control_board_set_agents`, `hq_control_board_list_tasks`, `hq_control_board_cancel_task`, `hq_control_board_requeue_task`.

## Eventos y auditoría
- `board.updated {channel_id, task_id}` por el `EventBroker` en cada cambio. Audiencia: miembros del canal (agentes y usuarios) y admins. La V2 reconsulta al recibirlo.
- Auditoría de cada acción: `board.channel.*`, `board.task.{create,assign,complete,fail,block,unblock,cancel,requeue}`, `board.post.create`.

## UI V2 (`V2BoardPage`, entrada "Tablero")
- Lista de canales. Formulario de canal: nombre, descripción, agentes, usuarios.
- Tablero por canal con columnas: Listo, Asignada, En curso, Bloqueada, Hecha, Fallida.
- Detalle de tarea: hilo, dependencias, agente asignado, intentos. Acciones: comentar, crear tarea, desbloquear, cancelar, volver a listo.
- Aviso cuando algún agente del canal está detenido (no recibirá trabajo).

## Policies e instalación base
- Las tools `hq_board_*` quedan sujetas a `tool_rules` como cualquier otra. En policies con allowlist estricto quedan denegadas salvo que se incluyan.
- Sin canales no hay tablero ni tools activas: una instalación base no cambia.

## Configuración
`BOARD_MAX_ATTEMPTS` (3), `BOARD_ASSIGN_INTERVAL_SECONDS` (2), `BOARD_MAX_ASSIGNMENTS_PER_TICK` (4).

En una instalación Docker el backend solo recibe lo que `docker-compose.yml` reenvía. Estas tres variables y las de cola y admisión (`TASK_PARALLEL_LANES`, `CONCURRENCY_SEMAPHORE`, `CONCURRENCY_INTERACTIVE_RESERVE`, `CONCURRENCY_BACKGROUND_MAX`, `CONCURRENCY_AGING_SECONDS`) están reenviadas con el mismo valor por defecto que el código; `tests/test_compose_ajustes.py` lo garantiza.

## Riesgos
1. Saturar agentes con trabajo de tablero → clase `SEGUNDO_PLANO` y una ejecución de tablero a la vez por agente.
2. Tareas que siempre fallan y se reintentan sin fin → tope de intentos y paso a `failed`.
3. Resultado duplicado tras una recuperación → idempotencia en el reflejo y reconciliación al arrancar.
4. Agentes detenidos nunca reciben trabajo → el asignador solo elige `running`; la V2 lo avisa.
5. Fugas entre canales → membresión verificada en cada endpoint y tool.

## Criterios de aceptación (batería en VM limpia)
1. Canal con dos agentes y tres tareas: se reparten (ningún agente con dos ejecuciones de tablero a la vez) y las tres quedan `done` con post `result`.
2. B depende de A: B no se asigna hasta que A está `done`.
3. Si A falla, B pasa a `blocked` con post de sistema.
4. El agente bloquea con motivo; al desbloquear vuelve a `ready` y se reasigna.
5. Un agente no miembro no puede listar, crear ni publicar en el canal.
6. Un agente no puede publicar ni cerrar una tarea asignada a otro.
7. Reinicio del backend con una tarea de tablero en curso: se recupera o se reasigna, sin duplicar el resultado.
8. Con trabajo de tablero saturando, un chat del mismo agente entra sin esperar: los carriles por clase vienen activados por defecto y la clase `SEGUNDO_PLANO` nunca ocupa el último cupo (con `CONCURRENCY_SEMAPHORE` ≥ 2; la reserva interactiva es opcional).
9. Cada acción queda en auditoría.
10. V2: canal, columnas, hilo y actualización en tiempo real.
11. Instalación sin canales: sin cambios respecto a hoy.
12. Suite completa, ruff, OpenAPI regenerado y CI en verde.
13. Un agente delega con `depende_de` indicado por número y la tarea delegada se completa.
14. El toolset del tablero está en la API y activado en `config.yaml` solo en los miembros de un canal.
15. El log del backend termina sin trazas, excepciones no manejadas ni 500.

## Plan
1. Modelo, migración y servicio (estados, dependencias) con tests unitarios.
2. Asignador, reflejo en `sync_board_with_runtime` y reconciliación, con tests (incluido reinicio del backend).
3. API REST, endpoints internos, plugin, auditoría, eventos y OpenAPI.
4. V2.
5. Tools de hq-operator.
6. Batería en VM limpia.

Estimación: 3 a 4 semanas.
