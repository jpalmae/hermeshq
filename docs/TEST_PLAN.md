# Plan funcional de HermesHQ V2

Cada casilla es un criterio de aceptación. Registra versión, SHA, navegador, ancho, motor, rol y evidencia al ejecutar la prueba. Distingue pruebas aprobadas, omitidas y bloqueadas por servicios externos. La [revisión de diciembre](revisiones/2026-12-13/validacion-v2.md) conserva resultados históricos.

## Preparación

- [ ] Instalar desde cero en un entorno aislado con PostgreSQL, volúmenes nuevos, credenciales propias, ejecutor y proxy de salida. Verificar migración, salud y versión. Repetir la actualización desde una versión anterior con datos.
- [ ] Preparar dos sesiones independientes de Chrome, un administrador y un usuario con acceso parcial. Crear agentes Hermes y Pi con un proveedor real confirmado, dos equipos y dos canales con visibilidad distinta. Evitar envíos a cuentas reales.
- [ ] Ejecutar `python -m pytest tests/ -q` en `backend` y `npm test`, `npx tsc -b`, `npx eslint src` y `npm run build` en `frontend`. Revisar Ruff, mypy, contrato OpenAPI y análisis de ambas imágenes.

## Acceso, navegación y cuenta

- [ ] Abrir `/`, `/login` y un enlace a `/v2/map?view=dependencies#prueba` sin sesión. Tras entrar, comprobar destino, parámetros y fragmento. Comprobar rechazo de credenciales erróneas y destinos externos.
- [ ] Verificar MFA por correo: código erróneo, reenvío, último código válido, expiración y regreso al destino. Probar recuperación local con correo registrado y desconocido, enlace usado o vencido y contraseñas que no coinciden.
- [ ] Probar OIDC disponible y retorno. Revisar renovación de sesión, autorización, cookies, CSRF y cierre de sesión. Otro usuario en el mismo navegador no debe ver datos del anterior.
- [ ] En `/v2/account` editar nombre y avatar, guardar idioma y tema, recargar y verificar. Probar cambio de contraseña local y conexión/desconexión de Microsoft 365 cuando esté disponible.
- [ ] Recorrer navegación superior y pie con teclado y a 320, 390, 768 y 1440 px en ambos idiomas. Probar Paper, Slate y Corp. Confirmar acceso a V1 desde el pie y retorno a V2.

## Constructor IA (`/v2/builder`)

- [ ] Acceder desde Agentes y `/builder`. Comprobar que un usuario sin privilegios no puede crear sesiones, enviar mensajes ni finalizar por API. Otro administrador no debe acceder a una sesión ajena.
- [ ] Probar los seis ejemplos, texto propio y pregunta ambigua. Comprobar una propuesta válida o una aclaración. Una respuesta sin borrador no debe anunciar que ya se creó un agente.
- [ ] Probar dos presets del mismo motor, proveedor sin clave, modelo retirado (410), respuesta inválida, interrupción y reintento. Conservar el pedido y el borrador. Confirmar que cambiar de proveedor no altera los valores de la instancia.
- [ ] Editar nombre, borrar descripción, cambiar motor, instrucciones, perfil, política y nodo. Revisar conectores instalados y pendientes, desmarcar uno y copiar las instrucciones. Verificar datos tras recarga, expiración de la sesión y reinicio del servidor.
- [ ] Iniciar sesión nueva durante una respuesta y comprobar que no reaparece el mensaje tardío. Usar una pestaña por usuario. Probar extremos de longitud, espacios, saltos de línea y texto con acentos.
- [ ] Dictar con micrófono de prueba, revisar la transcripción, enviar y reproducir la respuesta. Probar micrófono denegado, silencio, motor no disponible y salida durante la grabación. Verificar liberación de pistas de audio.
- [ ] Repetir con Hermes y Pi. Probar nombre duplicado y corregirlo. Finalizar dos veces: un solo agente, un solo evento y el mismo ID. Verificar modelo, URL, política, perfil y herramientas efectivas; ejecutar una tarea y comprobar el contenido del resultado.

## Agentes y operación

- [ ] En `/v2/agents` buscar, crear manualmente, iniciar, detener y archivar; incluir archivados, verificar recuperación y permisos. Comprobar persistencia de avatar, nombre, modelo y versión. Verificar que el valor predeterminado sea `standard`.
- [ ] Adjuntar un archivo, leerlo, generar un resultado y descargarlo desde chat y ejecución. Revisar Workspace, Skills, Ledger y Actividad. Comprobar las restricciones de Terminal en `standard` y su apertura y cierre en un perfil autorizado.
- [ ] En Diagnóstico distinguir clave asignada, modelo probado y herramientas observadas. Confirmar `MODEL_OK` real e invalidación al cambiar la configuración. Probar error, proveedor retirado y destino no permitido.
- [ ] En Resumen preparar 8 éxitos, 1 parcial, 1 fallo y 2 cancelaciones. Esperar 80 % sobre 10 evaluables. Añadir trabajos en cola y en curso, y verificar que no alteran el cálculo. Comprobar estado sin datos y errores de consulta.
- [ ] En `/v2/tasks` filtrar, paginar, despachar a un agente detenido con y sin inicio, mover de columna y cancelar. Abrir el vínculo de una ejecución y contrastar tiempos, pedido, herramientas, archivos, errores y telemetría con `/v2/audit`.

