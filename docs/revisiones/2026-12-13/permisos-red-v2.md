# Permisos y salida de red de agentes en V2

**Valores iniciales:** `standard` y la lista de la instalación. Para cambiar la red de un agente, crea una política en **V2 → Ajustes → Políticas de permisos** y asígnala en **Agentes → Permisos**.

## Cambios implementados en `unstable`

- Solo administración puede cambiar motor, políticas, herramientas, integraciones o escritorio. El agente de control tampoco puede editar una política que lo gobierna. Cada operador ve únicamente las políticas de sus agentes.
- El editor conserva los campos no modificados y muestra los agentes y plantillas afectados. La edición comprueba la versión de partida. El historial permite restaurar las 25 versiones anteriores disponibles en auditoría. Una política en uso no se puede borrar.
- Se comprueba la existencia de las referencias al crear y actualizar agentes y plantillas, y al restaurar un respaldo. Una política ausente bloquea el acceso. Las políticas adicionales también cuentan cuando no hay una principal.
- Heredar es la opción inicial. Las políticas que ya indicaban una red abierta o cerrada conservan esa decisión. Una regla heredada no reemplaza otra explícita. Las redes cerradas se intersectan por cobertura; una exclusión explícita puede bloquear incluso el modelo. Se conservan los vetos de delegación.
- La ficha de permisos muestra el motor, el perfil, las reglas y los destinos del modelo. El simulador comparte la evaluación de las herramientas con el control interno. La prueba de dominio es estática: no comprueba DNS ni conectividad. La prueba real del modelo pierde vigencia si cambia la configuración de red o proveedor.
- Hermes y Pi bloquean llamadas sin autorización válida. Una aprobación obligatoria se deniega si el motor no dispone de canal de aprobación. Los dispositivos antiguos necesitan sincronizar y reiniciar el cliente para adoptar el nuevo guardián.
- Cambiar un proveedor no agrega dominios a la lista global. Ajustes compara la revisión guardada con el archivo de dominios del proxy activo, admite reintentos y muestra los últimos 20 cambios auditados. El backend reconcilia la lista periódicamente. Las incorporaciones automáticas antiguas sin auditoría no se pueden atribuir de forma fiable.

## Qué se comprobó

- Revisión de `2026.12.13.3` y pruebas con PostgreSQL en la VM. Los siete agentes no archivados de la VM tenían cinco redes heredadas (cuatro Hermes, un Pi), una abierta y una cerrada. La lista de 13 entradas calculada por el backend coincidía con el archivo del proxy compartido, comparando el SHA-256 de ambas listas ordenadas. El cotejo del archivo no prueba la conectividad de cada destino.
- No había referencias rotas en esos siete agentes. En Chrome, con una política de ensayo y la escritura interceptada, renombrarla alteró cuatro campos adicionales: denegaciones de herramientas, prohibición de delegar, rutas permitidas y umbral de aprobación. De las 12 políticas de la VM, tres tenían denegaciones de herramientas, tres prohibían delegar, siete tenían otras rutas y seis otro umbral. Las categorías se solapan.
- En el último despliegue de producción había 11 agentes no archivados, 9 en ejecución, 11 políticas y 8 agentes sin política **primaria**. Esta última cifra no determina cuántos heredan la red: hay que considerar las políticas adicionales. No se inspeccionó una sesión autenticada nueva de producción ni se cambiaron concesiones.
- Pasaron 101 pruebas de backend en `test_permission_enforcer.py`, `test_network_policy_isolation.py`, `test_egress_allowlist.py`, `test_red_abierta.py`, `test_pi_policy.py` y `test_runtime_profile_resave.py`. Las discrepancias siguientes se detectaron además mediante revisión de código y comprobaciones locales con políticas sintéticas.

## Cómo se decide el acceso

El permiso para **usar un agente**, las **herramientas disponibles** y los **destinos autorizados** son decisiones distintas. El perfil técnico tampoco abre Internet por sí solo. Para una tarea aislada Hermes o Pi:

| Configuración | Salida prevista |
| --- | --- |
| Sin políticas | Proxy compartido: lista de la instalación más las entradas adicionales de Ajustes. |
| Política cerrada | Proxy propio con destinos permitidos y excepciones de modelo y respaldo cuando se conocen. Sin destinos efectivos no hay proxy de salida. |
| Política abierta | Proxy propio con exclusiones. Sigue limitado a web pública por los puertos admitidos; no equivale a acceso general a redes privadas. |

