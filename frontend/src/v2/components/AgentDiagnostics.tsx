import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import { apiClient } from "../../api/client";
import { useI18n } from "../../lib/i18n";
import { useSessionStore } from "../../stores/sessionStore";
import type { components } from "../../types/openapi";

type Report = components["schemas"]["AgentDiagnostics"];

const text: Record<string, [string, string]> = {
  agent: ["Agente", "Agent"],
  runtime: ["Motor", "Runtime"],
  node: ["Nodo", "Node"],
  model: ["Modelo", "Model"],
  credential: ["Credencial", "Credential"],
  network: ["Red", "Network"],
  account: ["Mi cuenta", "My account"],
  channel: ["Canal", "Channel"],
  bridge: ["Conector de avisos", "Notification connector"],
  deliveries: ["Entregas", "Deliveries"],
  poll_recent: [
    "El conector consultó los avisos en las últimas 12 h.",
    "Connector checked for notifications in the past 12 hours.",
  ],
  poll_stale: ["Sin consultas en 12 h. Revisa el conector.", "No polling in 12 hours. Check the connector."],
  poll_missing: [
    "El conector aún no ha consultado los avisos.",
    "The connector has not checked for notifications yet.",
  ],
  last_run: ["Última ejecución finalizada", "Last finished run"],
  completed: ["Completada", "Completed"],
  partial: ["Resultado parcial. Revisa el detalle de la ejecución.", "Partial result. Review run details."],
  failed: ["Fallida. Consulta la causa en el resultado.", "Failed. Open the result to review the cause."],
  cancelled: ["Cancelada", "Cancelled"],
  integration: ["Integración", "Integration"],
  ok: ["Comprobado", "Checked"],
  configured: ["Configurado", "Configured"],
  problem: ["Revisar", "Needs attention"],
  pending: ["En curso", "In progress"],
  unknown: ["Sin comprobar", "Unverified"],
  stale: ["Desactualizado", "Out of date"],
  stopped: ["Detenido. Inicia el agente para procesar solicitudes.", "Stopped. Start the agent to process requests."],
  archived: ["Archivado. Restaura el agente antes de iniciar.", "Archived. Restore the agent before starting."],
  error: ["Error de arranque. Consulta la actividad.", "Startup failed. Check activity."],
  starting: ["Iniciando", "Starting"],
  running: ["En ejecución", "Running"],
  queued: ["En cola", "Queued"],
  online: ["En línea", "Online"],
  offline: ["Revisa la conexión del nodo.", "Check the node connection."],
  available: ["Motor registrado", "Runtime registered"],
  unavailable: ["No disponible en la instalación", "Unavailable on this instance"],
  key_present: [
    "Clave asignada y presente. La prueba del modelo comprueba el acceso.",
    "Key assigned and present. Test the model to check access.",
  ],
  key_missing: ["Asigna una credencial existente al agente.", "Assign an existing credential to the agent."],
  sdk: ["Autenticación del proveedor mediante SDK", "Provider SDK authentication"],
  responded: ["El agente respondió MODEL_OK.", "The agent returned MODEL_OK."],
  responded_fallback: [
    "El agente respondió MODEL_OK. Hay un proveedor alternativo; la prueba no identifica cuál respondió.",
    "The agent returned MODEL_OK. A fallback is configured; the test does not identify which provider responded.",
  ],
  untested: ["Falta una prueba operativa.", "An operational check is still needed."],
  changed: ["La configuración cambió. Repite la prueba.", "Configuration changed. Run the test again."],
  check_failed: [
    "La prueba no dio el resultado esperado. Revisa los ajustes y vuelve a probar.",
    "Unexpected test result. Review settings and retest.",
  ],
  channel_down: ["Revisa el estado y la conexión del canal.", "Check channel status and connection."],
  installation: ["Lista de la instalación", "Installation allowlist"],
  open: ["Red abierta", "Open network"],
  closed: ["Red cerrada", "Closed network"],
  linked: ["Cuenta vinculada. Permisos externos sin verificar.", "Linked account. External permissions unverified."],
  unlinked: ["Conecta tu cuenta para usar las funciones delegadas.", "Connect your account for delegated operations."],
  recheck: ["Revisa la autorización de tu cuenta.", "Check your account authorization."],
  scope_ok: ["Comprobación correcta para el alcance indicado.", "Passed for the stated scope."],
  incomplete: [
    "Faltan campos obligatorios o credenciales de la integración.",
    "Missing integration fields or credentials.",
  ],
  configuration: ["Configuración", "Configuration"],
  package: ["Paquete", "Package"],
  provider: ["Proveedor", "Provider"],
  dependencies: ["Dependencias", "Dependencies"],
  synthesis: ["Síntesis de voz", "Voice synthesis"],
  scaffold: ["Plantilla sin implementar", "Unimplemented template"],
  config: ["Configurar", "Configure"],
  permissions: ["Ver permisos", "View permissions"],
  integrations: ["Integraciones", "Integrations"],
  nodes: ["Ver nodos", "View nodes"],
  channels: ["Ver canales", "View channels"],
  conversation: ["Conversación", "Conversation"],
};

