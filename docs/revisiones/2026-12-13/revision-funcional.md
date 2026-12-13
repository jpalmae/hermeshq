# Revisión funcional de SixAgentic

HermesHQ · 13 de diciembre de 2026 · Referencia: `main` en `0096af9b`, versión 2026.12.10.1

## Qué puede creer el usuario

**Los agentes ejecutan trabajo real. El problema es que la aplicación no siempre permite saber qué ocurrió.** Una pregunta generó dos respuestas visibles. Una tarea desapareció mientras se ejecutaba. Una conexión de voz apareció como correcta con una voz inexistente. Y una copia que pasó la validación falló al restaurarla.

Mi primera decisión sería corregir la recuperación y el seguimiento de cada pedido antes de sumar otra interfaz o más integraciones.

| Prioridad | Qué resolver | Cómo se reconoce el resultado |
| --- | --- | --- |
| P0 · Recuperación | La copia de Ajustes no reconstruye la instalación. | Una instancia vacía recupera agentes, políticas y tablero. |
| P1 · Operación | Hay recorridos bloqueados, resultados que no se ven y confirmaciones que exceden lo comprobado. | Una persona puede empezar, ejecutar, verificar y corregir sin recurrir a la API. |
| P2 · Coherencia | Las versiones, el historial, la navegación y el lenguaje presentan reglas diferentes. | La misma acción y el mismo dato significan lo mismo en todas las pantallas. |

### Qué sí funcionó

Envié una pregunta a Hermes y obtuve el cálculo correcto. Delegué un encargo a Pi detenido: arrancó, se creó una tarea y llegó el resultado. Una programación ejecutada manualmente con Pi activo también terminó correctamente. El perfil inicial fue `standard`.

### Alcance de la revisión

Recorrí V1, V2 y V3 en Chrome, como administrador y usuario normal, con una instalación vacía y otra con datos. Contrasté las pantallas con peticiones, registros y código. Las pruebas se hicieron en entornos de ensayo. La última sección indica qué quedó sin verificar en servicios externos.

**Lectura:** 24 hallazgos: 1 crítico, 17 de prioridad alta y 6 de coherencia. «VM» indica observación directa en una máquina virtual; «código» identifica lo deducido de la implementación. Cada condición de cierre describe cómo comprobar la corrección.

## La copia de Ajustes no garantiza la recuperación

### F01 · P0 · Un ZIP válido puede perder el tablero o fallar al restaurar

**VM y restauraciones aisladas.** En una instalación con 2 canales, 12 políticas y 65 tareas pedí la copia con las cuatro opciones activadas. El ZIP de 77.824.637 bytes contenía agentes e historial, pero faltaban las políticas y las tablas del tablero. El validador lo aceptó sin errores ni advertencias.

Repetí la prueba con datos mínimos en PostgreSQL 16. Generé dos copias con el servicio de la aplicación y restauré cada una en una base recién migrada, en modo reemplazo.

| Origen de prueba | Validación | Resultado en destino vacío |
| --- | --- | --- |
| Un agente sin política asignada, un canal y una política disponible | Válida | La restauración informó éxito. Quedaron **1 agente, 0 canales y 0 políticas de prueba**. |
| Mismos datos, ahora con la política asignada al agente | Válida | Falló al insertar el agente porque su política no existía en destino. La transacción no dejó el agente restaurado. |

El problema está en el inventario. El agente guarda el identificador de la política, pero el exportador no incluye la definición. Tampoco incorpora canales, miembros, dependencias ni publicaciones del tablero. Guardar el historial de ejecuciones no los reconstruye.

**Medida inmediata:** identificar el ZIP como exportación parcial e informar qué omite al crearlo y al validarlo. Para recuperación integral, conservar el procedimiento que incluye el volcado de PostgreSQL y los espacios de trabajo. El respaldo operativo `.tar.gz` de producción usa ese otro procedimiento; no se ensayó su restauración aquí.

**Cierre:** versionar el contenido y validar las referencias antes de reemplazar datos. Restaurar en una instalación vacía y comparar políticas efectivas, miembros, tareas, dependencias, archivos e historial. Ensayar también la importación de copias antiguas y el modo combinar.

Fuentes: `services/instance_backup.py:89–109,180–231,337–350,454–475,523–565` · `models/agent.py:73–78` · `scripts/backup-instance.sh:68–84`.