Los gateways de mensajería utilizan la lista compartida. Las integraciones que ejecuta el backend y los dispositivos enrolados tienen su propio contexto. La ficha debe explicar el alcance por componente en vez de atribuirles a todos la red de la tarea. El diagnóstico actual identifica configuración; una prueba de modelo solo acredita ese modelo en ese momento.

## Hallazgos de partida

| Prioridad | Hallazgo y efecto | Mejora propuesta y criterio de aceptación |
| --- | --- | --- |
| P0 | La API de actualización permite a usuarios asignados modificar políticas, motor, opciones de Pi y acceso de escritorio aunque V2 reserva controles al administrador. El control interno tiene su propia lista incompleta de campos sensibles. | Centralizar la autorización de cambios de privilegios para humanos, agentes de control y plantillas. Solo administración debe cambiar estos campos; impedir la autoconcesión y probar que los rechazos no modifican el estado. |
| P0 | El editor reconstruye reglas al guardar: puede vaciar denegaciones de herramientas, perder la prohibición de delegar, sustituir rutas permitidas y fijar el umbral de aprobación en `medium`. | Conservar campos no editados y enviar solo cambios explícitos. Mostrar el impacto en agentes y plantillas antes de guardar. Cambiar solo el nombre debe conservar todas las decisiones previas. |
| P0 | En pruebas locales, al combinar políticas se perdió la prohibición de delegar. La red cerrada omitió exclusiones de otra política y la intersección textual descartó subdominios que ambas permitían. | Aplicar primero las denegaciones, conservar la prohibición de delegar e intersectar dominios por cobertura. Probar el resultado en ambos órdenes y cotejar simulación, configuración del proxy y ejecución. |
| P1 | Una política creada solo para herramientas nace con red abierta. La opción de heredar la lista de la instalación no existe dentro del editor de políticas. | Ofrecer **Heredar / Cerrada / Abierta**, con herencia predeterminada para políticas nuevas. Mantener las decisiones explícitas existentes y mostrar toda ampliación antes de aplicarla. |
| P1 | El simulador no evalúa una cadena sin primaria. Su comprobación de comandos no aplica las exclusiones de red abierta ni entiende los sufijos de dominio igual que el proxy. Puede anunciar una aprobación que el modo de ejecución elimina. | Usar un único cálculo que explique herramienta, ruta, destino, aprobación y regla decisiva. Distinguir «permitido por política», «requiere aprobación» y «conectividad comprobada». Mostrar «indeterminado» si falta información. |
| P1 | El guardián de Hermes y el enrolamiento admiten continuar ante indisponibilidad del evaluador; Pi bloquea. La exigencia de aprobación de una política se suprime en varios modos, incluido el heredado. | Bloquear acciones sensibles si falta una decisión válida. Definir explícitamente los casos permitidos sin conexión. Si se exige aprobación, crear una solicitud vinculada a la acción o denegarla; probar caída y recuperación del evaluador. |
| P1 | Al eliminar una política en uso, la referencia principal puede quedar vacía y las adicionales se almacenan como identificadores sin clave foránea. El cargador omite las inexistentes. | Validar referencias al crear, importar o guardar. Impedir borrado mientras haya dependencias o exigir reemplazo atómico. Alertar si existe una referencia rota en lugar de asumir la red heredada. |
| P1 | Al editar un proveedor puede añadirse su host a la lista compartida para todos. La lectura de Ajustes devuelve `applied=true` sin consultar al runner. Una prueba del modelo puede seguir vigente si cambian las reglas bajo el mismo ID. | Mostrar alcance e historial de entradas automáticas. Comparar revisiones guardada y aplicada, detectar desfases y reintentar sincronización. Incluir la revisión de red y del proveedor efectivo en el diagnóstico. |
| P2 | Los usuarios autenticados pueden consultar el catálogo completo de políticas. La API interna y la externa validan de forma diferente. El simulador de control interno espera una tupla y el evaluador devuelve un objeto. | Limitar la vista del operador a sus agentes y reglas pertinentes. Reutilizar los mismos esquemas, decisión y auditoría para ambas API. Probar equivalencia entre panel y control interno. |

## Propuesta para V2

