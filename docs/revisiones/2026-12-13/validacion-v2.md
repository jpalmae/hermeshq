# Validación funcional de la interfaz V2

La interfaz objetivo es V2. Cada recorrido se verifica desde `/v2` con la sesión de la aplicación. La revisión original se conserva en [revision-funcional.md](revision-funcional.md).

## Evidencia por recorrido

| Hallazgos | Resultado comprobado | Prueba reproducible |
| --- | --- | --- |
| F01 | ZIP descargado y validado desde Ajustes V2. Tras añadir un segundo canal y reemplazar la instancia desde el ZIP, desaparece el canal posterior y se recupera el hilo original. En PostgreSQL se verifican políticas, claves compuestas, miembros, dependencias, archivos, inclusión opcional del historial, combinación, copia antigua y reversión ante fallo de escritura. | `scripts/vm_v2_inicio.js`, `backend/tests/test_recuperacion_funcional.py` |
| F02–F03 | Administrador crea un agente `standard`, asigna una cuenta nueva y crea el primer canal con ambos. El invitado ve su agente y comenta; el administrador recibe el evento de ese canal. | `scripts/vm_v2_inicio.js` |
| F04–F06 | Se distinguen los seis proveedores del mismo motor, se guarda y reabre Puget, se crea una plantilla con nodo real y se despliega con política y perfil. El agente se archiva y recupera detenido. | `scripts/vm_v2_operacion.js`, `backend/tests/test_operacion_funcional.py` |
| F07–F11 | Dos pedidos de texto idéntico conservan identificadores independientes. Uno queda cancelado y el otro obtiene 391 de Hermes. Un adjunto de entrada y un archivo de respuesta se descargan tras recargar y se coteja el contenido. | `scripts/vm_v2_operacion.js` |
| F12 | Ocho éxitos, una parcial, una fallida y dos canceladas dan 80 % sobre diez evaluables. En cola y en curso no cuentan como éxitos. Sin muestra, la tasa es nula. | `backend/tests/test_operacion_funcional.py` |
| F13 | Comprobación de pérdida temporal de salud mediante HTTP 503 simulado, conservación del último dato y reintento. | `scripts/vm_v2_inicio.js` |
| F14–F16 | Lectura simulada de una ruta denegada, invalidación al editar, lista de Pi y actualización de la política de red sin recargar. La disponibilidad inferida de la configuración no acredita la ejecución de una herramienta. | `scripts/vm_browser_red.js`, `scripts/vm_v2_operacion.js`, `frontend/src/v2/pages/V2AgentPermissionsTab.test.tsx` |
| F17–F18 | Validación de voz, distinción de dependencias y síntesis. El motor Piper produjo audio WAV mono a 22.050 Hz para `es_MX-ald-medium`. Las comprobaciones de configuración delegada no confirman acceso al proveedor. | `scripts/vm_v2_operacion.js`, `backend/tests/test_managed_integration_security.py` |
| F19–F20 | La aprobación comprueba zona, versión, formato y cambios posteriores. Historial con disparos y avisos; prueba de persistencia con registros pendientes y recogidos en PostgreSQL. El acuse de lectura externo no se infiere de la recogida. | `backend/tests/test_operacion_funcional.py`, `frontend/src/api/scheduledTasks.test.ts` |
| F21 | Mensajes directos registrados y delegaciones enlazadas a su ejecución. | `scripts/vm_v2_operacion.js` |
| F22–F24 | Enlace profundo con retorno tras login, preferencias tras recarga, 12 vistas a 390, 768 y 1440 px, dos sesiones de Chrome y evento `board.updated`. Se comprueban dependencias, comentarios, cancelación, filtro, paginación de 53 tareas y borrado de canal. El acceso desde V1 se rotula «Ir a V2» sin marca de vista previa y el inicio de sesión termina en `/v2` por defecto; V1 sigue disponible desde el pie de página. | `scripts/vm_v2_inicio.js`, `scripts/vm_browser.js`, `backend/tests/test_board_db.py` |

## Resultados de la pasada final

