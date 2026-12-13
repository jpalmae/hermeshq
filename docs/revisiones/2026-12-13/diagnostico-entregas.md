# Diagnóstico y entregas en V2

## Revisar un agente

En **Agentes → ficha → Diagnóstico**, revisar el estado del agente y el nodo, el motor registrado, el proveedor, la credencial y el modelo. Una clave presente no acredita acceso. **Probar modelo** crea una ejecución real del agente. Si está detenido se solicita su arranque. Solo una ejecución completa con la respuesta exacta `MODEL_OK` se muestra como prueba correcta. El enlace abre el resultado. Si se configura un proveedor alternativo, la respuesta por sí sola no identifica qué proveedor respondió.

Los grupos de herramientas configurados se muestran por separado de las llamadas observadas en las últimas 20 ejecuciones finalizadas visibles. Una llamada no acredita un resultado satisfactorio. La última ejecución ordinaria se distingue de la prueba del modelo.

Las comprobaciones de integraciones conservan el alcance y la fecha de la última prueba. Al cambiar la configuración o la credencial referenciada se solicita repetirla. La cuenta delegada de Microsoft 365 es la de quien está consultando. Su vinculación no prueba permisos de lectura o escritura. Los conectores de avisos informan la última consulta de la cola y si superaron las 12 horas sin consultar.

## Seguir un aviso

**Agentes → ficha → Entregas** lista los avisos por destino, con enlaces a la ejecución y, si corresponde, la programación. También se muestran en **Ejecuciones → resultado** y **Programaciones → Destino e historial**. El último estado es el del aviso, independiente del resultado de la tarea. Las cuentas normales solo ven sus propios avisos de agentes asignados.

El conector conserva el `id` de la notificación devuelta por `GET /api/public/chat/notifications` y lo asocia al mensaje del proveedor. Las confirmaciones usan la misma clave y el mismo canal que la consulta. Cada petición debe corresponder a un evento observado por el conector:

| Petición | Qué significa |
| --- | --- |
| `POST /api/public/chat/notifications/{id}/ack` | El conector se hizo cargo. No confirma envío, recepción ni lectura. |
| `POST /api/public/chat/notifications/{id}/receipts` con `{"stage":"sent"}` | El proveedor aceptó el envío. |
| Mismo recurso con `{"stage":"received"}` | El proveedor confirmó recepción en destino. |
| Mismo recurso con `{"stage":"read"}` | El proveedor emitió acuse de lectura. |
| Mismo recurso con `{"stage":"failed","reason":"rejected"}` | Fallo definitivo. Otros motivos: `unreachable`, `timeout`, `provider_error`, `attachment_error`. |

No enviar `received` ni `read` si el proveedor no ofrece esos acuses. Un conector anterior puede seguir usando solo `/ack`. La consulta de la cola por sí sola no confirma recogida. Un recibo explícito también retira el aviso de la cola de pendientes. Se guarda la primera hora del servidor para cada etapa, sin inventar etapas intermedias. La recepción o lectura confirmada prevalece sobre fallos y acuses tardíos.

La ventana de recogida es de 12 horas. Cuando se purga el contenido de la cola (retención de 7 días), la traza permanece sin el cuerpo del mensaje. Los recibos nuevos requieren que todavía exista la notificación. Los avisos antiguos que aún existían al migrar conservan su estado de recogida. Los mensajes internos entre agentes no son acuses de lectura de una persona.

## Validación

- `backend/tests/test_diagnostico_entregas.py`: PostgreSQL, aislamiento por usuario, cambio de configuración, persistencia, concurrencia, acuses repetidos y desordenados, vencimiento y falta de destino.
- `frontend/src/v2/components/DeliveryHistory.test.tsx`: distinción entre recogida, recepción, lectura y fallo.
- `scripts/vm_v2_diagnostico.js`: solo en instancia vacía desechable con `HQ_EMPTY=1`, `HQ_URL`, `HQ_PASS`, `PUGET_KEY`, Chrome y `playwright-core`. Crea un agente Pi y una programación de un minuto. Verifica el modelo real, la creación automática del aviso y la interfaz a 390, 768 y 1440 px. El guion representa al conector mediante HTTP; no demuestra entrega en un proveedor externo.