1. **Agentes → Permisos:** mostrar perfil, motor, políticas en orden, restricciones heredadas, excepciones del modelo y red por tarea, gateway y dispositivo. Incluir la última actualización aplicada y un enlace a la regla responsable.
2. **Probar destino:** introducir dominio y servicio, explicar la decisión sin tráfico y permitir una comprobación opcional administrada en el mismo entorno aislado, limitada a destinos públicos autorizados. Registrar fecha, resultado y motivo sin contenido ni credenciales.
3. **Ajustes → Políticas:** previsualizar cambios por agente, mostrar nuevas concesiones, conservar versiones y permitir reversión. Separar plantillas del sistema de las políticas editables.
4. **Validación antes de publicar:** comparar decisiones actuales y propuestas para todos los agentes. Ensayar roles, cadenas, excepciones y pérdida de conexión en VM, con Hermes y Pi, sin alterar asignaciones de producción.

## Verificación del resumen V2

El resumen cargó con una sesión real en la VM. Al bloquear la respuesta de salud en Chrome, la versión publicada seguía en «Cargando…» sin reintento a los 12 segundos. Con `323a746e`, a los 8 segundos apareció el aviso y se pudo recuperar la sección. También se recuperaron los fallos HTTP 503 simulados de agentes, ejecuciones y métricas y una espera durante la renovación de sesión. La consulta de ejecuciones recientes pasó de 204.999 a 55.946 bytes en la misma VM, al solicitar solo las ocho visibles. Falta confirmar la causa exacta de la sesión afectada en producción.

Pasaron 63 pruebas del frontend, ESLint, TypeScript y la compilación para el cambio del resumen. En otra instalación limpia pasaron el acceso con dos roles, la navegación V2/V1, la recuperación de datos y la actualización del estado tras un fallo. La interfaz oculta «Detener» a usuarios sin permiso.

## Verificación de los cambios de permisos

- Linux con PostgreSQL desechable: 4.558 pruebas superadas, 288 omitidas y 466 subpruebas superadas. La prueba de restauración se amplió después para incluir una política adicional inexistente; los tres casos de recuperación pasaron de nuevo en PostgreSQL.
- Frontend: 66 pruebas superadas, TypeScript y ESLint. Backend: Ruff, formato y mypy en los 79 archivos que revisa CI.
- Chrome, dos instalaciones independientes con datos nuevos: `scripts/vm_v2_inicio.js` comprobó acceso, asignación, canales, recuperación y 12 vistas en tres tamaños. `scripts/vm_v2_permisos.js` comprobó la visibilidad y los rechazos de un operador asignado, el bloqueo del borrado, los tres modos de red, las dependencias, el cuerpo exacto de un cambio de nombre, la reversión y tres destinos simulados.
- Motores reales en VM: las consultas desde las tareas de Hermes (dos redes cerradas y una exclusión) devolvieron 200/403/403 y las de Pi (red abierta con una exclusión) 200/403/200 para `example.org`, `example.net` y `example.com`. Los seis resultados coincidieron con el simulador. Ambos motores bloquearon una lectura que exigía aprobación incluso con `approval_mode=off`. No quedaron proxies, redes ni tareas residuales.
- La lista compartida denegó, permitió y volvió a denegar el destino de prueba (403/200/403). El reintento corrigió un desfase inducido. Sobre un servicio local de ensayo ambos guardianes bloquearon HTTP 503, decisiones inválidas y aprobaciones pendientes y volvieron a permitir la acción al recibir una decisión válida.
- En una secuencia rápida de dos sesiones, Ajustes agotaba el límite de peticiones al cargar cinco secciones adicionales. Ahora cada pestaña pide sus propios datos. En producción, antes del cambio, una carga autenticada del resumen terminó en 1,58 s con ocho tareas visibles; la petición de tareas transfirió 298.867 bytes.

## Referencias de implementación

- Acceso y asignación: `backend/hermeshq/core/security.py`, `routers/agents_shared.py`, `routers/agents_crud.py`, `routers/internal_control.py` y `routers/permission_policies.py` bajo `backend/hermeshq/`.
- Cálculo y aplicación: `services/permission_enforcer.py`, `services/egress_policy.py`, `services/egress_allowlist.py`, `services/hermes_runtime.py`, `services/pi_runtime.py`, `runtime_runner.py` y `backend/runtime-egress/squid*.conf`.
- Evidencia y alcance: `services/agent_diagnostics.py`, `services/runtime_runner_client.py`, `routers/providers.py`, `routers/settings.py`, `services/hermes_installation/manager.py`, `plugin_templates/hermeshq_guard/` y `services/pi_installation.py`.
- Interfaz: `frontend/src/v2/pages/V2AgentPermissionsTab.tsx` y `frontend/src/components/settings/PermissionPoliciesTab.tsx`.