## Mapa, Comms y tablero

- [ ] Probar `/v2/map`, resumen desplegable, Relaciones y mapa del canal. Arrastrar, ajustar, acercar, reordenar, alternar pantalla completa y probar filtros combinados y sin resultados. Verificar aislamiento de posiciones por usuario.
- [ ] Jerarquía: confirmar sentido de flechas y agentes independientes. Editar como administrador, cancelar y guardar. Reabrir y revertir. Rechazar autosupervisión, ciclos simultáneos y cambios por usuario sin permisos. Comprobar los canales activos tras editar.
- [ ] Comunicación: desde `/v2/comms` enviar directo, difusión y delegación. Identificar destinatario y `delegate_result`, abrir la ejecución y comprobar respuesta real. Verificar los últimos 300 mensajes visibles sin filtrar datos ajenos.
- [ ] Crear canales, gestionar miembros y publicar dos tareas consecutivas. Verificar que el guardado de la primera no borre el título de la siguiente. Incorporar a un agente ya iniciado y comprobar que puede ver y entregar tareas.
- [ ] En `/v2/board` crear tres tareas encadenadas. Bloquear la segunda y verificar que la tercera espere. Comparar filtros lista/en espera/bloqueada y línea discontinua. Abrir la tarjeta desde el mapa y verificar canal, tarea y responsable.
- [ ] Comentar desde otra sesión, desbloquear y comprobar la entrega explícita y el traspaso del resultado sin recarga. Probar fallo, reintento, cancelación y tareas sin agente. Verificar el límite de 200 tareas con prioridad de abiertas.
- [ ] Interrumpir WebSocket y recuperar la conexión. Simular 503, probar Reintentar y confirmar que no queda un mapa engañosamente vacío. Revisar separación de permisos por rol y canal en API y UI.

## Programación, avisos y canales

- [ ] En `/v2/schedules` probar cron válido e inválido, zona horaria, cambio de hora y vista previa. Editar, ejecutar ahora, pausar y reactivar. Contrastar historial de disparos, notificaciones y ejecuciones.
- [ ] En `/v2/approvals` aprobar, rechazar y conciliar. Cambiar la definición pendiente desde otra sesión: versión, zona, pedido y formato obsoletos no deben aprobarse. Confirmar el destinatario antes de repetir una acción.
- [ ] Verificar avisos en Entregas, paginación y destino histórico tras modificar el canal. Repetir un evento y probar eventos fuera de orden. `/ack` solo debe confirmar recogida. Distinguir envío, recepción, lectura y error.
- [ ] Probar en entornos habilitados Telegram, WhatsApp vinculado, Kapso, Teams, Google Chat y SixAgentic. Revisar identidad, entrada, respuesta, reconexión del gateway, archivos y trazas. Documentar por separado canales sin credenciales de prueba.

## Administración y recuperación

- [ ] Usuarios y Nodos: asignar y retirar acceso, revisar identidades y capacidad. Confirmar que un usuario restringido no pueda leer detalles privados mediante enlaces directos. Revisar auditoría administrativa.
- [ ] Configuración: probar marca, logo, idioma, autenticación, correo, recursos, Runtime, versiones de Hermes, credenciales y plantillas. Probar un agente fijado y otro que hereda; revertir una versión.
- [ ] Publicar un borrador de Factory tras validar archivos y probar errores. Instalar una integración, configurar campos obligatorios y probar su uso real. Verificar acceso Cloud solo al tenant asignado.
- [ ] MCP y chat público: crear credenciales acotadas, probar agentes permitidos y denegados, expiración y revocación. Verificar que una credencial no sustituye a la otra.
- [ ] Probar en Hermes y Pi la lista heredada, red pública abierta y cerrada, intersección, excepciones y denegaciones. Comparar simulación con operación real, revisar sincronización del proxy e historial de política. Probar restauración de versión.
- [ ] Enrolar un dispositivo de prueba, sincronizar, desconectar el servicio de permisos y comprobar bloqueo. Actualizar un cliente antiguo, reiniciar y verificar revocación.
- [ ] Exportar y validar ZIP, probar frase incorrecta, archivo dañado, combinación y reemplazo aislado. Comparar usuarios, políticas, archivos, tareas, hilos y dependencias. Verificar por separado SHA-256 y restauración del respaldo operativo.
- [ ] Revisar permisos de contenedores, cabeceras, proxy API/WebSocket, caché, límites de entrada y estado del ejecutor. Aplicar el [procedimiento de publicación](OPERATIONS.md#upgrade-and-rollback) con CI revisado y respaldo nuevo restaurado en aislamiento.

## Documentación

- [ ] Verificar README, sitio, `/v2/manual` y `/manual`. Revisar índice, búsqueda sin tildes, enlaces profundos al recargar, capturas ampliables y ausencia de datos privados.
- [ ] Reproducir los cuatro videos en Chrome, saltar al final, alternar las dos pistas de subtítulos, comprobar duraciones y descargar el MP4. Identificar la grabación histórica V1.