## El primer día: entrar, invitar y trabajar

### F02 · P1 · No se puede crear el primer canal desde el tablero

**VM vacía.** Como administrador vi «Crea un canal» y conté **cero botones o enlaces** en el contenido de Tablero. Crear el primer agente no lo resolvió. La rama que dibuja «Nuevo canal» exige que ya haya canales. Esto vuelve a ocurrir al borrar el último.

En la instalación con canales sí pude crear otro. El formulario permite añadir agentes, pero no personas. El servidor admite miembros humanos y los necesita para que un usuario normal vea el canal. Tras crear el canal, la pantalla mantuvo seleccionado el anterior.

**Cierre:** mostrar «Crear primer canal» al administrador, incluir personas y agentes, permitir gestionar miembros y seleccionar el canal recién creado. El invitado debe poder entrar y comentar. Si no está invitado, indicarle cómo solicitar acceso.

### F03 · P1 · El usuario nuevo recibe instrucciones imposibles

**VM.** Creé una cuenta normal desde V2. Se guardó sin agentes y no había selector para asignarlos. Su inicio ofrecía «Crear agente», pero al seguirlo no aparecía el formulario. Usuarios mostraba «0 cuentas» y «Nuevo usuario» pese a recibir HTTP 403. En Builder se puede empezar a diseñar, aunque la creación final requiere administrador. Al asignar un agente por API, pasó a verlo.

**Cierre:** llevar a V2 la asignación que ya existe en V1. Para un usuario sin agentes, ofrecer «Solicitar acceso» o «Enviar propuesta al administrador». Ocultar las acciones administrativas y distinguir sin acceso de sin datos.

Fuentes: `V2BoardPage.tsx:51–53,88–91,114–126,215–235,295–342` · `services/board.py:162–193` · `routers/board.py:161–177,298–329` · `V2UsersPage.tsx:22–39,70–106` · `V2Dashboard.tsx:113–115,204–211` · `routers/agent_builder.py:95–97`.

## Crear un agente que esté listo para trabajar

### F04 · P1 · Elegir Puget selecciona NVIDIA

**VM.** Seleccioné «Puget» por su nombre en Nuevo agente. El formulario mostró «NVIDIA NIM API», su modelo y su URL. Seis proveedores compartían el identificador técnico `openai-codex`: NVIDIA, Puget, Nous, OpenAI, OpenAI-compatible y Gemini. V2 recupera la primera coincidencia. La prueba se detuvo antes de enviar una petición a ese destino.

**Cierre:** identificar el proveedor por su `slug` único y resolver el motor por separado. Al cambiar, recalcular modelo, destino y credencial compatible. Elegir, guardar, reabrir y probar los seis proveedores, incluido el alternativo y los auxiliares.

### F05 · P1 · La plantilla se guarda pero no sirve tal cual

**VM.** Guardé una plantilla en Ajustes: HTTP 201. Su campo de nodo contenía el identificador del primer agente. No correspondía a ningún nodo. Al crear desde esa plantilla por la API, sin sobrescribir el nodo, obtuve HTTP 404. El listado solo ofrecía nombre y descripción.

**Cierre:** crear la plantilla a partir de un agente o de una configuración explícita. Elegir un nodo real al usarla. Ofrecer «Crear desde plantilla», editar y eliminar. El agente resultante debe conservar motor, perfil, política y capacidades elegidas.

### F06 · P2 · Falta distinguir creado, preparado y recuperable

**VM.** En la instancia vacía se creó un agente `standard`, detenido y sin referencia de clave, con invitación a enviar el primer mensaje. Eso no demuestra que el modelo esté disponible. Al archivar otro agente en V2 desapareció del listado, sin filtro de archivados. V1 sí tiene ese filtro.

**Cierre:** mostrar requisitos pendientes y permitir una prueba mínima del modelo. Al archivar, ofrecer «Deshacer» y una vista de archivados desde la que se pueda restaurar.

Fuentes: `V2AgentsPage.tsx:32,69–76,91–133,213–260` · `V2AgentConfigTab.tsx:65–69,201–212,330,368` · `components/settings/TemplatesTab.tsx:17–27,54–65` · `routers/agents_template.py:180–196` · `pages/AgentsPage.tsx:79–80,656–659`.