Primera pasada sobre una instancia PostgreSQL nueva con `hermeshq-runtime:qa13` y `hqfix-frontend`. El cotejo posterior detectó que la imagen `qa13` no contenía los últimos ajustes en `instance_backup.py`. Las pruebas de recuperación se repitieron con una compilación limpia del commit publicado.

| Comprobación | Resultado |
| --- | --- |
| Restauraciones aisladas en PostgreSQL 16, con y sin política asignada | 2/2 · `1 agente · 1 canal · 1 política` en cada destino |
| Batería de aplicación sobre instancia nueva | 58/58 |
| Suite de backend en Linux | 4.545 pasadas · 288 omitidas · 0 fallos |
| Frontend: `tsc`, ESLint y Vitest | Sin errores · 59 pruebas |
| `vm_v2_operacion` sobre instancia de batería | 8/8 bloques |
| `vm_browser` (tablero) | 15/15 · 139 tramas de WebSocket recibidas |
| `vm_browser_red` (permisos y red) | 10/10 |
| `vm_v2_inicio` sobre instancia vacía desechable | 6/6 bloques |

En macOS queda un fallo histórico ajeno a este cambio: `test_latido_protegido` lee `/proc`, que no existe en ese sistema.

## Verificación posterior a la publicación en `unstable`

- `df79c3b0`: 16.168 archivos verificados por SHA-256 en la VM antes de compilar. El contenido estático completo de la interfaz coincide con el recorrido de Chrome anterior. La copia de `instance_backup.py` dentro del contenedor coincide con Git.
- Chrome en una instancia limpia: `/login` y `/` terminan en `/v2`, V2 → V1 → V2 funciona y `/v2/board?origen=qa` conserva sus parámetros. Evento en vivo, dos restauraciones aisladas y los 6 bloques de primer uso correctos.
- Respaldo operativo de **la VM** `hermeshq-backup-20261213T204618Z.tar.gz`: SHA-256 `9757f19aac78cbf45ea044bbc6689a77258405efc12b89846230639122d04480`. Se extrajeron y cotejaron 21.825 archivos, se comparó la configuración y se recuperó el volcado con `pg_restore --exit-on-error` en PostgreSQL 16 aislado. Se verificaron los componentes del respaldo, sin ejecutar `restore-instance.sh` contra la instalación activa.
- Sobre un clon aislado de ese respaldo, el ZIP se creó, validó y restauró en ambos modos. Coincidieron los recuentos de todas las tablas incluidas, las políticas asociadas, los textos de tareas y publicaciones y los SHA-256 de 21.821 archivos de agentes. La muestra contenía 9 agentes, 12 políticas, 2 canales, 36 publicaciones, 65 tareas y 952 registros de actividad.

## Repetición

- `scripts/vm_v2_inicio.js`: instancia **desechable y vacía**, con `HQ_EMPTY=1`. La prueba reemplaza la base y los archivos de esa instancia.
- `scripts/vm_v2_operacion.js`: instancia de validación preparada con `scripts/vm_battery.py`, con `HQ_BATTERY=1`. Usa Puget, agentes Hermes y Pi y el archivo `nota.txt` de la batería. Retira los agentes, la plantilla, la política y la programación de su recorrido.
- `scripts/vm_browser.js` y `scripts/vm_browser_red.js`: instancia de batería, directorio de capturas en `HQ_SHOTS`. Ejecutar los recorridos en serie para que no compitan por las mismas solicitudes o cambios de configuración.
- Los cuatro guiones usan Node, `playwright-core`, Chrome y las variables `HQ_URL`, `HQ_USER` y `HQ_PASS` del entorno de ensayo. La batería de aplicación y las pruebas del navegador son complementarias.

## Límites

Las operaciones externas de Microsoft 365, Teams, Telegram, WhatsApp, correo, Google y nube requieren cuentas de prueba y verificación en destino. La comprobación de anchura evita regresiones de desplazamiento horizontal en todo el documento; no equivale a una auditoría completa de accesibilidad o traducción.
