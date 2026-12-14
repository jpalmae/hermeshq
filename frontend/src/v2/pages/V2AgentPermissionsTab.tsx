import { useState } from "react";
import { Link } from "react-router-dom";

import {
  usePermissionPolicies,
  useEffectivePermissions,
  useTestPermission,
  type EffectiveNetworkMode,
  type PermissionTestResult,
} from "../../api/permissionPolicies";
import { useUpdateAgent } from "../../api/agents";
import type { Agent } from "../../types/api";
import { v2toast, extractErrorMessage } from "../toast";
import { useI18n } from "../../lib/i18n";

const reasons: Record<string, string> = {
  "Invalid host": "Introduce un dominio válido, sin protocolo ni ruta.",
  "Unknown destination": "No se pudo identificar el destino del comando.",
  "Private destination": "La red de las tareas no permite este destino privado.",
  "Matched network policy": "La política de red permite este destino.",
  "Destination denied by network policy": "La política de red bloquea este destino.",
  "Manual approval is required by policy; this operation has no approval channel": "Esta acción requiere aprobación humana. Queda bloqueada porque no hay un canal de aprobación.",
  "An assigned permission policy is missing": "Falta una política asignada.",
};

export function V2AgentPermissionsTab({ agent, isAdmin }: { agent: Agent; isAdmin: boolean }) {
  const { t, locale } = useI18n();
  const { data: policies, isError, refetch, isLoading } = usePermissionPolicies();
  const testPermission = useTestPermission();
  const updateAgent = useUpdateAgent();
  const [testTool, setTestTool] = useState("bash");
  const [testInput, setTestInput] = useState("ls -la");
  const [testResult, setTestResult] = useState<PermissionTestResult | null>(null);

  const primaryId = agent.permission_policy_id ?? "";
  const chainedIds = agent.permission_policy_ids ?? [];
  const assignedIds = Array.from(new Set([primaryId, ...chainedIds].filter(Boolean)));
  const assignedPolicies = assignedIds.map(id => policies?.find(p => p.id === id)).filter(p => p !== undefined);
  const missingIds = policies ? assignedIds.filter(id => !policies.some(p => p.id === id)) : [];
  const availablePolicies = (policies ?? []).filter((p) => !assignedIds.includes(p.id));

  async function savePolicySets(nextPrimary: string, nextChained: string[]) {
    setTestResult(null);
    try {
      await updateAgent.mutateAsync({
        agentId: agent.id,
        payload: { permission_policy_id: nextPrimary || null, permission_policy_ids: nextChained },
      });
      v2toast.success(t("v2.policiesUpdated"));
    } catch (e) {
      v2toast.error(extractErrorMessage(e, t("v2.policyRemoveFailed")));
    }
  }

  async function handleAddPolicy(policyId: string, asPrimary: boolean) {
    const nextChained = asPrimary ? chainedIds : [...chainedIds, policyId];
    const nextPrimary = asPrimary ? policyId : primaryId;
    await savePolicySets(nextPrimary, nextChained);
  }

  async function handleRemovePolicy(policyId: string) {
    const remaining = assignedIds.filter(id => id !== policyId && !missingIds.includes(id));
    const [nextPrimary = "", ...nextChained] = remaining;
    await savePolicySets(nextPrimary, nextChained);
  }

  const commandTool = ["bash", "terminal"].includes(testTool);
  const networkTest = testTool === "network";
  async function handleTest() {
    setTestResult(null);
    try {
      const result = await testPermission.mutateAsync({
        agentId: agent.id,
        tool: testTool,
        input: networkTest ? { host: testInput.trim() } : commandTool ? { command: testInput } : { path: testInput },
      });
      setTestResult(result);
    } catch (e) {
      v2toast.error(extractErrorMessage(e, t("v2.permissionTestFailed")));
    }
  }

  return (
    <div className="v2-check-grid">
      <NetworkCard agent={agent} isAdmin={isAdmin} />

      <section className="v2-card">
        <div className="v2-card-header" style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
          <h2 className="v2-card-title">{t("v2.assignedPolicy")}</h2>
          {isAdmin && <Link to={`/v2/settings?tab=permissionPolicies`} className="v2-btn v2-btn-ghost" style={{ fontSize: 12 }}>
            {t("v2.editPolicy")}
          </Link>}
        </div>
        <div className="v2-card-body" style={{ display: "flex", flexDirection: "column", gap: 14 }}>
          {!!missingIds.length && <div className="v2-refresh-alert" role="alert">
            {locale === "es" ? "Faltan políticas. Las ejecuciones están bloqueadas." : "Missing policies. Runs are blocked."}
            {isAdmin && <button className="v2-btn v2-btn-secondary" disabled={updateAgent.isPending}
              onClick={() => void handleRemovePolicy(missingIds[0])}>{locale === "es" ? "Quitar referencias rotas" : "Remove broken references"}</button>}
          </div>}
          {isLoading ? t("v2.loading") : isError ? <button className="v2-btn" onClick={() => void refetch()}>{t("v2.retry")}</button> : assignedPolicies.length > 0 ? (
            <>
              {assignedPolicies.length > 1 ? (
                <p className="v2-field-hint">{t("v2.chainHint")}</p>
              ) : null}
              {assignedPolicies.map((policy) => (
                <div key={policy.id} style={{ paddingBottom: 12, borderBottom: "1px solid var(--v2-border)" }}>
                  <div style={{ display: "flex", alignItems: "center", gap: 8, marginBottom: 4 }}>
                    <span style={{ fontWeight: 620, fontSize: 14 }}>{policy.name}</span>
                    {policy.id === primaryId ? (
                      <span className="v2-badge" style={{ background: "var(--v2-accent-subtle)", color: "var(--v2-accent)", fontSize: 10, padding: "2px 6px", borderRadius: 4 }}>
                        {t("v2.primary")}
                      </span>
                    ) : (
                      <span className="v2-badge" style={{ background: "var(--v2-bg-sunken)", color: "var(--v2-text-muted)", fontSize: 10, padding: "2px 6px", borderRadius: 4 }}>
                        {t("v2.chained")}
                      </span>
                    )}
                    {policy.is_system ? (
                      <span className="v2-badge" style={{ background: "var(--v2-bg-sunken)", color: "var(--v2-text-muted)", fontSize: 10, padding: "2px 6px", borderRadius: 4 }}>
                        {t("v2.system")}
                      </span>
                    ) : null}
                    {isAdmin ? (
                      <button
                        className="v2-btn v2-btn-danger"
                        style={{ marginLeft: "auto", fontSize: 11, padding: "3px 8px" }}
                        onClick={() => void handleRemovePolicy(policy.id)}
                        disabled={updateAgent.isPending}
                      >
                        ×
                      </button>
                    ) : null}
                  </div>
                  {policy.description ? (
                    <p style={{ fontSize: 12.5, color: "var(--v2-text-muted)" }}>{policy.description}</p>
                  ) : null}
                  <div style={{ display: "flex", gap: 14, fontSize: 11.5, color: "var(--v2-text-muted)", marginTop: 4 }}>
                    <span>{t("v2.toolsAllowed")}: {policy.tool_rules?.allow?.length ?? 0}</span>
                    <span>{t("v2.commandsDenied")}: {policy.command_rules?.deny?.length ?? 0}</span>
                    <span>{t("v2.pathsProtected")}: {policy.path_rules?.deny_paths?.length ?? 0}</span>
                    <span>{t(policy.network_rules?.deny_all === undefined ? "v2.networkSourceInstallation" : policy.network_rules.deny_all ? "v2.networkClosed" : "v2.networkOpen")}</span>
                  </div>
                  <details>
                    <summary>{locale === "es" ? "Ver reglas" : "View rules"}</summary>
                    <pre style={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}>{JSON.stringify({
                      tool_rules: policy.tool_rules, command_rules: policy.command_rules, path_rules: policy.path_rules,
                      approval_rules: policy.approval_rules, network_rules: policy.network_rules,
                    }, null, 2)}</pre>
                  </details>
                </div>
              ))}

              {isAdmin && availablePolicies.length > 0 ? (
                <div style={{ display: "flex", gap: 8, alignItems: "center" }}>
                  <select className="v2-select" defaultValue="" onChange={(e) => { if (e.target.value) void handleAddPolicy(e.target.value, false); e.currentTarget.value = ""; }} disabled={updateAgent.isPending}>
                    <option value="">{t("v2.addChainedPolicy")}</option>
                    {availablePolicies.map((p) => (
                      <option key={p.id} value={p.id}>{p.name}</option>
                    ))}
                  </select>
                </div>
              ) : null}
            </>
          ) : missingIds.length ? null : (
            <div style={{ textAlign: "center", padding: "20px 0", color: "var(--v2-text-muted)" }}>
              <p style={{ marginBottom: 12 }}>{t("v2.noPolicyAssigned")}</p>
              {isAdmin && (policies ?? []).length > 0 ? (
                <select className="v2-select" defaultValue="" onChange={(e) => { if (e.target.value) void handleAddPolicy(e.target.value, true); e.currentTarget.value = ""; }} disabled={updateAgent.isPending}>
                  <option value="">{t("v2.assignPolicy")}</option>
                  {(policies ?? []).map((p) => (
                    <option key={p.id} value={p.id}>{p.name}</option>
                  ))}
                </select>
              ) : null}
            </div>
          )}
        </div>
      </section>

      {/* Test panel */}
      <section className="v2-card">
        <div className="v2-card-header">
          <h2 className="v2-card-title">{t("v2.testPermission")}</h2>
        </div>
        <div className="v2-card-body" style={{ paddingBottom: 0 }}>
          <p className="v2-field-hint">{t("v2.testPermissionSimulated")}</p>
        </div>
        <div className="v2-card-body" style={{ display: "flex", flexDirection: "column", gap: 14 }}>
          <div className="v2-field">
            <label className="v2-field-label">{t("v2.tool")}</label>
            <select aria-label={t("v2.tool")} className="v2-select" value={testTool} disabled={testPermission.isPending} onChange={(e) => {setTestTool(e.target.value); setTestInput(""); setTestResult(null);}}>
              <option value="read">read</option>
              <option value="read_file">read_file</option>
              <option value="write_file">write_file</option>
              <option value="write">write</option>
              <option value="edit">edit</option>
              <option value="bash">bash</option>
              <option value="terminal">terminal</option>
              <option value="network">{locale === "es" ? "Destino web" : "Web destination"}</option>
              <option value="grep">grep</option>
              <option value="find">find</option>
              <option value="ls">ls</option>
            </select>
          </div>
          <div className="v2-field">
            <label className="v2-field-label">{t("v2.input")}</label>
            <input aria-label={t("v2.input")} className="v2-input v2-mono" value={testInput} disabled={testPermission.isPending} onChange={(e) => {setTestInput(e.target.value); setTestResult(null);}} placeholder={networkTest ? "api.example.com" : commandTool ? "ls -la" : "/workspace/file.txt"} />
            {networkTest && <p className="v2-field-hint">{locale === "es" ? "Solo nombre de dominio. No prueba DNS ni conectividad." : "Host name only. DNS and connectivity are not tested."}</p>}
          </div>
          <button className="v2-btn v2-btn-primary" onClick={() => void handleTest()} disabled={testPermission.isPending || !testInput.trim()}>
            {testPermission.isPending ? t("v2.testing") : t("v2.test")}
          </button>

          {testResult ? (
            <div style={{ padding: "12px 16px", borderRadius: 8, background: testResult.allowed ? "var(--v2-success-subtle)" : "var(--v2-danger-subtle)", border: `1px solid ${testResult.allowed ? "var(--v2-success)" : "var(--v2-danger)"}` }}>
              <code>{testTool} · {testInput}</code>
              {!networkTest && testResult.tool_loaded == null && <p>{locale === "es" ? "Disponibilidad sin comprobar" : "Availability unverified"}</p>}
              <div style={{ fontSize: 13, fontWeight: 620, color: testResult.allowed ? "var(--v2-success)" : "var(--v2-danger)", marginBottom: 4 }}>
                {testResult.indeterminate ? (locale === "es" ? "Indeterminado" : "Undetermined") : testResult.allowed ? t("v2.allowed") : t("v2.blocked")}
                {testResult.requires_approval ? ` · ${t("v2.requiresApproval")}` : ""}
              </div>
              {testResult.reason ? (
                <div style={{ fontSize: 12.5, color: "var(--v2-text-secondary)" }}>{locale === "es" ? reasons[testResult.reason] ?? testResult.reason : testResult.reason}</div>
              ) : null}
              {testResult.policy_name ? (
                <div style={{ fontSize: 11, color: "var(--v2-text-muted)", marginTop: 4 }}>{t("v2.policy")}: {testResult.policy_name}</div>
              ) : null}
              {testResult.tool_loaded === false && testResult.allowed ? (
                <div role="alert" style={{ fontSize: 12.5, color: "var(--v2-warning)", marginTop: 6 }}>
                  {t("v2.toolNotLoaded")} «{testTool}».
                </div>
              ) : null}
              {testResult.tool_loaded === true ? (
                <div style={{ fontSize: 12, color: "var(--v2-text-secondary)", marginTop: 6 }}>{t("v2.toolLoadedYes")}</div>
              ) : null}
            </div>
          ) : null}
        </div>
      </section>
    </div>
  );
}