## Una petición, una ejecución, un resultado

### F07 · P1 · Una consulta de la consola aparece dos veces

**VM.** Pregunté una sola vez cuánto es 23 por 17. La conversación mostró dos preguntas y dos respuestas con 391. La segunda pregunta incluía las instrucciones internas sobre la hora. En Tareas apareció una tarjeta en Hecho y otra en Entrada con el prefijo «Desktop». El navegador solo envió una solicitud para crear la tarea.

| Registro | Origen observado | Resultado |
| --- | --- | --- |
| Ejecución de consola | Tarea original | Completada, 256 tokens registrados, columna `done`. |
| Registro del turno | `source=desktop`, `platform=hermeshq` | Completado, 0 tokens registrados, columna `inbox`. |

En las 65 filas previas de la VM, 32 figuraban como Desktop sin dispositivo, con duración cero. De esas 32, **30** coincidían en agente y respuesta con otra tarea completada a menos de 10 segundos; **26** coincidían además en el texto de entrada. Es una señal de duplicación, no una prueba de doble consumo ni un porcentaje extrapolable a producción.

**Cierre:** asociar el evento de telemetría a la ejecución existente mediante un identificador estable. Solo crear una ejecución independiente cuando realmente nació en otro cliente. Conservar los eventos para diagnóstico. No borrar históricos por similitud textual.

### F08 · P1 · El chat mezcla trabajos de distinto origen

**VM.** En un agente encontré 32 tareas y 32 burbujas de usuario: entre ellas había 6 trabajos del tablero y 3 del chat público. En una constaba el adjunto `nota.txt` de 12 bytes; la conversación no ofrecía un enlace de descarga. En esa vista se dibuja cada tarea como si fuera un mensaje.

**Cierre:** separar conversación, historial de ejecuciones y actividad de canales. Cada resultado debe mostrar origen, hora, archivos realmente descargables y un enlace a su ejecución. Comprobar que se recupera el mismo archivo tras recargar.

Fuentes: `plugin_templates/hermeshq_guard/__init__.py:209–231` · `services/hermes_installation/manager.py:568,842–843` · `routers/internal_control.py:991–1048` · `V2AgentDetailPage.tsx:55,77–80,283–350`.

## Seguir una tarea hasta el final

### F09 · P1 · Tareas V2 esconde las ejecuciones que requieren atención

**VM.** Con el agente filtrado había una tarea `running` en la API y **cero tarjetas** en pantalla. Al cancelar otra, el servidor devolvió `cancelled` en la columna `failed`; también desapareció. Quedaron 66 registros frente a 65 tarjetas. Probé los tres movimientos de columna incompatibles y los tres devolvieron HTTP 400.

| Contrato | Columnas |
| --- | --- |
| Comunes | `inbox`, `blocked`, `review`, `done` |
| El servidor las produce o admite, pero V2 no las dibuja | `planned`, `running`, `failed` |
| V2 las ofrece y el servidor las rechaza | `assigned`, `in_progress`, `archived` |

**Cierre:** compartir el catálogo de columnas con la API. Mantener visible cualquier valor desconocido. Mostrar por separado el estado de ejecución y la clasificación manual. Debe conservarse el mismo identificador al pasar por cola, ejecución, fallo, cancelación o éxito.

### F10 · P1 · «Despachada» puede significar «esperando a que alguien encienda el agente»

**VM.** En Tareas recibí «Task dispatched» con el agente detenido. La tarea quedó en cola. «Ejecutar ahora» en Programaciones devolvió 202 y actualizó la última ejecución aunque seguía esperando. En cambio, Conversación y Delegar sí arrancaron el agente.

**Cierre:** elegir una regla común. Recomiendo ofrecer «Iniciar y ejecutar» o «Dejar en cola» si está detenido. Mostrar qué falta para avanzar y enlazar el pedido. Separar hora de solicitud, inicio y fin.

### F11 · P2 · Cuesta recuperar un resultado anterior

**VM y código.** Las tarjetas V2 muestran el pedido, no la respuesta ni un enlace al detalle. El cliente toma las últimas 200 tareas por defecto y filtra después. En V3 la tabla recorta a 60. El enlace «Tablero» de tareas recientes abre Tareas, no el tablero compartido.

