import { useEffect, useState } from "react";
import { apiClient } from "../../api/client";
import { useI18n } from "../../lib/i18n";

import { useSecrets } from "../../api/secrets";
import { useManagedIntegrations } from "../../api/managedIntegrations";
import { useTestAgentIntegration, useRunAgentIntegrationAction, useUpdateAgent } from "../../api/agents";
import { v2toast, extractErrorMessage } from "../toast";
import type { Agent, ManagedIntegrationDefinition } from "../../types/api";

export function V2AgentIntegrationsTab({ agent, isAdmin }: { agent: Agent; isAdmin: boolean }) {
  const {locale,t}=useI18n();
  const es=locale==="es";
  const [sample,setSample]=useState<{slug:string;url:string;voice:string}>();
  const [sampling,setSampling]=useState(false);
  useEffect(()=>()=>{if(sample)URL.revokeObjectURL(sample.url);},[sample]);
  const { data: managedIntegrations } = useManagedIntegrations();
  const { data: secrets } = useSecrets(isAdmin);
  const updateAgent = useUpdateAgent();
  const testIntegration = useTestAgentIntegration();
  const runAction = useRunAgentIntegrationAction();

  const [drafts, setDrafts] = useState<Record<string, Record<string, string>>>({});
  const [testResults, setTestResults] = useState<Record<string, { success: boolean; message: string } | null>>({});

  const configs = agent.integration_configs ?? {};

  function clearResult(slug:string) {
    setTestResults(prev=>({...prev,[slug]:null}));
    if (sample?.slug===slug) setSample(undefined);
  }

  async function listen(slug:string,install:boolean) {
    clearResult(slug);
    setSampling(true);
    try {
      const {data,headers}=await apiClient.post<Blob>(`/agents/${agent.id}/integrations/${slug}/sample`, {}, {
        params:{install}, responseType:"blob", timeout:180000,
      });
      if (!data.size || !data.type.startsWith("audio/")) throw new Error();
      setSample({slug,url:URL.createObjectURL(data),voice:headers["x-voice"]});
    } catch {
      v2toast.error(es?"No se generó audio. Revisa la voz instalada y la conexión.":"No audio generated. Check the installed voice and connection.");
    } finally {setSampling(false);}
  }

  function getDraft(integration: ManagedIntegrationDefinition, fieldName: string, defaultValue = ""): string {
    return drafts[integration.slug]?.[fieldName] ?? (configs[integration.slug]?.[fieldName] as string) ?? integration.defaults?.[fieldName] ?? defaultValue;
  }

  function setDraft(slug: string, fieldName: string, value: string) {
    clearResult(slug);
    setDrafts((prev) => ({
      ...prev,
      [slug]: { ...(prev[slug] ?? {}), [fieldName]: value },
    }));
  }

  async function onSaveIntegration(integration: ManagedIntegrationDefinition) {
    clearResult(integration.slug);
    const current = configs[integration.slug] ?? {};
    const draft = drafts[integration.slug] ?? {};
    const merged = { ...integration.defaults, ...current, ...draft };
    const newConfigs = { ...configs, [integration.slug]: merged };
    const skills = [...new Set([...(agent.skills ?? []), integration.skill_identifier].filter(Boolean))];
    try {
      await updateAgent.mutateAsync({
        agentId: agent.id,
        payload: { integration_configs: newConfigs, skills },
      });
      setDrafts((prev) => ({ ...prev, [integration.slug]: {} }));
      v2toast.success(`${integration.name}: ${es?"configuración guardada":"configuration saved"}`);
    } catch (error) {
      v2toast.error(extractErrorMessage(error, "Save failed"));
    }
  }

  async function onDisableIntegration(integration: ManagedIntegrationDefinition) {
    clearResult(integration.slug);
    const newConfigs = { ...configs };
    delete newConfigs[integration.slug];
    const skills = (agent.skills ?? []).filter((s) => s !== integration.skill_identifier);
    try {
      await updateAgent.mutateAsync({
        agentId: agent.id,
        payload: { integration_configs: newConfigs, skills },
      });
      setDrafts(prev=>({...prev,[integration.slug]:{}}));
      v2toast.success(`${integration.name}: ${es?"deshabilitada":"disabled"}`);
    } catch (error) {
      v2toast.error(extractErrorMessage(error, "Disable failed"));
    }
  }

  async function onTestIntegration(integration: ManagedIntegrationDefinition) {
    clearResult(integration.slug);
    try {
      const result = await testIntegration.mutateAsync({
        agentId: agent.id,
        integrationSlug: integration.slug,
      });
      const checked = result.details?.checked_at;
      const date = typeof checked === "string" ? new Date(checked) : new Date();
      const scope = String(result.details?.check ?? "package");
      const labels:Record<string,string> = {
        dependencies: es?"Instalación":"Installation",
        configuration: es?"Configuración":"Configuration",
        provider: es?"Consulta al proveedor":"Provider request",
        package: es?"Prueba del paquete":"Package test",
        scaffold: es?"Ejemplo":"Example",
      };
      setTestResults((prev) => ({ ...prev, [integration.slug]: {...result, message:`${labels[scope] || scope} · ${date.toLocaleString(locale)} · ${result.message}`} }));
      if (result.success) {
        v2toast.success(`${integration.name}: ${result.message}`);
      } else {
        v2toast.error(`${integration.name}: ${result.message}`);
      }
    } catch (error) {
      setTestResults((prev) => ({ ...prev, [integration.slug]: { success: false, message: extractErrorMessage(error) } }));
      v2toast.error(`${integration.name}: test failed`);
    }
  }

  async function onRunAction(integration: ManagedIntegrationDefinition, actionSlug: string) {
    try {
      const result = await runAction.mutateAsync({
        agentId: agent.id,
        integrationSlug: integration.slug,
        actionSlug,
        arguments: {},
      });
      if (result.success) {
        v2toast.success(`${integration.name}: ${result.message}`);
      } else {
        v2toast.error(`${integration.name}: ${result.message}`);
      }
    } catch (error) {
      v2toast.error(extractErrorMessage(error, "Action failed"));
    }
  }

  const enabledSlugs = Object.keys(configs);

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 14 }}>
      {(managedIntegrations ?? []).map((integration) => {
        const enabled = enabledSlugs.includes(integration.slug);
        const voice=["voice-local","voice-edge"].includes(integration.slug);
        const dirty=!!Object.keys(drafts[integration.slug]??{}).length;
        const busy=updateAgent.isPending || testIntegration.isPending || sampling;
        const testResult = testResults[integration.slug];
        return (
          <section key={integration.slug} className="v2-card">
            <div className="v2-card-header">
              <div>
                <h2 className="v2-card-title">{integration.name}</h2>
                <p style={{ fontSize: 12, color: "var(--v2-text-muted)", marginTop: 2 }}>{integration.description}</p>
              </div>
              <span className="v2-pill" data-tone={enabled ? "success" : "neutral"}>
                <span className="v2-pill-dot" />
                {enabled ? (es?"habilitada":"enabled") : (es?"deshabilitada":"disabled")}
              </span>
            </div>
            <div className="v2-card-body" style={{ display: "flex", flexDirection: "column", gap: 12 }}>
              {integration.fields.map((field) => {
                const isSecret = field.kind === "secret" || field.kind === "secret_ref";
                const value = getDraft(integration, field.name);
                return (
                  <div key={field.name} className="v2-field">
                    <label className="v2-field-label" htmlFor={`${integration.slug}-${field.name}`}>{field.label}</label>
                    {isSecret ? (
                      <select
                        id={`${integration.slug}-${field.name}`}
                        className="v2-select"
                        value={value}
                        onChange={(e) => setDraft(integration.slug, field.name, e.target.value)}
                        disabled={!isAdmin || busy}
                      >
                        <option value="">Select secret…</option>
                        {secrets?.map((s) => (
                          <option key={s.name} value={s.name}>{s.name}</option>
                        ))}
                      </select>
                    ) : field.options?.length ? (
                      <select
                        id={`${integration.slug}-${field.name}`}
                        className="v2-select"
                        value={value}
                        onChange={(e) => setDraft(integration.slug, field.name, e.target.value)}
                        disabled={!isAdmin || busy}
                      >
                        <option value="">Select…</option>
                        {field.options.map((opt) => (
                          <option key={opt} value={opt}>{opt}</option>
                        ))}
                      </select>
                    ) : (
                      <input
                        id={`${integration.slug}-${field.name}`}
                        className="v2-input"
                        type={isSecret ? "password" : "text"}
                        value={value}
                        placeholder={field.placeholder ?? ""}
                        onChange={(e) => setDraft(integration.slug, field.name, e.target.value)}
                        disabled={!isAdmin || busy}
                      />
                    )}
                  </div>
                );
              })}

              {dirty && <p>{es?"Guarda los cambios antes de probar.":"Save changes before testing."}</p>}
              {enabled && sample?.slug===integration.slug && <figure>
                <figcaption>{es?"Voz utilizada":"Voice used"}: {sample.voice}</figcaption>
                <audio controls src={sample.url}/>
              </figure>}
              {enabled && testResult ? (
                <p style={{ fontSize: 12.5, color: testResult.success ? "var(--v2-success)" : "var(--v2-danger)" }}>
                  {testResult.success ? "✓ " : "✗ "}{testResult.message}
                </p>
              ) : null}

              {isAdmin ? (
                <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
                  <button
                    className="v2-btn v2-btn-primary"
                    style={{ padding: "6px 12px", fontSize: 12.5 }}
                    onClick={() => void onSaveIntegration(integration)}
                    disabled={busy}
                  >
                    {enabled ? t("v2.save") : t("v2.enable")}
                  </button>
                  <button
                    className="v2-btn v2-btn-secondary"
                    style={{ padding: "6px 12px", fontSize: 12.5 }}
                    onClick={() => void onTestIntegration(integration)}
                    disabled={!enabled || dirty || busy}
                  >
                    {testIntegration.isPending ? t("v2.testing") : voice ? (es?"Comprobar instalación":"Check installation") : (es?"Verificar integración":"Check integration")}
                  </button>
                  {enabled && voice && getDraft(integration,"tts_enabled")==="true" && <>
                    {integration.slug==="voice-local" && <button disabled={dirty || busy} className="v2-btn v2-btn-secondary" onClick={()=>void listen(integration.slug,true)}>{es?"Instalar voz y generar muestra":"Install voice and generate sample"}</button>}
                    <button disabled={dirty || busy} className="v2-btn v2-btn-secondary" onClick={()=>void listen(integration.slug,false)}>{sampling ? t("v2.testing") : es?"Escuchar muestra":"Play sample"}</button>
                  </>}
                  {enabled ? (
                    <button
                      className="v2-btn v2-btn-danger"
                      style={{ padding: "6px 12px", fontSize: 12.5 }}
                      onClick={() => void onDisableIntegration(integration)}
                      disabled={busy}
                    >
                      {t("v2.disable")}
                    </button>
                  ) : null}
                  {enabled && integration.actions?.map((action) => (
                    <button
                      key={action.slug}
                      className="v2-btn v2-btn-secondary"
                      style={{ padding: "6px 12px", fontSize: 12.5 }}
                      onClick={() => void onRunAction(integration, action.slug)}
                      disabled={runAction.isPending}
                    >
                      {action.label}
                    </button>
                  ))}
                </div>
              ) : null}
            </div>
          </section>
        );
      })}
      {(managedIntegrations ?? []).length === 0 ? (
        <div className="v2-empty">
          <p className="v2-empty-title">No integrations available</p>
          <p className="v2-empty-text">Managed integrations are configured in Settings → Integrations.</p>
        </div>
      ) : null}
    </div>
  );
}