function NetworkCard({ agent, isAdmin }: { agent: Agent; isAdmin: boolean }) {
  const { t, locale } = useI18n();
  const efectivos = useEffectivePermissions(agent.id);
  const red = efectivos.isFetching || efectivos.isError ? undefined : efectivos.data?.network;

  const descripciones: Record<EffectiveNetworkMode, [string, string, string]> = {
    open: ["v2.networkOpen", "v2.networkOpenDesc", "var(--v2-success)"],
    closed: ["v2.networkClosed", "v2.networkClosedDesc", "var(--v2-danger)"],
    installation: ["v2.networkSourceInstallation", "v2.networkInstallationDesc", "var(--v2-text-secondary)"],
  };
  const [titulo, descripcion, color] = red ? descripciones[red.mode] : descripciones.installation;
  const politica = red?.source.startsWith("policy:") ? red.source.slice("policy:".length) : null;
  const dominios = red?.mode === "open" ? red.deny_domains : red?.allow_domains ?? [];

  return (
    <section className="v2-card" style={{ gridColumn: "1 / -1" }}>
      <div className="v2-card-header" style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
        <h2 className="v2-card-title">{t("v2.effectiveNetwork")}</h2>
        {isAdmin ? (
          <div style={{ display: "flex", gap: 8 }}>
            {red?.mode === "installation" ? (
              <Link to="/v2/settings?tab=egress" className="v2-btn v2-btn-ghost" style={{ fontSize: 12 }}>
                {t("v2.editInstallationList")}
              </Link>
            ) : null}
            <Link to="/v2/settings?tab=permissionPolicies" className="v2-btn v2-btn-ghost" style={{ fontSize: 12 }}>
              {politica ? t("v2.editPolicy") : t("v2.limitWithPolicy")}
            </Link>
          </div>
        ) : null}
      </div>
      <div className="v2-card-body" style={{ display: "flex", flexDirection: "column", gap: 10 }}>
        {efectivos.data?.policy_error ? <p role="alert">{locale === "es" ? reasons[efectivos.data.policy_error] ?? efectivos.data.policy_error : efectivos.data.policy_error}</p> : red ? (
          <>
            <div style={{ fontSize: 15, fontWeight: 620, color }}>{t(titulo)}</div>
            <p style={{ fontSize: 12.5, color: "var(--v2-text-secondary)" }}>{t(descripcion)}</p>
            <p className="v2-field-hint">
              {t("v2.networkSource")}: {politica ?? t("v2.networkSourceInstallation")}
            </p>
            <p className="v2-field-hint">{locale === "es" ? "Perfil" : "Profile"}: {agent.runtime_profile} · {efectivos.data?.revision?.slice(0, 12)}</p>
            <p className="v2-field-hint">{locale === "es"
              ? "Esta red se aplica a las tareas. Los gateways usan la lista de la instalación. Las integraciones del servidor y los dispositivos tienen su propia red."
              : "This network applies to runs. Gateways use the installation list. Server integrations and devices have their own network."}</p>
            {!!efectivos.data?.model_hosts?.length && <p>{locale === "es" ? "Modelo y respaldo" : "Model and fallback"}: {efectivos.data.model_hosts.join(", ")}</p>}
            {!!efectivos.data?.blocked_model_hosts?.length && <p role="alert">{locale === "es" ? "Modelo bloqueado por la red" : "Model blocked by network"}: {efectivos.data.blocked_model_hosts.join(", ")}</p>}
            <p className="v2-field-hint">{locale === "es" ? "Configuración para la próxima ejecución" : "Configuration for the next run"} · {agent.runtime_type ?? "hermes"}: {efectivos.data?.full_access ? (locale === "es" ? "Todas salvo exclusiones" : "All except exclusions") : efectivos.data?.toolsets?.join(", ") || "—"}</p>
            {!!efectivos.data?.disabled_toolsets?.length && <p className="v2-field-hint">{locale === "es" ? "Exclusiones" : "Excluded"}: {efectivos.data.disabled_toolsets.join(", ")}</p>}
            {dominios.length > 0 ? (
              <div style={{ display: "flex", flexWrap: "wrap", gap: 6 }}>
                <span>{t(red.mode === "open" ? "v2.deniedDomains" : "v2.allowedDomains")}:</span>
                {dominios.map((dominio) => (
                  <span
                    key={dominio}
                    className="v2-badge v2-mono"
                    style={{ background: "var(--v2-bg-sunken)", color: "var(--v2-text-secondary)", fontSize: 12, padding: "3px 8px", borderRadius: 6 }}
                  >
                    {dominio}
                  </span>
                ))}
              </div>
            ) : null}
            {red.mode === "closed" && red.deny_domains.length > 0 && <p>{t("v2.deniedDomains")}: {red.deny_domains.join(", ")}</p>}
            {red.mode === "open" && dominios.length === 0 ? (
              <p className="v2-field-hint">{t("v2.noDeniedDomains")}</p>
            ) : null}
          </>
        ) : (
          efectivos.isError ? <button className="v2-btn" onClick={() => void efectivos.refetch()}>{t("v2.retry")}</button> : <div className="v2-skeleton" style={{ height: 72 }} />
        )}
      </div>
    </section>
  );
}