**Cierre:** llamar «Ejecuciones» al historial, mantener «Tablero» para el trabajo compartido y enlazarlos. Filtrar y paginar en el servidor. Una tarea antigua debe abrirse por URL con resultado, adjuntos y actividad.

Fuentes: `services/task_board.py:7–44` · `routers/tasks.py:31–46,124–127,177–182` · `services/agent_supervisor.py:1114` · `V2TasksPage.tsx:11,62–70,104–109,164–230` · `V2Dashboard.tsx:258–260` · `api/tasks.ts:6–15` · `v3/pages/V3TasksPage.tsx:15,134`.

## Las cifras del inicio necesitan contexto

### F12 · P1 · El 100 % de éxito incluye trabajos que no terminaron bien

**VM.** Con cero tareas, el panel mostró 100 % de éxito y 0 segundos de tiempo medio. Tras cancelar una tarea, el total pasó a 66 y siguió marcando 100 %. Además, un registro marcado como completado indicaba `resultado_incompleto=true` y `max_iterations`. La etiqueta del motor y el cumplimiento del encargo son datos diferentes.

**Código.** La fórmula actual resta únicamente los fallos del total. Las cancelaciones y tareas en cola también cuentan a favor. Las copias de telemetría de duración cero entran en el promedio. La alerta de V2 compara un porcentaje de 0 a 100 con `0.9`.

**Cierre:** calcular la tasa sobre ejecuciones únicas finalizadas, distinguiendo completas, parciales y fallidas. Mostrar canceladas, activas y en cola por separado. Sin muestra, mostrar «Sin datos». Ejemplo: 8 completas, 1 parcial, 1 fallida y 2 canceladas deben dar **80 % sobre 10 evaluables**, con 2 canceladas aparte.

### F13 · P1 · «All systems OK» persiste cuando no hay datos fiables

**VM.** En una pasada rápida, las consultas de salud, agentes y tareas devolvieron HTTP 503. V2 mostró el indicador verde y columnas vacías. Al repetir la navegación a ritmo normal llegaron los datos. Esta prueba reproduce la presentación de un fallo transitorio; no mide la disponibilidad habitual del servicio.

**Código.** El indicador se basa en agentes en error y errores recientes. Si faltan respuestas, ambos contadores toman cero. V1 sí contempla el fallo de lectura de salud.

**Cierre:** distinguir «Consultando», «Sin datos», «Desactualizado» y «Con incidencias». Mostrar la hora del último dato correcto, conservarlo si falla la actualización y ofrecer reintento. «Sin errores recientes» describe mejor lo que se mide.

Fuentes: `routers/dashboard.py:228–267,318–375,405–414` · `services/agent_supervisor.py:1382–1383,1424–1429` · `V2Dashboard.tsx:84,129–140` · `v2/components/V2Shell.tsx:38–45` · `pages/DashboardPage.tsx:20–24`.

## Permisos: qué se permite y qué se puede ejecutar

### F14 · P1 · El simulador de lectura evalúa otra ruta

**VM.** Configuré una ruta de ejemplo denegada. Seleccioné `read` y escribí `/workspace/ejemplo.txt`. La pantalla respondió «Permitido». El mismo simulador, recibiendo la ruta en el campo de archivo, respondió «Denegado». V2 manda toda entrada como `command`; el evaluador de archivos espera `path` o `file_path`.

**Cierre:** adaptar los campos a cada herramienta y mostrar el valor evaluado. Borrar el resultado anterior al editar. Mantener la etiqueta «Simulación». La prueba comparó decisiones, no leyó el archivo ni demuestra que la ejecución real ignore la política.

### F15 · P1 · Pi muestra herramientas distintas de las configuradas

**VM y código.** En Pi guardé solo `read` y `bash`. La consulta de permisos señaló que `bash` no estaba cargada y `edit` sí. El diagnóstico usa las agrupaciones de Hermes mientras Pi recibe su propia lista. Comprobé la discrepancia con la configuración; no ejecuté esas dos herramientas.

**Cierre:** obtener las capacidades del motor seleccionado. Distinguir «configurada», «cargada», «permitida» y «probada». Si no hay confirmación del motor, decir «sin comprobar». Comparar las listas real y mostrada en Hermes y Pi.

### F16 · P1 · Guardar una política deja dos versiones de la red en pantalla