export function AgentDiagnostics({
  agentId,
  admin,
  testing,
  probe,
}: {
  agentId: string;
  admin: boolean;
  testing: boolean;
  probe?: () => Promise<void>;
}) {
  const { locale, t } = useI18n();
  const es = locale === "es";
  const label = (key: string) => text[key]?.[es ? 0 : 1] ?? key;
  const userId = useSessionStore((s) => s.user?.id);
  const query = useQuery({
    queryKey: ["agents", agentId, "diagnostics", userId],
    enabled: !!userId,
    queryFn: async () => (await apiClient.get<Report>(`/agents/${agentId}/diagnostics`)).data,
    refetchInterval: (q) => (q.state.data?.checks.some((c) => c.status === "pending") ? 3000 : 30000),
    retry: false,
  });
  const data = query.data;
  const problems = data?.checks.filter((c) => c.status === "problem") ?? [];
  const tested = data?.checks.some((c) => c.area === "model" && c.status === "ok");
  const summary = problems.length
    ? `${problems.length} ${es ? "por revisar" : "to review"}`
    : tested
      ? es
        ? "Prueba del modelo correcta"
        : "Model check passed"
      : es
        ? "Modelo sin confirmar"
        : "Model not confirmed";
  return (
    <section className="v2-card v2-section">
      <div className="v2-card-header">
        <h2 className="v2-card-title">{es ? "Diagnóstico del agente" : "Agent diagnostics"}</h2>
        <button className="v2-btn v2-btn-secondary" onClick={() => void query.refetch()} disabled={query.isFetching}>
          {query.isError ? t("v2.retry") : es ? "Actualizar" : "Refresh"}
        </button>
      </div>
      <div className="v2-card-body">
        {query.isLoading && t("v2.loading")}
        {query.isError && (
          <p role="alert">{es ? "Diagnóstico sin actualizar." : "Diagnostics could not be refreshed."}</p>
        )}
        {data && (
          <>
            <div className="v2-check-line">
              {!query.isError && <strong>{summary}</strong>}
              <span className="v2-agent-meta">{new Date(data.checked_at).toLocaleString(locale)}</span>
              <Link to="?tab=deliveries">{es ? "Ver entregas" : "View deliveries"} ↗</Link>
            </div>
            <div className="v2-check-grid">
              {data.checks.map((check, i) => {
                const target = check.target;
                const global = target === "account" || target === "nodes";
                const canOpen = admin || !["config", "integrations", "nodes", "channels"].includes(target ?? "");
                return (
                  <article key={`${check.area}-${i}`} className="v2-check">
                    <div className="v2-check-line">
                      <strong>{label(check.area)}</strong>
                      <span
                        className="v2-pill"
                        data-tone={
                          check.status === "problem"
                            ? "error"
                            : check.status === "ok"
                              ? "success"
                              : check.status === "stale"
                                ? "warn"
                                : "neutral"
                        }
                      >
                        {label(check.status)}
                      </span>
                    </div>
                    {check.value && check.value !== "installation" && (
                      <div className="v2-mono">{check.value.replace(/^policy:/, "")}</div>
                    )}
                    <p>{label(check.reason)}</p>
                    {(check.scope || check.checked_at) && (
                      <small>
                        {[
                          check.scope && label(check.scope),
                          check.checked_at && new Date(check.checked_at).toLocaleString(locale),
                        ]
                          .filter(Boolean)
                          .join(" · ")}
                      </small>
                    )}
                    <div className="v2-check-line">
                      {check.area === "model" && probe && (
                        <button
                          className="v2-btn v2-btn-secondary"
                          disabled={testing || check.status === "pending"}
                          onClick={() => void probe()}
                        >
                          {es ? "Probar modelo" : "Test model"}
                        </button>
                      )}
                      {check.task_id && (
                        <Link to={`/v2/tasks?task=${check.task_id}`}>{es ? "Ver resultado" : "View result"} ↗</Link>
                      )}
                      {target && canOpen && (
                        <Link to={global ? `/v2/${target}` : `?tab=${target}`}>{label(target)} ↗</Link>
                      )}
                      {!canOpen && check.status === "problem" && (
                        <span>{es ? "Consulta al administrador." : "Contact an administrator."}</span>
                      )}
                    </div>
                  </article>
                );
              })}
            </div>
            <h3>{es ? "Herramientas" : "Tools"}</h3>
            <p>
              {es ? "Configuración para la próxima ejecución" : "Configured for the next run"}:{" "}
              {data.full_access
                ? es
                  ? "Todas salvo exclusiones"
                  : "All except exclusions"
                : data.toolsets.join(", ") || "—"}
            </p>
            {!!data.excluded.length && (
              <p>
                {es ? "Excluidas" : "Excluded"}: {data.excluded.join(", ")}
              </p>
            )}
            <p>
              {es
                ? "Llamadas registradas en las últimas 20 ejecuciones finalizadas"
                : "Calls recorded in the last 20 finished runs"}
              : {data.observed.join(", ") || "—"}
            </p>
            <small>
              {es
                ? "Una llamada registrada no confirma que la herramienta haya funcionado."
                : "A recorded call does not confirm the tool worked."}
            </small>
            <div className="v2-check-line">
              <Link to="?tab=permissions">{label("permissions")} ↗</Link>
              <Link to={`/v2/tasks?agent=${agentId}`}>{es ? "Ver ejecuciones" : "View runs"} ↗</Link>
            </div>
          </>
        )}
      </div>
    </section>
  );
}
