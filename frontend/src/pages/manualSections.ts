type Translation = [es: string, en: string];

type Chapter = {
  id: string;
  title: Translation;
  path?: string;
  admin?: boolean;
  steps: Translation[];
  image?: [file: string, ...caption: Translation];
  size?: [width: number, height: number];
  video?: "hierarchy" | "traffic" | "board" | "builder";
};

export const chapters: Chapter[] = [
  {
    id: "overview",
    title: ["Entrar y recuperar el acceso", "Sign in and recover access"],
    steps: [
      ["Abre la dirección de tu instalación. Usa tu cuenta local o el proveedor de tu organización. Si se solicita un código, revisa el correo indicado. Tras reenviarlo, introduce el más reciente en la misma pestaña.", "Open your installation’s address. Use your local account or your organization’s sign-in provider. If prompted for a code, check the indicated mailbox. After a resend, enter the latest code in the same tab."],
      ["El inicio normal lleva a Resumen (/v2). Si abriste un enlace a una ejecución o a un canal, el inicio local conserva el destino. El pie de página da acceso a este manual y a V1.", "A normal sign-in opens Overview (/v2). If you followed a run or channel link, local sign-in keeps your destination. The footer links to this manual and V1."],
      ["Para recuperar una cuenta local, pulsa «¿Olvidaste tu contraseña?», solicita el enlace y abre el último correo. Escribe la nueva contraseña dos veces y vuelve a entrar. Si el enlace caducó, pide otro. Para una cuenta corporativa usa la recuperación de tu organización.", "To recover a local account, use Forgot password, request a link and open the latest email. Enter the new password twice and sign in again. Request a new link if it expired. Recover corporate accounts through your organization."],
    ],
    image: ["login", "Acceso local en una instalación de ejemplo.", "Local sign-in on the sample installation."],
  },
  {
    id: "account",
    path: "/v2/account",
    title: ["Mi cuenta", "My account"],
    steps: [
      ["Pulsa tu avatar para cambiar la foto y el nombre visible. Guarda por separado el idioma y el tema. Elige el valor de la instancia si quieres seguir sus cambios.", "Select your avatar to edit your photo and display name. Save language and theme separately. Choose the instance default to follow future changes."],
      ["Una cuenta local puede cambiar su contraseña con la actual. Cierra sesión desde esta pantalla al terminar en un equipo compartido.", "Local users can change their password using the current one. Sign out here when you finish on a shared device."],
      ["Si necesitas trabajar con tu correo o calendario, conecta tu cuenta de Microsoft 365 y revisa el consentimiento. El agente también necesita los permisos correspondientes en Integraciones.", "To use your mailbox or calendar, connect your Microsoft 365 account and review the consent request. The agent also needs the corresponding scopes under Integrations."],
    ],
    image: ["account", "Perfil, idioma y preferencias de la cuenta.", "Profile, language and account preferences."],
  },
  {
    id: "dashboard",
    path: "/v2",
    title: ["Leer el resumen de flota", "Read the fleet overview"],
    steps: [
      ["Comprueba agentes activos, errores y ejecuciones recientes. Abre una ejecución para ver el resultado. Si aparece un aviso de datos desactualizados, revisa la conexión y pulsa Reintentar antes de tomar decisiones.", "Check running agents, errors and recent runs. Open a run to see its result. If a stale-data notice appears, check connectivity and retry before acting."],
      ["La tasa de éxito divide los éxitos completos por los éxitos, parciales y fallos finalizados del periodo. Ocho éxitos, una parcial y un fallo dan 80 %. Las canceladas, en cola y en curso quedan fuera del cálculo.", "Success rate divides full successes by finished successes, partials and failures in the period. Eight successes, one partial and one failure yield 80%. Cancelled, queued and running work is excluded."],
      ["Despliega Mapa de agentes para explorar relaciones sin salir del resumen. En móvil, desplaza la navegación superior para encontrar el resto de las vistas.", "Expand Agent map to explore relationships without leaving the overview. On mobile, scroll the top navigation to reach more views."],
    ],
    image: ["dashboard", "Los contadores de agentes y los de ejecuciones miden cosas distintas.", "Agent counts and run counts measure different things."],
  },
  {
    id: "agents",
    path: "/v2/agents",
    title: ["Crear un agente Hermes o Pi", "Create a Hermes or Pi agent"],
    steps: [
      ["Busca por nombre, estado o modelo. Si falta un agente, incluye los archivados y pide que revisen tu asignación. Para crear uno necesitas acceso administrativo, un nodo disponible y un proveedor configurado.", "Search by name, status or model. If an agent is missing, include archived agents and check your assignment. Creation requires admin access, an available node and a configured provider."],
      ["Pulsa Nuevo agente, escribe un nombre y elige motor, nodo y proveedor. Conserva el perfil standard y la lista de red de la instalación para empezar. El perfil limita capacidades; la política de permisos añade reglas.", "Select New agent, enter a name and choose an engine, node and provider. Start with the standard profile and installation network list. The profile limits capabilities; permission policies add rules."],
      ["Revisa en Avanzado el modelo y las instrucciones. Guarda, abre la ficha y comprueba el modelo antes de asignar trabajo. Si necesitas cambiar la configuración, usa Config y vuelve a probar.", "Check model and instructions in Advanced. Save, open the agent and test the model before assigning work. After a change in Config, repeat the test."],
    ],
    image: ["create", "La creación permite usar el proveedor predeterminado o elegir un preset.", "Use the default provider or select a preset when creating an agent."],
  },
  {
    id: "builder",
    admin: true,
    path: "/v2/builder",
    title: ["Diseñar con el constructor", "Design with the builder"],
    steps: [
      ["Comprueba el modelo antes de enviar el pedido. Puedes elegir un proveedor habilitado con URL compatible, clave y modelo. Se usará también para el agente nuevo. Si el predeterminado devuelve HTTP 410, elige otro y reenvía el pedido.", "Check the model before sending a request. You can select an enabled provider with a compatible endpoint, key and model. The new agent will use it too. If the default returns HTTP 410, select another provider and resend."],
      ["Pulsa un ejemplo para enviarlo o describe el resultado: «Resume la ocupación de mis talleres y devuelve una fila por taller. No envíes correos». Para dictar usa HTTPS, permite el micrófono, detén la grabación y revisa el texto antes de enviarlo. Leer en voz alta reproduce la próxima respuesta si hay síntesis disponible.", "Select an example to send it, or describe your goal: “Summarize attendance and return one row per workshop. Do not send email.” For dictation use HTTPS, allow microphone access, stop recording and check the transcript before sending. Read aloud plays the next reply if synthesis is available."],
      ["Puedes pedir cambios o editar el borrador. La pestaña conserva el trabajo al recargar. Tras 30 minutos de inactividad o un reinicio, envía otro mensaje para retomar el borrador. Nueva sesión descarta el trabajo actual.", "Request changes or edit the draft. Reloading this tab preserves work. After 30 minutes of inactivity or a server restart, send a new message to resume from the draft. New session discards the current work."],
    ],
    image: ["builder", "Elige un ejemplo o describe tu propio flujo.", "Choose an example or describe your workflow."],
    size: [1440, 1100],
    video: "builder",
  },
  {
    id: "builder-draft",
    admin: true,
    path: "/v2/builder",
    title: ["Del borrador al agente", "From draft to agent"],
    steps: [
      ["Comprueba nombre, descripción e instrucciones. Selecciona Hermes o Pi, perfil, política y nodo en línea. El punto de partida es standard con la lista de instalación. Si cambias el proveedor, envía una revisión antes de crear.", "Check the name, description and instructions. Select Hermes or Pi, profile, policy and an online node. Start with standard and the installation list. After switching providers, send a revision before creating."],
      ["Desmarca los conectores que no necesites y copia las instrucciones de los pendientes. Instala los paquetes en Configuración → Integraciones. Las credenciales y los campos obligatorios se completan en el agente. Los canales y las programaciones se configuran por separado.", "Clear unnecessary connectors and copy setup instructions for pending ones. Install packages in Settings → Integrations. Supply credentials and required fields on the agent. Configure messaging channels and schedules separately."],
      ["Pulsa Crear agente y comprueba el estado en la ficha. Si el nombre ya existe, corrígelo y reintenta. Prueba el modelo y una tarea de ejemplo antes de habilitar comunicaciones externas.", "Select Create agent and check status on its page. If the name exists, correct it and retry. Test the model and a sample task before enabling external messaging."],
    ],
    image: ["builder-draft", "Borrador editable de un asistente administrativo con sus conectores.", "Editable office assistant draft and its connectors."],
    size: [1440, 1100],
  },
  {
    id: "agent-detail",
    path: "/v2/agents",
    title: ["Conversación y archivos", "Conversation and files"],
    steps: [
      ["Selecciona un agente e inícialo. En Conversación escribe: «Tenemos 12 inscritos y 16 plazas. ¿Qué porcentaje está ocupado y cuántas plazas quedan?». Comprueba que responda 75 % y 4 plazas.", "Open an agent and start it. In Conversation, ask: “We have 12 registrations and 16 seats. What is the occupancy rate and how many seats are left?” Verify 75% and 4 seats."],
      ["Con Hermes, elige Adjuntar, arrastra archivos o pega una captura. Puedes enviar hasta 20 archivos de 100 MB cada uno. Sin texto, el agente recibe una solicitud de resumen o de respuesta al audio. La lectura depende de sus herramientas y del modelo.", "With Hermes, select Attach, drop files or paste a screenshot. Send up to 20 files of 100 MB each. With no text, the agent is asked to summarize the files or respond to the audio. Analysis depends on its tools and model."],
      ["En HTTPS o localhost, elige Grabar audio, permite el micrófono, detén y escucha la nota antes de enviarla. Para transcribir (hasta 25 MB) y escuchar respuestas, configura Voz local o Edge en Integraciones del agente. Con voz local instala primero la voz de Piper.", "On HTTPS or localhost, select Record audio, allow microphone access, stop and play back the note before sending. For transcription (up to 25 MB) and spoken replies, configure Local or Edge voice in the agent’s Integrations. For local speech, install the Piper voice first."],
      ["En Archivos compartidos puedes buscar, ampliar imágenes, abrir vistas parciales de PDF, Word, Excel, PowerPoint y CSV, descargar o reutilizar un archivo. Eliminar quita el archivo de todos los mensajes que lo usan; no borra los textos. Workspace y Skills muestran el espacio del agente y sus habilidades según tus permisos.", "In Shared files, search, enlarge images, preview excerpts of PDF, Word, Excel, PowerPoint and CSV files, download or reuse a file. Deleting removes it from all messages using it, keeping their text. Workspace and Skills show agent files and capabilities according to your permissions."],
      ["Consulta Ledger y Actividad para investigar errores. El perfil standard restringe la terminal y los procesos; que aparezca la pestaña Terminal no concede acceso. Antes de detener o archivar, comprueba la cola, las programaciones y los canales.", "Use Ledger and Activity to investigate errors. The standard profile restricts terminal and process use; a visible Terminal tab does not grant access. Check queued work, schedules and channels before stopping or archiving."],
    ],
    image: ["agent-detail", "Ejemplo resuelto en Conversación: quedan cuatro plazas.", "A worked conversation example: four seats remain."],
  },
  {
    id: "diagnostics",
    path: "/v2/agents",
    title: ["Diagnóstico y prueba de modelo", "Diagnostics and model test"],
    steps: [
      ["En Diagnóstico revisa nodo, motor, credencial, modelo y red. Una clave configurada indica que existe. Pulsa Probar modelo y comprueba que la prueba termine con MODEL_OK para esa configuración.", "In Diagnostics, check node, engine, credential, model and network. A configured key means the key exists. Select Test model and check for MODEL_OK with that configuration."],
      ["Si cambias el modelo, proveedor, clave o destino, repite la prueba. Con HTTP 410, confirma que el proveedor aún ofrece ese modelo. Con un error de red, consulta los dominios efectivos en Permisos.", "Test again after changing model, provider, key or endpoint. For HTTP 410, check that the provider still offers that model. For network errors, inspect effective domains under Permissions."],
      ["Compara herramientas configuradas para la próxima ejecución con llamadas de las últimas 20 finalizadas. Una llamada registrada no garantiza éxito: abre su resultado y revisa el efecto esperado.", "Compare tools configured for the next run with calls observed in the last 20 finished runs. A recorded call does not prove success: inspect its result and verify the expected effect."],
    ],
    image: ["diagnostics", "Una ejecución previa y una prueba del modelo son evidencias distintas.", "A previous run and a model test provide different evidence."],
  },
  {
    id: "map",
    path: "/v2/map",
    title: ["Mapa: organizar la jerarquía", "Map: organize the hierarchy"],
    steps: [
      ["Abre Mapa → Jerarquía o la pestaña Relaciones de un agente. La flecha sale del supervisor y apunta al agente a su cargo. El panel muestra solo relaciones visibles para tu cuenta.", "Open Map → Hierarchy or an agent’s Relationships tab. The arrow points from supervisor to reporting agent. The panel shows only relationships visible to your account."],
      ["Busca por nombre y filtra por equipo, motor, estado o canal. Arrastra tarjetas para guardar tu distribución en este navegador. Ajustar encuadra la vista; Reordenar recupera la distribución automática. Usa Pantalla completa para ampliar.", "Search by name and filter by team, engine, status or channel. Drag cards to save your layout in this browser. Fit frames the view; Reset layout restores automatic placement. Use Full screen for more room."],
      ["Para cambiar el supervisor real como administrador, activa Editar jerarquía, selecciona el agente y elige el supervisor o arrastra la tarjeta sobre él. Revisa y pulsa Guardar supervisor. No se admiten ciclos.", "To change reporting lines as an admin, enable Edit hierarchy, select an agent and choose its supervisor or drag the card onto it. Review and select Save supervisor. Cycles are rejected."],
      ["El cambio afecta a la delegación y reinicia los canales de mensajería activos de ese agente. Busca una ventana sin trabajo y comprueba después la flecha y los canales.", "Saving changes delegation and restarts that agent’s active messaging channels. Choose an idle period and verify the arrow and channels afterwards."],
    ],
    image: ["hierarchy", "Coordinación supervisa a Análisis y Redacción. Revisión depende de Redacción.", "Coordinación supervises Análisis and Redacción. Revisión reports to Redacción."],
    video: "hierarchy",
  },
  {
    id: "traffic",
    path: "/v2/map?view=communication",
    title: ["Mapa: seguir una delegación", "Map: trace a delegation"],
    steps: [
      ["Comunicación agrupa hasta 300 mensajes recientes visibles por pareja y sentido. Las líneas azules incluyen delegaciones. Una relación configurada puede no tener tráfico reciente.", "Communication groups up to 300 recent visible messages by pair and direction. Blue lines include delegations. A configured relationship may have no recent traffic."],
      ["Selecciona el emisor. Sigue la relación de salida al destinatario y busca un resultado en sentido inverso. Los contadores distinguen avisos directos, delegaciones, resultados y difusiones.", "Select the sender. Follow the outbound relationship to the recipient and look for a result in the reverse direction. Counts distinguish direct messages, delegations, results and broadcasts."],
      ["Para comprobar qué ocurrió, filtra Comms por destinatario, abre la ejecución de la delegación y compara la respuesta con la instrucción.", "To verify the outcome, filter Comms by recipient, open the delegated run and compare its response with the prompt."],
    ],
    image: ["traffic", "El panel de Coordinación muestra delegaciones salientes y resultados recibidos.", "The Coordinación panel shows outbound delegations and incoming results."],
    video: "traffic",
  },
  {
    id: "comms",
    path: "/v2/comms",
    title: ["Enviar un aviso o delegar", "Send a message or delegate"],
    steps: [
      ["Elige emisor y destino. Directo registra un aviso sin iniciar trabajo ni confirmar lectura. Broadcast distribuye el mensaje a un equipo por etiqueta.", "Choose a sender and recipient. Direct records a message without starting work or confirming that it was read. Broadcast addresses a team by tag."],
      ["Para encargar trabajo, elige Delegar, selecciona un destino permitido y especifica qué debe devolver. Comprueba en el historial el pedido delegate y la respuesta delegate_result cuando esté disponible.", "To request work, select Delegate, choose an eligible recipient and specify the expected result. Check the history for the delegate request and the delegate_result response when available."],
    ],
    image: ["comms", "Historial de mensajes con enlaces a las ejecuciones asociadas.", "Message history with links to related runs."],
  },
  {
    id: "board",
    path: "/v2/board",
    title: ["Tablero: crear trabajo compartido", "Board: create shared work"],
    steps: [
      ["Crea un canal de prueba y añade personas y agentes desde Gestionar miembros. Inicia un agente del canal y verifica que tenga las herramientas del tablero. Si las acabas de habilitar y no aparecen, espera a que quede libre y vuelve a sincronizarlo.", "Create a test channel and add people and agents in Manage members. Start a member agent and check its board tools. If newly enabled tools are missing, wait for the agent to become idle and resync it."],
      ["En un canal vacío crea #1 «Preparar el taller». Pide una propuesta de 30 minutos. Crea #2 «Elegir el horario» con 1 en Depende de. Pide que bloquee si falta el horario y que entregue la propuesta con la hora elegida.", "In an empty channel create #1 “Plan the workshop”. Request a 30-minute outline. Create #2 “Choose a time” with 1 in Depends on. Ask it to block if the time is missing, then return the outline with the chosen time."],
      ["Crea #3 «Redactar la invitación» con dependencia 2. Usa los números reales de tu canal, separados por comas si hay varios. La prioridad 0 es urgente. El asignador necesita requisitos terminados y un agente disponible.", "Create #3 “Draft the invitation” with dependency 2. Use your channel’s actual numbers, comma-separated for multiple prerequisites. Priority 0 is urgent. Assignment needs completed prerequisites and an available agent."],
      ["Abre el hilo para revisar pedido, avances, intentos y resultado. Una ejecución terminada no sustituye la entrega en el tablero. Tras un fallo, corrige la causa y usa Volver a la lista si corresponde.", "Open the thread to review the request, updates, attempts and result. A finished run is distinct from a board submission. After a failure, fix the cause and requeue if appropriate."],
    ],
    image: ["board", "La tarea 2 espera una decisión humana. La tarea 3 necesita su resultado.", "Task 2 needs a human decision. Task 3 depends on its result."],
    size: [1440, 1610],
  },
  {
    id: "dependencies",
    path: "/v2/map?view=dependencies",
    title: ["Resolver un bloqueo", "Resolve a blocked task"],
    steps: [
      ["Abre el mapa del tablero o Mapa → Dependencias. Filtra por canal. Se muestran hasta 200 tareas, primero las abiertas. Una línea discontinua indica un requisito pendiente; la flecha va del requisito a la tarea dependiente.", "Open the board map or Map → Dependencies. Filter by channel. Up to 200 tasks appear, open ones first. A dashed line marks an unmet prerequisite; the arrow points from the prerequisite to the dependent task."],
      ["Lista significa que puede asignarse; En espera indica que falta un requisito. Bloqueada necesita intervención. En el ejemplo abre #2, lee el motivo y pulsa Abrir en el tablero.", "Ready means eligible for assignment; Waiting means a prerequisite is missing. Blocked needs intervention. In the example select #2, read the reason and choose Open on board."],
      ["Escribe «Por la mañana, a las 10:00», pulsa Comentar y comprueba el hilo. Después pulsa Desbloquear. Cuando #2 entregue el horario, comprueba que #3 continúe y abre la invitación. El video acorta los tiempos de espera.", "Enter “In the morning, at 10:00”, post the comment and verify the thread. Then select Unblock. Once #2 submits the time, verify #3 continues and open the invitation. The video shortens processing waits."],
    ],
    image: ["dependencies", "El enlace discontinuo conecta el horario pendiente con la invitación.", "The dashed edge connects the pending time decision to the invitation."],
    video: "board",
  },
  {
    id: "tasks",
    path: "/v2/tasks",
    title: ["Ejecuciones y resultados", "Runs and results"],
    steps: [
      ["Elige agente, escribe una instrucción y despacha. Si está detenido, decide si iniciarlo o dejar el trabajo en cola. Filtra por agente y abre la ejecución para consultar origen, instrucción, fechas y archivos.", "Select an agent, enter a prompt and dispatch. For a stopped agent, choose whether to start it or leave work queued. Filter by agent and open a run to inspect origin, prompt, timestamps and files."],
      ["Distingue la columna de organización del estado de ejecución. Mover una tarjeta no acredita un resultado. Si es parcial, revisa el motivo de fin y las herramientas antes de repetir el pedido.", "Distinguish the organizational column from execution status. Moving a card does not prove completion. For partial results, review the end reason and tool calls before repeating work."],
      ["Usa Actividad para reconstruir el recorrido. Cancelar una ejecución no revierte operaciones ya realizadas. Comprueba el destino antes de reenviar un mensaje o repetir una operación externa.", "Use Activity to trace the run. Cancelling does not undo completed operations. Check the destination before resending a message or repeating an external action."],
    ],
    image: ["runs", "El detalle reúne instrucción, estado, respuesta y enlaces de seguimiento.", "Run details bring together the prompt, status, response and trace links."],
  },
  {
    id: "schedules",
    path: "/v2/schedules",
    title: ["Programaciones y zona horaria", "Schedules and time zones"],
    steps: [
      ["Elige agente, nombre, expresión cron y zona. Por ejemplo, 0 17 * * 5 en America/Santiago significa cada viernes a las 17:00 locales. Revisa las próximas tres ejecuciones, especialmente al cambiar la hora.", "Select agent, name, cron expression and time zone. For example, 0 17 * * 5 in America/Santiago means Fridays at 17:00 local time. Preview the next three occurrences, especially across daylight saving changes."],
      ["Escribe el pedido y el formato de salida por separado. Guarda y revisa el estado de aprobación. Ejecutar ahora inicia trabajo real; úsalo una sola vez para verificar el resultado.", "Enter the prompt and output format separately. Save and check approval status. Run now starts real work; use it once to verify the output."],
      ["En Destino e historial compara los disparos con sus ejecuciones y avisos. Pausa la programación para detener futuros disparos y revisa por separado las ejecuciones ya iniciadas.", "Under Destination and history, compare triggers with their runs and notifications. Pause to stop future triggers and check runs already started separately."],
    ],
    image: ["schedules", "Ejemplo semanal con zona horaria explícita y una programación pausada.", "A weekly example with an explicit time zone and a paused schedule."],
  },
  {
    id: "approvals",
    path: "/v2/approvals",
    title: ["Aprobar o conciliar", "Approve or reconcile"],
    steps: [
      ["Comprueba agente, acción, destinatarios, contenido y caducidad. Aprueba o rechaza la propuesta visible. Si cambió, vuelve a abrirla y revisa la versión nueva.", "Check the agent, action, recipients, content and expiry. Approve or reject the visible proposal. If it changed, reopen it and review the new version."],
      ["En una programación pendiente revisa la versión, cron, zona, pedido y formato antes de aprobar y activar. Los cambios posteriores pueden requerir otra aprobación.", "For a pending schedule, check version, cron, time zone, prompt and format before approving and enabling it. Later changes may require another approval."],
      ["Si el resultado es incierto, usa Revisar enviados cuando esté disponible o comprueba directamente el destino. Confirma si se aplicó solo después de verificarlo para evitar duplicados.", "If the outcome is uncertain, use Check sent mail where available or verify the destination directly. Mark an action applied or not applied only after checking, to avoid duplicates."],
    ],
  },
  {
    id: "deliveries",
    path: "/v2/agents",
    title: ["Seguir la entrega de avisos", "Track notification delivery"],
    steps: [
      ["En la ficha del agente abre Entregas o consulta los avisos de una ejecución. Revisa el destino registrado al crear el aviso, los eventos ordenados por hora y el último error.", "Open Deliveries on the agent or inspect notifications on a run. Check the destination recorded at creation, the timeline of events and the latest error."],
      ["Recogido (ack) solo confirma que el conector tomó el aviso. Enviado no demuestra recepción. Busca el acuse de entrega o lectura si el canal lo admite. Repetir un mismo evento no crea otra entrega.", "Picked up (ack) confirms only that the connector collected the notification. Sent does not establish receipt. Look for delivery or read receipts if supported. Replaying the same event does not create another delivery."],
    ],
    image: ["deliveries", "Sin avisos registrados, no hay evidencia de entrega para este agente.", "With no notifications recorded, there is no delivery evidence for this agent."],
  },
  {
    id: "activity",
    path: "/v2/audit",
    title: ["Actividad y auditoría", "Activity and audit"],
    steps: [
      ["Filtra por agente o busca un evento. Desde una ejecución, abre Actividad para ver solo sus eventos; quita el filtro para comparar con el resto del periodo.", "Filter by agent or search for an event. From a run, open Activity to limit events to that run; clear the filter to compare with surrounding activity."],
      ["Un pedido puede generar varios intentos y muchos eventos de telemetría. Identifica la ejecución antes de contar fallos. Los administradores pueden abrir la auditoría administrativa para consultar cambios de configuración.", "One request can produce several attempts and many telemetry events. Identify the run before counting failures. Administrators can open the administrative audit for configuration changes."],
    ],
    image: ["audit", "Una ejecución genera eventos de inicio, herramientas, salida y fin.", "A run produces start, tool, output and completion events."],
  },
  {
    id: "permissions-layers",
    path: "/v2/agents",
    title: ["Permisos efectivos y simulación", "Effective permissions and simulation"],
    steps: [
      ["Abre Agentes → agente → Permisos. Revisa perfil, políticas asignadas y red efectiva. Sin una política que indique otra cosa, las tareas usan la lista de la instalación, también con perfiles técnicos.", "Open Agents → agent → Permissions. Inspect profile, assigned policies and effective network. Unless a policy overrides it, tasks use the installation list, including technical profiles."],
      ["En Probar permiso elige network y escribe example.org, sin protocolo ni ruta. Para una operación de archivo elige la herramienta correcta e indica su ruta. La simulación evalúa la política sin ejecutar la acción ni contactar al destino.", "Under Test permission, select network and enter example.org without a scheme or path. For file operations, choose the appropriate tool and enter the path. Simulation evaluates policy without performing the operation or contacting the destination."],
      ["Comprueba también si el motor carga la herramienta. Un permiso favorable no instala herramientas ni acredita conectividad. Repite la simulación tras editar. Si una acción exige aprobación y no hay canal para obtenerla, queda bloqueada.", "Also check whether the engine loads the tool. An allow decision does not install tools or prove connectivity. Simulate again after editing. Actions requiring approval are blocked if no approval channel is available."],
    ],
    image: ["permissions", "Ejemplo de un dominio que la lista efectiva no autoriza.", "A sample domain denied by the effective list."],
    size: [1440, 1240],
  },
  {
    id: "policies",
    admin: true,
    path: "/v2/settings?tab=permissionPolicies",
    title: ["Crear y asignar políticas", "Create and assign policies"],
    steps: [
      ["En Configuración → Políticas de permisos crea una política o revisa una existente. Define herramientas, rutas, comandos y aprobaciones según el motor. Revisa el impacto en los agentes vinculados antes de editar una política compartida.", "Under Settings → Permission policies, create a policy or review an existing one. Define tools, paths, commands and approvals for the engine. Review affected agents before editing a shared policy."],
      ["Conserva la herencia de red, abre el acceso a la web pública con excepciones o cierra la red a dominios permitidos. Una red abierta sigue excluyendo destinos privados. Una denegación prevalece sobre un permiso.", "Inherit network settings, open access to the public web with exceptions, or restrict the network to allowed domains. Open mode still excludes private destinations. Denials take precedence over allows."],
      ["Asigna la política en el agente. Si hay varias redes cerradas, solo queda la cobertura común: .example.org y api.example.org coinciden en api.example.org. Comprueba red, modelo y herramientas. Si hace falta, restaura una versión anterior y verifica de nuevo.", "Assign the policy on the agent. Multiple closed lists retain only shared coverage: .example.org and api.example.org intersect at api.example.org. Check network, model and tools. If needed, restore a previous policy version and verify again."],
    ],
    image: ["policies", "El catálogo muestra reglas y modo de red por política.", "The catalog lists rules and network mode per policy."],
  },
  {
    id: "network",
    admin: true,
    path: "/v2/settings?tab=egress",
    title: ["Salida de red de la instalación", "Installation network egress"],
    steps: [
      ["En Salida de red distingue los dominios del despliegue de los añadidos en V2. Para permitir solo un host usa api.example.org; para incluir subdominios usa .example.org. No incluyas protocolo, puerto ni ruta.", "Network egress separates deployment entries from additions made in V2. Use api.example.org for one host or .example.org to include subdomains. Omit the protocol, port and path."],
      ["Guarda y comprueba que la revisión del proxy coincida con la guardada. Si hay discrepancia, revisa la sincronización antes de reintentar. Editar el proveedor no amplía la lista de instalación.", "Save and verify that the proxy revision matches the saved revision. If they differ, check synchronization before retrying. Editing a provider does not expand the installation list."],
      ["Verifica en Permisos los destinos del modelo principal y del respaldo. La política del agente afecta sus tareas; los gateways usan la lista de instalación. Las integraciones del servidor y los dispositivos tienen su propia red.", "Check primary and fallback model hosts in Permissions. Agent policy governs tasks; gateways use the installation list. Server integrations and enrolled devices have their own network paths."],
    ],
    image: ["network", "La comparación de revisiones permite comprobar la sincronización del proxy.", "Compare revisions to check proxy synchronization."],
  },
  {
    id: "desktop",
    path: "/v2/agents",
    title: ["Dispositivos y Hermes Desktop", "Devices and Hermes Desktop"],
    steps: [
      ["Distingue la conexión remota al agente del servidor de un perfil local que usa archivos y herramientas del equipo. Antes de enrolar un dispositivo asigna y prueba una política de permisos.", "Distinguish a remote connection to a server agent from a local profile using files and tools on the device. Assign and test a permission policy before enrolling."],
      ["En Dispositivos indica un nombre, pulsa Enrolar y ejecuta en el equipo de destino las instrucciones mostradas para descargar el cliente, activarlo e instalar el perfil. Mantén privado el token de activación.", "In Devices, enter a name and select Enroll. On the target machine, follow the displayed commands to download the client, activate it and install the profile. Keep the activation token private."],
      ["Los nuevos dispositivos usan fail-closed: sin el servicio de permisos se bloquean las herramientas. Si figura un modo antiguo, actualiza y sincroniza el cliente, reinícialo y comprueba el bloqueo sin conexión. Revoca los equipos retirados.", "New devices use fail-closed: tools are blocked if the permission service is unavailable. For a legacy mode, update and sync the client, restart it and verify offline blocking. Revoke retired devices."],
    ],
    image: ["devices", "Antes de activar un equipo, comprueba si falta una política.", "Check for missing policies before activating a device."],
  },
  {
    id: "users",
    admin: true,
    path: "/v2/users",
    title: ["Usuarios, roles y canales", "Users, roles and channels"],
    steps: [
      ["Crea una cuenta, elige su rol y asigna los agentes necesarios. Abre Perfil y canales para revisar sus identidades de mensajería. El rol de administrador permite modificar la instancia.", "Create an account, choose its role and assign the required agents. Open Profile and channels to check messaging identities. The admin role grants instance management."],
      ["Gestiona por separado la pertenencia a canales del tablero. Comprueba con una segunda sesión qué agentes, relaciones y tareas ve el usuario. Desactiva la cuenta cuando deje de necesitar acceso.", "Manage board membership separately. Use a second session to verify the agents, relationships and tasks the user can see. Deactivate the account when access is no longer needed."],
    ],
    image: ["users", "El usuario de ejemplo tiene acceso a dos agentes.", "The example user has two assigned agents."],
  },
  {
    id: "install",
    admin: true,
    title: ["Instalación y primer inicio", "Installation and first start"],
    steps: [
      ["En un servidor nuevo sigue el README del repositorio. El instalador de Docker descarga la rama main, estima recursos y genera las credenciales iniciales. Guarda el archivo .env y las claves fuera del repositorio.", "On a fresh host, follow the repository README. The Docker installer downloads main, estimates resources and generates bootstrap credentials. Keep a protected copy of .env and keys outside the repository."],
      ["Comprueba los servicios con docker compose ps. La interfaz usa el puerto 3420 por defecto y reenvía API y WebSocket. Para acceso remoto configura HTTPS y el origen público. Cambia la contraseña inicial desde Mi cuenta.", "Check services with docker compose ps. The UI defaults to port 3420 and proxies API and WebSocket requests. For remote access configure HTTPS and the public origin. Change the bootstrap password in My account."],
      ["Verifica un nodo en línea, configura un proveedor y prueba un único agente antes de importar datos o conectar canales.", "Verify an online node, configure a provider and test one agent before importing data or connecting channels."],
    ],
  },
  {
    id: "nodes",
    admin: true,
    path: "/v2/nodes",
    title: ["Nodos y capacidad", "Nodes and capacity"],
    steps: [
      ["Comprueba que el nodo esté en línea y tenga capacidad disponible. Revisa Configuración → Recursos antes de aumentar la concurrencia. Un agente iniciado puede seguir esperando un turno de ejecución.", "Check that the node is online and has available capacity. Review Settings → Resources before increasing concurrency. A running agent may still be waiting for an execution slot."],
      ["Si hay cola sin progreso, contrasta el estado del nodo, los agentes activos y los intentos recientes. Comprueba el servicio de ejecución antes de volver a despachar.", "If queued work stalls, compare node status, active agents and recent attempts. Check the runtime service before dispatching again."],
    ],
    image: ["nodes", "Estado y capacidad del nodo de ejemplo.", "Sample node status and capacity."],
  },
  {
    id: "settings",
    admin: true,
    path: "/v2/settings?tab=general",
    title: ["Configuración de la instancia", "Instance settings"],
    steps: [
      ["General controla nombre, identidad visual, idioma y tema predeterminados. Comprueba la portada en una ventana privada y las preferencias de un usuario existente por separado.", "General controls the name, branding, default language and theme. Check the sign-in page in a private window and existing user preferences separately."],
      ["Revisa Runtime y Recursos para los valores comunes. En Plantillas guarda configuraciones reutilizables; al desplegar una, elige un nodo real y vuelve a comprobar las referencias a credenciales y modelo.", "Review Runtime and Resources for shared defaults. Store reusable configurations under Templates; when deploying one, select a real node and verify credential references and model."],
    ],
    image: ["settings", "Identidad predeterminada y recursos visuales.", "Default identity and branding assets."],
  },
  {
    id: "authentication",
    admin: true,
    path: "/v2/settings?tab=authentication",
    title: ["Inicio corporativo, correo y MFA", "Enterprise login, email and MFA"],
    steps: [
      ["En Autenticación configura el proveedor OIDC. En Google Workspace o Microsoft Entra registra una aplicación web con la dirección HTTPS de la instancia seguida de /api/auth/oidc/callback. El dominio y la ruta deben coincidir exactamente.", "Configure the OIDC provider in Authentication. In Google Workspace or Microsoft Entra, register a web application using the HTTPS origin followed by /api/auth/oidc/callback. Host and path must match exactly."],
      ["Completa el identificador, secreto y emisor o tenant según el proveedor. Revisa qué usuarios pueden entrar y verifica en otra ventana que el retorno crea la sesión correcta antes de limitar el acceso local.", "Enter client ID, secret and issuer or tenant as required. Review eligible users and test the callback in a separate window before restricting local access."],
      ["Configura Email, comprueba el remitente y prueba la entrega a un buzón de control. Verifica el correo de cada usuario antes de exigir MFA por correo y ensaya la recuperación con una cuenta local de prueba.", "Configure Email, verify the sender and test delivery to a controlled inbox. Check user addresses before requiring email MFA and rehearse recovery with a test local account."],
    ],
  },
  {
    id: "providers-runtime",
    admin: true,
    path: "/v2/settings?tab=providers",
    title: ["Proveedores, modelos y secretos", "Providers, models and secrets"],
    steps: [
      ["Registra la credencial en Secretos. En Proveedores elige el preset exacto: varios pueden compartir motor, pero usar modelos, direcciones y credenciales distintos. Guarda y vuelve a abrir para comprobar el valor.", "Store credentials in Secrets. Under Providers, choose the exact preset: multiple presets can share an engine while using different models, endpoints and credentials. Save and reopen to verify."],
      ["Para una API compatible con OpenAI indica la URL base que publica el proveedor, incluida la ruta de versión si corresponde, el ID del modelo y la referencia al secreto. Para Bedrock revisa región, modelo y credenciales de AWS.", "For an OpenAI-compatible API, enter the published base URL, including any version path, model ID and secret reference. For Bedrock, check region, model and AWS credentials."],
      ["Asigna el preset al agente. Comprueba dominios en Permisos y ejecuta Probar modelo en Diagnóstico. Al rotar credenciales, verifica los agentes asociados antes de retirar la anterior.", "Assign the preset to the agent. Check domains in Permissions and run Test model in Diagnostics. When rotating credentials, verify dependent agents before retiring the previous key."],
    ],
  },
  {
    id: "hermes-versions",
    admin: true,
    path: "/v2/settings?tab=hermesVersions",
    title: ["Versiones de Hermes", "Hermes versions"],
    steps: [
      ["Actualiza las etiquetas de origen, comprueba versión y etiqueta, añade la entrada al catálogo e instala. Una entrada en el catálogo todavía no implica una instalación utilizable.", "Refresh upstream tags, check the version and tag, add the entry to the catalog and install it. A catalog entry alone is not a usable installation."],
      ["Fija la versión en un agente de prueba con Config. Comprueba modelo, herramientas y canales antes de cambiar la predeterminada. Los agentes fijados conservan su versión; los demás heredan. Para revertir, selecciona la versión previa instalada.", "Pin the version on a test agent in Config. Verify model, tools and channels before switching the default. Pinned agents retain their selection; others inherit. To roll back, select the previous installed version."],
    ],
  },
  {
    id: "integration-setup",
    path: "/v2/agents",
    title: ["Integraciones, voz y Microsoft 365", "Integrations, voice and Microsoft 365"],
    steps: [
      ["Un administrador instala el paquete en Configuración → Integraciones. En Agente → Integraciones completa los campos y referencias a secretos, activa y comprueba la instalación. Prueba después una operación pequeña con el agente.", "An admin installs the package under Settings → Integrations. On the agent’s Integrations tab, fill in fields and secret references, enable it and check installation. Then test a small operation with the agent."],
      ["Para voz selecciona el servicio de síntesis y configura idioma, voz y transcripción. Comprueba dependencias y genera una muestra corta. Edge TTS usa red; la opción local necesita el modelo de voz instalado.", "For voice, select a speech engine and configure language, voice and transcription. Check dependencies and generate a short sample. Edge TTS needs network access; the local option requires an installed voice model."],
      ["Para Microsoft 365 revisa primero la aplicación y permisos de Graph. Distingue las credenciales de aplicación del consentimiento de una cuenta personal. Habilita solo los ámbitos que el agente necesita y confirma el buzón de destino.", "For Microsoft 365, review the app registration and Graph permissions. Distinguish application credentials from individual user consent. Enable only the agent’s required scopes and verify the target mailbox."],
    ],
    image: ["integrations", "La configuración de voz se aplica por agente.", "Voice configuration is agent-specific."],
  },
  {
    id: "integration-factory",
    admin: true,
    path: "/v2/settings?tab=factory",
    title: ["Publicar una integración", "Publish an integration"],
    steps: [
      ["En Factory crea el borrador desde una plantilla. Define los campos de configuración, edita los archivos y guarda cada cambio. Mantén las credenciales en Secretos.", "In Factory, create a draft from a template. Define configuration fields, edit the files and save each change. Keep credentials in Secrets."],
      ["Valida el borrador, corrige los errores y publica. Revisa el catálogo, habilita la integración en un agente de prueba y verifica la operación antes de extender el uso.", "Validate the draft, correct errors and publish. Check the catalog, enable the integration on a test agent and verify its operation before wider use."],
    ],
  },
  {
    id: "external-access",
    admin: true,
    path: "/v2/settings?tab=externalAccess",
    title: ["Acceso externo y chat público", "External access and public chat"],
    steps: [
      ["En Acceso externo crea una credencial MCP con nombre, caducidad y agentes explícitos. Elige los permisos necesarios: agents:list, agents:invoke o tasks:read. Copia el token al crearlo y configura el cliente con la URL HTTPS de la instancia seguida de /mcp.", "In External access, create an MCP credential with a name, expiry and explicit agents. Choose the required scopes: agents:list, agents:invoke or tasks:read. Copy the token at creation and point the client to the HTTPS origin followed by /mcp."],
      ["Verifica los agentes visibles con list_agents. Para trabajo asíncrono invoca invoke_agent con wait_seconds en 0 y consulta el task_id con get_agent_task. Revoca la credencial cuando cese el acceso.", "Verify visible agents with list_agents. For asynchronous work call invoke_agent with wait_seconds set to 0 and query the task_id with get_agent_task. Revoke the credential when access ends."],
      ["Chat público usa claves independientes. Revisa los agentes permitidos y el destino de avisos; prueba una conversación de ejemplo y comprueba Entregas antes de habilitarla para usuarios.", "Public chat uses separate keys. Check allowed agents and notification destination, test a sample conversation and inspect Deliveries before opening access."],
    ],
  },
  {
    id: "telegram",
    path: "/v2/agents",
    title: ["Canales y Telegram", "Channels and Telegram"],
    steps: [
      ["Canales conecta mensajería externa a un agente. Es distinto de un canal de trabajo en Tablero. En Configuración → Secretos guarda el token del bot de Telegram creado con BotFather.", "Channels connects external messaging to an agent. It is separate from a shared board channel. In Settings → Secrets, store the Telegram bot token issued by BotFather."],
      ["En la ficha abre Canales → Telegram, selecciona el secreto y configura identidades permitidas y chat de destino. Guarda, activa el gateway y envía un mensaje desde una cuenta autorizada. Evita dos procesos de polling para el mismo bot.", "Open Channels → Telegram on the agent, select the secret and configure allowed identities and target chat. Save, enable the gateway and send a message from an authorized account. Avoid two polling processes for the same bot."],
      ["Contrasta entrada y salida en Actividad. Si el canal es SixAgentic, revisa también el vínculo de usuario y los eventos de Entregas.", "Compare inbound and outbound events in Activity. For the SixAgentic channel, also check the user identity link and delivery events."],
    ],
    image: ["channels", "Cada plataforma tiene su propio estado y configuración.", "Each platform has its own status and settings."],
  },
  {
    id: "whatsapp",
    title: ["WhatsApp vinculado", "Linked WhatsApp"],
    steps: [
      ["En Canales → WhatsApp elige el modo, configura los remitentes permitidos, guarda e inicia el gateway. Para vincular, escanea el QR desde Dispositivos vinculados del teléfono.", "Under Channels → WhatsApp, select the mode, set allowed senders, save and start the gateway. Pair by scanning the QR code from Linked devices on the phone."],
      ["Prueba entrada y respuesta. Si la sesión caduca, revisa primero el estado del puente y vuelve a vincular si lo solicita. Usa una sola sesión activa para la misma identidad.", "Test inbound and outbound messages. If the session expires, check bridge status first and pair again if prompted. Use a single active session for the same identity."],
    ],
  },
  {
    id: "kapso-whatsapp",
    title: ["WhatsApp mediante Kapso", "WhatsApp through Kapso"],
    steps: [
      ["Conecta el número en Kapso, guarda la clave de API en Secretos y registra la URL HTTPS de la instancia con /webhooks/kapso-whatsapp. Suscríbete a whatsapp.message.received y conserva el secreto de firma.", "Connect the number in Kapso, store the API key in Secrets and register the HTTPS instance URL with /webhooks/kapso-whatsapp. Subscribe to whatsapp.message.received and retain the signing secret."],
      ["En Canales → Kapso selecciona la credencial, el identificador del número de Meta y el secreto del webhook. Guarda y verifica un mensaje real y sus estados de entrega.", "Under Channels → Kapso select the credential, Meta phone number ID and webhook secret. Save and verify a real message and delivery statuses."],
    ],
  },
  {
    id: "microsoft-teams",
    title: ["Microsoft Teams", "Microsoft Teams"],
    steps: [
      ["Prepara una aplicación en Microsoft Entra y el bot de Teams. Configura el endpoint HTTPS del servicio del bot para /api/messages. Comprueba que el proxy llega al servicio correcto y que el motor instalado admite el plugin.", "Prepare an app in Microsoft Entra and a Teams bot. Configure the bot service’s HTTPS endpoint for /api/messages. Verify proxy routing to that service and plugin support in the installed runtime."],
      ["Guarda el secreto de aplicación, selecciona Teams en Canales y completa App ID y tenant. Habilita el canal y prueba un mensaje directo y una mención en un grupo autorizado.", "Store the application secret, select Teams under Channels and enter the app ID and tenant. Enable the channel and test a direct message and a mention in an authorized group."],
    ],
  },
  {
    id: "google-chat",
    title: ["Google Chat", "Google Chat"],
    steps: [
      ["Activa Google Chat API en el proyecto, crea la cuenta de servicio y registra /webhooks/google-chat con el dominio HTTPS de la instancia como destino de eventos.", "Enable Google Chat API in the project, create the service account and register /webhooks/google-chat on the instance’s HTTPS origin as the event destination."],
      ["Guarda el JSON de la cuenta como secreto y asígnalo en Canales → Google Chat. Habilita el canal, incorpora el bot al espacio de prueba y comprueba una mención y su respuesta.", "Store the account JSON as a secret and select it under Channels → Google Chat. Enable the channel, add the bot to a test space and verify a mention and reply."],
    ],
  },
  {
    id: "cloud-tenants",
    admin: true,
    path: "/v2/settings?tab=cloud",
    title: ["Cloud y tenants de VergeOS", "Cloud and VergeOS tenants"],
    steps: [
      ["Registra la plataforma en Cloud, comprueba su dirección y configura una credencial por tenant. Asocia cada agente con el tenant correcto y el rol que corresponda a la tarea.", "Register the platform in Cloud, check its endpoint and configure one credential per tenant. Associate each agent with the correct tenant and a role suited to the task."],
      ["Prueba primero una consulta de inventario. Verifica que solo aparezcan recursos del tenant asignado. El intermediario del servidor usa la clave; evita incluirla en instrucciones o informes.", "Test an inventory query first. Check that only resources from the assigned tenant appear. The server broker uses the key; keep it out of prompts and reports."],
    ],
  },
  {
    id: "operator-skills-ssh",
    admin: true,
    title: ["HQ Operator y acceso remoto", "HQ Operator and remote access"],
    steps: [
      ["Para copiar una habilidad, indica agente de origen, nombre y destino. Revisa contenido y dependencias antes de autorizar. Comprueba el resultado en Skills y el evento en auditoría.", "To copy a skill, specify the source agent, skill name and target. Review the contents and dependencies before authorizing. Verify the result in Skills and the audit event."],
      ["Si la instalación habilita SSH administrado, usa únicamente destinos previamente autorizados para el operador. Verifica host, puerto, cuenta y vigencia. Retira la autorización al terminar y revisa el registro de actividad.", "Where managed SSH is enabled, use destinations previously authorized for the operator. Verify host, port, account and validity. Remove authorization when done and review the activity log."],
    ],
  },
  {
    id: "security",
    admin: true,
    path: "/v2/settings?tab=general",
    title: ["Respaldos y restauración", "Backup and restore"],
    steps: [
      ["En General crea una copia ZIP con frase de paso. Selecciona los historiales y sesiones necesarios y descarga el archivo. La frase protege los secretos; trata el ZIP completo como información privada. Las cuentas externas conectadas requieren revisión tras restaurar.", "In General, create a ZIP backup with a passphrase. Select required histories and sessions and download the file. The passphrase protects secrets; treat the entire ZIP as private. Review connected external accounts after restoration."],
      ["Carga el ZIP, introduce la frase y valida. Revisa errores, referencias y recuentos. La validación no prueba una restauración. Ensaya en un entorno aislado y guarda una copia nueva del destino antes de modificarlo.", "Upload the ZIP, enter the passphrase and validate. Review errors, references and counts. Validation does not test restoration. Rehearse in isolation and back up the target before modifying it."],
      ["Combinar conserva datos actuales según las reglas de importación. Reemplazar sustituye el estado y elimina el historial ausente de la copia. Comprueba el estado final del trabajo, usuarios, agentes, tablero, archivos y conexiones.", "Merge retains existing data according to import rules. Replace substitutes the current state and removes history omitted from the backup. Check final job status, users, agents, board, files and connections."],
      ["El .tar.gz operativo de los scripts incluye PostgreSQL, archivos de entorno y espacios de trabajo. Comprueba su SHA-256 y restáuralo con las herramientas del servidor. El formulario admite ZIP.", "The operational .tar.gz produced by the scripts includes PostgreSQL, environment files and workspaces. Verify SHA-256 and restore it using the server tools. The web form accepts ZIP."],
    ],
    image: ["backup", "Exportación y validación de una copia portátil desde General.", "Export and validate a portable backup under General."],
  },
  {
    id: "tips",
    title: ["Solución de problemas", "Troubleshooting"],
    steps: [
      ["Si no ves un agente o una tarea, quita filtros, revisa el canal, el estado de archivo y las asignaciones. En el móvil abre Filtros y mira el detalle debajo del mapa.", "If an agent or task is missing, clear filters and check the channel, archive status and assignments. On mobile open Filters and find details below the map."],
      ["Si la vista no se actualiza, revisa la conexión en el pie y vuelve a intentar la consulta. Antes de duplicar un pedido, comprueba Ejecuciones y el hilo del tablero.", "If updates stop, check the connection in the footer and retry the query. Check Runs and the board thread before creating a duplicate request."],
      ["Para comunicar una incidencia anota versión, hora con zona, agente, ejecución, resultado esperado y observado. Oculta credenciales, cookies y mensajes personales en las capturas.", "For a support report include the version, timestamp with time zone, agent, run, expected and actual results. Redact credentials, cookies and personal messages from screenshots."],
    ],
    image: ["mobile", "En móvil, la ficha seleccionada se muestra debajo del mapa.", "On mobile, the selected card details appear below the map."],
    size: [390, 888],
  },
];