**VM.** Asigné una política abierta. La tarjeta de política cambió y la API devolvió `open`, pero la tarjeta de red siguió en «Lista de la instalación». Al recargar apareció «Red abierta». Lo reproduje en una segunda pasada sin errores HTTP.

**Cierre:** refrescar los permisos efectivos al cambiar el agente o sus políticas. Mostrar el origen y la lista vigentes sin recargar. Indicar cuándo se aplicará el cambio si una ejecución ya está en curso.

Fuentes: `V2AgentPermissionsTab.tsx:36–69,169–205,216–229` · `api/agents.ts:72–89` · `services/permission_enforcer.py:252–270,342–352` · `services/egress_policy.py:33–83` · `services/pi_runtime.py:72,112,180`.

## Qué comprueba «Probar conexión»

### F17 · P1 · Una voz inexistente recibe «connection OK»

**VM.** Guardé `qa_no_existe_987` como voz local. El botón devolvió éxito y mostró «Voice (Local): connection OK». El detalle decía que las dependencias estaban disponibles. Tras desactivar la integración, el éxito anterior seguía visible. La prueba no sintetizó audio.

**Cierre:** ofrecer «Comprobar instalación» y «Escuchar muestra» como acciones distintas. Validar la voz seleccionada, identificar la voz realmente utilizada y reproducir una frase corta. Marcar como desactualizada cualquier prueba si cambia la configuración o se deshabilita.

### F18 · P1 · El mismo mensaje verde representa verificaciones distintas

**Código.** Los paquetes delegados de Microsoft 365 y SharePoint devuelven éxito al estar habilitados; la validación del usuario ocurre después. El borrador vacío de la fábrica también incluye una respuesta positiva de ejemplo. V2 transforma el éxito en «connection OK». Esto no implica que las operaciones reales de estas integraciones sean ficticias.

| Componente | Evidencia que sí existe | Texto o prueba recomendados |
| --- | --- | --- |
| Voz local y Edge | Bibliotecas o binario disponibles | «Instalado» y, por separado, muestra de audio y transcripción. |
| Correo, calendario, Teams y SharePoint | Integración habilitada | «Falta conectar cuenta» o prueba de lectura mínima para esa persona. |
| Fábrica: plantilla vacía | Se carga el código inicial | «Ejemplo sin implementar». Exigir una prueba definida al publicar. |
| Google Drive y Gamma | El código sí consulta al proveedor | Mostrar recurso probado, fecha y alcance. Sin prueba externa en esta revisión. |

**Cierre:** cada verificación debe devolver qué comprobó, con qué configuración y cuándo. En la ficha del agente, reunir herramientas, permisos, cuentas conectadas y última prueba. Para Boss, separar «leer URL», «buscar» y «generar audio»: cada una tiene requisitos propios.

Fuentes: `V2AgentIntegrationsTab.tsx:64–80,165–195` · `integration_packages/{voice-local,voice-edge,ms365-mail,ms365-calendar,ms365-teams,sharepoint,google-drive,gamma-app}/healthcheck.py` · `services/integration_factory.py:402–405,550–569`.

## Programar, aprobar y entregar

### F19 · P1 · Se puede aprobar sin ver toda la programación

**VM y código.** Guardé por API una programación para las 09:00 de Madrid con formato de salida. V2 la etiquetó como hora de Chile y mostró las 05:00 como próxima ejecución en el navegador chileno. No enseñó el formato. En V2, la confirmación de aprobación no lo incluye, pero la solicitud sí lo envía. V1 ya lo muestra junto a la versión.

**Cierre:** utilizar la zona horaria guardada, señalar la conversión local y previsualizar tres próximas ejecuciones. Al aprobar, mostrar instrucción, formato, versión, propietario, destino y horario exactos. Si cambian, volver a pedir confirmación.

### F20 · P1 · Activar un aviso no demuestra que se entregó

**Código.** «Avisar en el chat» guarda una preferencia. Si no se resuelve un destino válido, el servicio puede generar cero notificaciones. El historial de la pantalla tampoco distingue un trabajo omitido por solapamiento, uno disparado y uno entregado. El panel de aprobaciones existe por separado y carece de una entrada visible en la navegación revisada.

