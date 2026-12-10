# SPEC — Red de los agentes: política abierta o cerrada, gestionada desde la interfaz

## Objetivo
Que la red de un agente la decida su política de permisos, de forma visible y editable en la
interfaz, y que un agente técnico sirva para tareas variadas (leer webs, instalar paquetes, llamar
APIs) sin que el administrador tenga que editar un `.env`.

## Problema
Hasta ahora ninguna política podía abrir más que la lista blanca de la instalación (los proveedores
de modelo y poco más). Una política con `deny_all: false` solo significaba "no recorto nada más", y
un agente técnico no podía leer una web. Además:

- `execute_code` no recibía las variables del proxy, así que los scripts no tenían red aunque el
  agente sí.
- La lista de la instalación solo se cambiaba en `RUNTIME_EGRESS_ALLOWLIST` (`.env`).
- "Probar permiso" respondía "permitido" aunque el agente no tuviera cargada esa herramienta.

## Modelo
Reglas de red de una política (`network_rules`):

| Modo | `deny_all` | Lista | Efecto |
|---|---|---|---|
| Cerrada | `true` | `allow_domains` | Solo esos dominios; se abre dominio a dominio |
| Abierta | `false` | `deny_domains` | Todo internet salvo esos dominios; se cierra dominio a dominio |

- En los dos modos quedan fuera las redes locales y los servicios internos de la plataforma, y el
  agente siempre llega a su propio proveedor de modelo.
- Con varias políticas encadenadas: manda cerrar; `allow_domains` se intersecta y `deny_domains` se
  une.
- Sin política asignada decide el perfil de ejecución: `technical` y `security` tienen red abierta;
  `standard` y `cloud-tenant` usan la lista de la instalación.

## Cómo se aplica
- Un único sitio decide la red de una ejecución: `services/egress_policy.py`
  (`politica_de_red`, `asegurar_hosts_del_modelo`). Lo usan el runtime de Hermes y el de Pi.
- Sin política de perfil abierto, la ejecución usa el proxy compartido con la lista de la
  instalación. Con política, cada ejecución arranca un proxy propio (`hq-egress-<id>`) con su
  lista; en modo abierto usa `squid-open.conf` (`deny_domains` más `allow all`).
- La configuración de Hermes lleva `terminal.env_passthrough` con `HTTP_PROXY`, `HTTPS_PROXY` y
  `NO_PROXY`, así que `execute_code` obedece la misma política que el resto del agente.

## Formato de los dominios
- `ejemplo.com`: solo ese host. `.ejemplo.com`: el dominio y sus subdominios.
- Un dominio con y sin punto a la vez impide que el proxy arranque; la API lo rechaza y el editor
  avisa.
- Las listas se normalizan (`*.Ejemplo.com.` → `.ejemplo.com`).

## Interfaz
- **Ajustes → Políticas de permisos**: sección "Red" con el modo y la lista que corresponde; los
  dominios se añaden y se quitan uno a uno.
- **Agente → Permisos**: "Red de este agente" muestra el resultado real (abierta, cerrada con sus
  dominios, o lista de la instalación) y de dónde viene, con un enlace para cambiarlo.
- **Probar permiso**: deja claro que es una simulación y avisa si la política lo permite pero el
  agente no tiene cargada la herramienta.
- **Ajustes → Salida de red**: la lista de la instalación. Lo que viene del despliegue se ve; lo
  añadido desde la interfaz se edita y se aplica en caliente.

## API
- `GET /api/settings/egress` y `PUT /api/settings/egress/extras` (administrador; 422 si un dominio
  no es válido o repite otra forma del mismo dominio).
- `GET /api/agents/{id}/effective-permissions`: red efectiva (modo, listas, origen) y conjuntos de
  herramientas que carga el runtime.
- `POST /api/agents/{id}/test-permission` devuelve además `tool_loaded`.

## Fallos del proveedor de modelo
Con los agentes leyendo webs, una respuesta corta que solo *contiene* un error (por ejemplo la
salida de un script: `ERROR HTTPError 403`) se tomaba por un fallo del proveedor: la tarea se
marcaba como fallida y se relanzaba. Ahora la tarea falla cuando el motor lo reporta
(`engine_failure`, que el runner toma de `failed`/`error` de Hermes) y no por el aspecto del texto.
La heurística anterior queda solo como respaldo para resultados sin ese dato, y además no se
aplica si la respuesta menciona una dirección ajena al proveedor del agente o si la ejecución ya
usó herramientas.

## Validación
- Backend: `tests/test_red_abierta.py`.
- Batería de la VM (N1-N6): lista de la instalación en caliente, red abierta por política, red
  cerrada por política, red efectiva, aviso de "Probar permiso" y `execute_code` con la política.
- Navegador real: `scripts/vm_browser_red.js`.

## Pendientes
- Lo que viene del despliegue solo se cambia en `.env`; la interfaz lo muestra pero no lo edita.
- Las herramientas de búsqueda web de Hermes (`web_search`, `web_extract`) siguen ocultas si no hay
  un proveedor de búsqueda configurado.