**Cierre:** mostrar destinatario y canal antes de activar. Mantener un historial por programación con hora prevista, disparo, ejecución, resultado y confirmación de entrega. Si no hay recibo, decir «Enviado, sin confirmación». Incluir un acceso a pendientes desde el agente y el inicio.

### F21 · P2 · Mensaje directo y delegación prometen efectos diferentes

**VM.** Envié un mensaje directo a un agente detenido. El registro decía `delivered`, sin tarea y sin arranque. Al delegar en Pi detenido se creó una tarea, arrancó y respondió 15. Con Pi activo, «Ejecutar ahora» también terminó y devolvió 34.

**Cierre:** describir «Mensaje» como aviso registrado si no hay acuse del agente. Para «Delegar», enlazar ejecución, resultado y respuesta al remitente. En difusión, informar cuántos destinatarios recibieron o confirmaron el aviso.

Fuentes: `V2SchedulesPage.tsx:119–132,278–306` · `api/scheduledTasks.ts:77–91` · `pages/ScheduledTasksPage.tsx:138–154` · `services/schedule_notifications.py:577–622` · `services/scheduler.py:80–105` · `routers/aprobaciones.py:76–140` · `models/message.py:20` · `services/comms_router.py:22–68` · `routers/comms.py:54–65`.

## Una sola aplicación para el usuario

### F22 · P2 · Cambian la navegación y el significado de «Auditoría»

**VM y código.** Entrar sin sesión desde `/v2/board` o `/v2/account` terminó en `/`. El acceso a V2 está rotulado «Preview». Desde V2, el enlace al constructor del formulario y «Mi cuenta» de Microsoft 365 vuelven a V1. En V1 «Auditoría» consulta acciones administrativas; en V2 muestra actividad de agentes. V3 solo expone cuatro rutas.

**Cierre:** elegir una navegación principal y conservar enlaces profundos al iniciar sesión. Recomiendo completar V2 antes de hacerla predeterminada. Separar «Actividad» de «Auditoría administrativa» y mantener accesibles las funciones de V1 hasta igualar la cobertura.

### F23 · P2 · «En vivo» depende de la pantalla por la que se entró

**VM y código.** En navegación directa, V1 abrió la conexión de eventos. V2 y V3 no la abrieron en las rutas recorridas. V2 actualiza tareas y tablero mediante consultas periódicas y V3 ofrece actividad en vivo leyendo el almacén de eventos. Una actualización periódica puede ser suficiente, pero no acredita un flujo en vivo.

**Cierre:** conectar el flujo en el nivel común, mostrar su estado real y la hora de actualización. Con dos navegadores, verificar que una acción en uno se vea en el otro. Si se pierde la conexión, mostrar el cambio a consulta periódica y recuperar eventos.

### F24 · P2 · La pantalla pequeña y las preferencias no se sostienen

**VM.** En siete vistas V2 con ventana de 390 px, el documento midió 1.178–1.179 px. Al ir a Ajustes, el área útil podía quedar fuera de vista. En V1, el mapa de siete agentes llevó una ventana de 1.440 px a 3.275 px. Al guardar español y tema claro, V2 mantuvo el tema Corp y mezcló idiomas, incluso claves como `agents.title`.

**Cierre:** menú adaptable, formularios en una columna y desplazamiento limitado al mapa o tabla. Unificar preferencias de aspecto e idioma. Comprobar a 390, 768 y 1.440 px y recorrer por teclado los formularios con etiquetas asociadas.

Fuentes: `App.tsx:143–199` · `components/layout/AppShell.tsx:41,227–231` · `v2/components/V2Shell.tsx:19–57` · `V2AuditPage.tsx:14–26` · `pages/AuditPage.tsx:54–71` · `V2MyAccountPage.tsx:37–46` · `api/board.ts:66–100` · `v3/pages/V3Dashboard.tsx:28,155–179`.

## Orden de corrección y pruebas de salida

### 1. Recuperar una instalación de verdad

**F01.** Corregir primero el inventario de la copia web y comprobar restauraciones en una base vacía. Mientras tanto, distinguir comprobación de formato de restauración ensayada. Publicar el inventario incluido y las omisiones.

### 2. Hacer trazable cada pedido

**F07–F13.** Separar el encargo del usuario, sus intentos de ejecución y los eventos de diagnóstico. Un pedido puede generar varios intentos y entregas, pero solo un resultado principal. No deduplicar con el texto del mensaje: dos peticiones deliberadamente iguales deben seguir siendo independientes.

**Prueba de salida:** enviar dos solicitudes idénticas intencionadas, cancelar una y dejar terminar la otra con un adjunto. Deben quedar dos encargos, una cancelación, un resultado descargable y métricas reconciliables. Repetir con una tarea parcial y otra fallida.

### 3. Conseguir que la configuración diga la verdad

**F04–F06 y F14–F18.** Reutilizar el selector de proveedor y el cálculo de capacidades entre alta, edición, plantillas y diagnóstico. Cada prueba debe decir si verificó configuración, dependencias, conexión, autorización u operación.

**Prueba de salida:** configurar un agente Hermes y otro Pi. Cambiar proveedor y política, abrir de nuevo y comprobar que el destino y la lista de herramientas se conservan. Una voz inexistente no debe generar una confirmación de audio.

### 4. Completar el trabajo en equipo

**F02–F03 y F19–F21.** Facilitar el primer canal y la asignación de personas. Mostrar el circuito completo desde una programación o delegación hasta la entrega.

**Prueba de salida:** en una instalación vacía, un administrador crea un agente, invita a una persona y crea el primer canal. La persona entra, trabaja y ve qué se entregó sin usar la API. Revisar el horario y la entrega con dos zonas distintas.

### 5. Consolidar la experiencia

**F22–F24.** Definir una navegación principal, conservar las rutas existentes y trasladar lo que aún obliga a cambiar de versión. Unificar actividad, preferencias y estados de carga. Verificar en móvil y en escritorio antes de retirar accesos anteriores.

## Cobertura y límites de la evidencia

### Qué se revisó

**Entorno.** Chrome real sobre la VM de validación, una instancia temporal sin datos y un entorno aislado para recuperación. La VM mostraba la versión de desarrollo `2026.11.30.5`. Comparé por SHA-256 27 archivos clave de sus fuentes con `main` en `0096af9b`: los 27 coincidieron. Entre esa referencia y `unstable` en `bd24631e` solo diferían `VERSION` y el guion de prueba de navegador.

**Recorrido.** Inicio y acceso por enlace, cuenta, usuarios, agentes, constructor, configuración, canales, integraciones, permisos, dispositivos, habilidades, archivos, registro, actividad, tareas, tablero, programaciones, comunicaciones, auditoría, nodos, manual y las 17 pestañas de Ajustes V2. Revisé las cuatro rutas V3 y contrasté flujos con V1. Abrir una vista acredita que se puede navegar, no que cada integración funcione.

| Tipo de evidencia | Qué permite concluir |
| --- | --- |
| Ejecución real en esta revisión | Altas, asignación, archivo, cambio de política, prueba de voz local, plantillas, conversación Hermes, cancelación, canal, comunicación directa, delegación a Pi, disparo manual y recuperación de copias. |
| Lectura de implementación | Alcance de las pruebas de Microsoft 365 y la fábrica, lógica de aprobación, disponibilidad de notificaciones, límites de historial y provisión remota. |
| Evidencia anterior, no repetida aquí | La batería previa comprobó acceso de red, adjuntos del chat público, dependencias del tablero y recuperación de cola. No cubría todos los recorridos descritos. |
| Queda por verificar con servicios reales | Envío y acuse en Teams, Telegram, WhatsApp y correo; operaciones reales en M365, Google y nube; OAuth corporativo, MFA con correo, dispositivo físico, terminal interactiva, cliente MCP externo y restauración del respaldo operativo. |

### Cómo evitar que vuelva a pasar

La prueba C5 envía un cambio de nombre con `PATCH`, ruta que gestiona el destino de entrega, y solo comprueba el código HTTP. Debe usar `PUT` y volver a leer el nombre. La prueba de navegador del tablero cuenta conexiones de toda la sesión; debe exigir un evento del tablero en la ruta examinada. Añadir recorridos desde cero, con rol normal, errores y recarga.

**Referencias:** las rutas abreviadas parten de `backend/hermeshq/` y `frontend/src/`; los archivos `V2*.tsx` están en `frontend/src/v2/pages/`. Pruebas: `scripts/vm_battery.py:363–372`, `scripts/vm_browser.js:135–140,291–294` y `routers/scheduled_tasks.py:112–115,170–183`.
