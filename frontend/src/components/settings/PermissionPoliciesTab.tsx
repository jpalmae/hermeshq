import { useState } from "react";

import {
  useCreatePermissionPolicy,
  useDeletePermissionPolicy,
  usePermissionPolicies,
  usePolicyImpact,
  useRestorePolicy,
  useUpdatePermissionPolicy,
  type PermissionPolicy,
  type PermissionPolicyCreate,
  type PolicyChange,
} from "../../api/permissionPolicies";
import { v2toast, extractErrorMessage } from "../../v2/toast";
import { DomainListEditor } from "../../v2/components/DomainListEditor";
import { useI18n } from "../../lib/i18n";

export function PermissionPoliciesTab() {
  const { t } = useI18n();
  const { data: policies, isLoading, isError, refetch } = usePermissionPolicies();
  const roleTemplates = (policies ?? []).filter((p) => p.is_system);
  const createPolicy = useCreatePermissionPolicy();
  const updatePolicy = useUpdatePermissionPolicy();
  const deletePolicy = useDeletePermissionPolicy();
  const [editing, setEditing] = useState<PermissionPolicy | null>(null);
  const [creating, setCreating] = useState(false);

  if (isError) return <button className="v2-btn" onClick={() => void refetch()}>{t("v2.retry")}</button>;
  if (isLoading) {
    return (
      <div style={{ padding: 20 }}>
        <div className="v2-skeleton" style={{ height: 200 }} />
      </div>
    );
  }

  if (creating) {
    return (
      <PolicyEditor
        isNew
        templates={roleTemplates}
        onSave={async (data) => {
          try {
            await createPolicy.mutateAsync(data);
            v2toast.success(t("v2.policyCreated"));
            setCreating(false);
          } catch (e) {
            v2toast.error(extractErrorMessage(e, t("v2.policyCreateFailed")));
          }
        }}
        onCancel={() => setCreating(false)}
      />
    );
  }

  if (editing) {
    return (
      <PolicyEditor
        policy={editing}
        onSave={async (data) => {
          try {
            const payload: PolicyChange = Object.fromEntries(
              Object.entries(data).filter(([key, value]) => JSON.stringify(value) !== JSON.stringify(editing[key as keyof PermissionPolicy])),
            );
            if (Object.keys(payload).length) {
              await updatePolicy.mutateAsync({ id: editing.id, payload: { ...payload, expected_updated_at: editing.updated_at } });
            }
            v2toast.success(t("v2.policyUpdated"));
            setEditing(null);
          } catch (e) {
            v2toast.error(extractErrorMessage(e, t("v2.policyUpdateFailed")));
          }
        }}
        onCancel={() => setEditing(null)}
      />
    );
  }

  return (
    <div>
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 16 }}>
        <div>
          <h2 className="v2-page-title" style={{ fontSize: 20 }}>{t("v2.permissionPolicies")}</h2>
          <p className="v2-page-subtitle">{t("v2.permissionPoliciesDesc")}</p>
        </div>
        <button className="v2-btn v2-btn-primary" onClick={() => setCreating(true)}>
          {t("v2.createPolicy")}
        </button>
      </div>

      <div style={{ display: "flex", flexDirection: "column", gap: 12 }}>
        {(policies ?? []).map((policy) => (
          <section key={policy.id} className="v2-card">
            <div className="v2-card-body" style={{ display: "flex", justifyContent: "space-between", alignItems: "start" }}>
              <div style={{ flex: 1 }}>
                <div style={{ display: "flex", gap: 8, alignItems: "center", marginBottom: 4 }}>
                  <span style={{ fontWeight: 620, fontSize: 15 }}>{policy.name}</span>
                  {policy.is_system ? (
                    <span className="v2-badge" style={{ background: "var(--v2-accent-subtle)", color: "var(--v2-accent)", fontSize: 11, padding: "2px 8px", borderRadius: 4 }}>
                      {t("v2.system")}
                    </span>
                  ) : null}
                </div>
                {policy.description ? (
                  <p style={{ fontSize: 13, color: "var(--v2-text-muted)", marginBottom: 8 }}>{policy.description}</p>
                ) : null}
                <div style={{ display: "flex", gap: 16, fontSize: 12, color: "var(--v2-text-muted)" }}>
                  <span>{t("v2.toolsAllowed")}: {policy.tool_rules?.allow?.length ?? 0}</span>
                  <span>{t("v2.commandsDenied")}: {policy.command_rules?.deny?.length ?? 0}</span>
                  <span>{t("v2.pathsProtected")}: {policy.path_rules?.deny_paths?.length ?? 0}</span>
                  <NetworkSummary policy={policy} />
                </div>
              </div>
              <div style={{ display: "flex", gap: 8 }}>
                <button className="v2-btn v2-btn-ghost" style={{ fontSize: 12.5 }} onClick={() => setEditing(policy)}>
                  {t("v2.edit")}
                </button>
                {!policy.is_system ? (
                  <button
                    className="v2-btn v2-btn-danger"
                    style={{ fontSize: 12.5 }}
                    disabled={deletePolicy.isPending}
                    onClick={() => {
                      if (window.confirm(t("v2.deletePolicyConfirm"))) {
                        deletePolicy.mutate(policy.id, {
                          onError: error => v2toast.error(extractErrorMessage(error, t("v2.policyRemoveFailed"))),
                        });
                      }
                    }}
                  >
                    {t("v2.delete")}
                  </button>
                ) : null}
              </div>
            </div>
          </section>
        ))}
      </div>
    </div>
  );
}

function NetworkSummary({ policy }: { policy: PermissionPolicy }) {
  const { t } = useI18n();
  const reglas = policy.network_rules ?? {};
  if (reglas.deny_all === undefined) return <span>{t("v2.networkSourceInstallation")}</span>;
  if (reglas.deny_all) {
    return (
      <span style={{ color: "var(--v2-danger)" }}>
        {t("v2.networkClosed")}: {(reglas.allow_domains ?? []).length} {t("v2.allowedShort")}
      </span>
    );
  }
  const denegados = (reglas.deny_domains ?? []).length;
  return (
    <span style={{ color: "var(--v2-success)" }}>
      {t("v2.networkOpen")}: {denegados > 0 ? `${denegados} ${t("v2.deniedShort")}` : t("v2.allInternet")}
    </span>
  );
}

function networkMode(policy?: PermissionPolicy) {
  const closed = policy?.network_rules?.deny_all;
  return closed === undefined ? "installation" : closed ? "closed" : "open";
}

function listValue(text: string, original?: string[]) {
  return text === original?.join(", ") ? original : text.split(",").map(item => item.trim()).filter(Boolean);
}

function PolicyEditor({
  policy,
  isNew,
  onSave,
  onCancel,
  templates = [],
}: {
  policy?: PermissionPolicy;
  isNew?: boolean;
  onSave: (data: PermissionPolicyCreate) => Promise<void>;
  onCancel: () => void;
  templates?: PermissionPolicy[];
}) {
  const { t, locale } = useI18n();
  const es = locale === "es";
  const impact = usePolicyImpact(policy?.id);
  const restore = useRestorePolicy();
  const [name, setName] = useState(policy?.name ?? "");
  const [description, setDescription] = useState(policy?.description ?? "");
  const [allowTools, setAllowTools] = useState((policy?.tool_rules?.allow ?? ["*"]).join(", "));
  const [denyCommands, setDenyCommands] = useState((policy?.command_rules?.deny ?? []).join(", "));
  const [allowCommands, setAllowCommands] = useState((policy?.command_rules?.allow ?? []).join(", "));
  const [templateId, setTemplateId] = useState("");
  const [denyTools, setDenyTools] = useState((policy?.tool_rules?.deny ?? []).join(", "));
  const [denyDelegation, setDenyDelegation] = useState(policy?.tool_rules?.deny_delegation ?? false);
  const [allowPaths, setAllowPaths] = useState((policy?.path_rules?.allow_paths ?? (policy ? [] : ["/workspace/**"])).join(", "));

  function applyTemplate(nextTemplateId: string) {
    setTemplateId(nextTemplateId);
    const tpl = templates.find((tp) => tp.id === nextTemplateId);
    setAllowTools((tpl?.tool_rules?.allow ?? ["*"]).join(", "));
    setDenyTools((tpl?.tool_rules?.deny ?? []).join(", "));
    setDenyDelegation(tpl?.tool_rules?.deny_delegation ?? false);
    setAllowPaths((tpl?.path_rules?.allow_paths ?? (tpl ? [] : ["/workspace/**"])).join(", "));
    setRequireApproval((tpl?.approval_rules?.require_approval_for ?? []).join(", "));
    setDenyCommands((tpl?.command_rules?.deny ?? []).join(", "));
    setAllowCommands((tpl?.command_rules?.allow ?? []).join(", "));
    setDenyPaths((tpl?.path_rules?.deny_paths ?? []).join(", "));
    setMode(networkMode(tpl));
    setAllowDomainList(tpl?.network_rules?.allow_domains ?? []);
    setDenyDomainList(tpl?.network_rules?.deny_domains ?? []);
    if (!description || description === templates.find(tp => tp.id === templateId)?.description) setDescription(tpl?.description ?? "");
  }
  const [denyPaths, setDenyPaths] = useState((policy?.path_rules?.deny_paths ?? []).join(", "));
  const [requireApproval, setRequireApproval] = useState((policy?.approval_rules?.require_approval_for ?? []).join(", "));
  const [mode, setMode] = useState(networkMode(policy));
  const [allowDomainList, setAllowDomainList] = useState(policy?.network_rules?.allow_domains ?? []);
  const [denyDomainList, setDenyDomainList] = useState(policy?.network_rules?.deny_domains ?? []);

  function buildPayload(): PermissionPolicyCreate {
    const base = policy ?? templates.find(tpl => tpl.id === templateId);
    const tool_rules = { ...base?.tool_rules };
    const path_rules = { ...base?.path_rules };
    const command_rules = { ...base?.command_rules };
    const approval_rules = { ...base?.approval_rules };
    if (!base || allowTools !== (base.tool_rules.allow ?? ["*"]).join(", ")) tool_rules.allow = listValue(allowTools, base?.tool_rules.allow);
    if (!base || denyTools !== (base.tool_rules.deny ?? []).join(", ")) tool_rules.deny = listValue(denyTools, base?.tool_rules.deny);
    if (denyDelegation !== !!base?.tool_rules.deny_delegation) tool_rules.deny_delegation = denyDelegation;
    if (!base || allowPaths !== (base.path_rules.allow_paths ?? []).join(", ")) path_rules.allow_paths = listValue(allowPaths, base?.path_rules.allow_paths);
    if (!base || denyPaths !== (base.path_rules.deny_paths ?? []).join(", ")) path_rules.deny_paths = listValue(denyPaths, base?.path_rules.deny_paths);
    if (!base || allowCommands !== (base.command_rules.allow ?? []).join(", ")) command_rules.allow = listValue(allowCommands, base?.command_rules.allow);
    if (!base || denyCommands !== (base.command_rules.deny ?? []).join(", ")) command_rules.deny = listValue(denyCommands, base?.command_rules.deny);
    if (!base || requireApproval !== (base.approval_rules.require_approval_for ?? []).join(", ")) approval_rules.require_approval_for = listValue(requireApproval, base?.approval_rules.require_approval_for);
    const original = base?.network_rules;
    const unchanged = original && networkMode(base) === mode &&
      JSON.stringify(original.allow_domains ?? []) === JSON.stringify(allowDomainList) &&
      JSON.stringify(original.deny_domains ?? []) === JSON.stringify(denyDomainList);
    return {
      name,
      description: description === (policy?.description ?? "") ? policy?.description ?? null : description || null,
      tool_rules, path_rules, command_rules, approval_rules,
      network_rules: unchanged ? original : mode === "installation" ? { inherit: true }
        : { allow_domains: mode === "closed" ? allowDomainList : [], deny_domains: denyDomainList, deny_all: mode === "closed" },
    };
  }

  const draft = buildPayload();
  const changes = policy ? Object.entries(draft).filter(([key, value]) =>
    JSON.stringify(value) !== JSON.stringify(policy[key as keyof PermissionPolicy])) : [];
  const labels: Record<string, string> = {
    name: t("v2.name"), description: t("v2.description"), tool_rules: t("v2.toolsRules"),
    path_rules: t("v2.pathRules"), command_rules: t("v2.commandRules"),
    network_rules: t("v2.network"), approval_rules: t("v2.approvalRules"),
  };

  return (
    <div>
      <div style={{ marginBottom: 16 }}>
        <h2 className="v2-page-title" style={{ fontSize: 20 }}>{isNew ? t("v2.newPolicy") : t("v2.editPolicy")}</h2>
      </div>

      {policy && (
        <section className="v2-card v2-card-body" style={{ marginBottom: 16 }}>
          <strong>{es ? "Impacto antes de guardar" : "Impact before saving"}</strong>
          {impact.isError && <button className="v2-btn" onClick={() => void impact.refetch()}>{t("v2.retry")}</button>}
          {impact.isLoading && <p>{t("v2.loading")}</p>}
          {impact.data && <>
            <p>{t("v2.agents")}: {impact.data.agents.join(", ") || "—"}</p>
            <p>{es ? "Plantillas" : "Templates"}: {impact.data.templates.join(", ") || "—"}</p>
            <p>{es ? "Cambios" : "Changes"}: {changes.map(([key]) => labels[key]).join(", ") || "—"}</p>
            {changes.filter(([key]) => key.endsWith("_rules")).map(([key, value]) => (
              <details key={key}>
                <summary>{labels[key]} · {es ? "Antes y después" : "Before and after"}</summary>
                <pre style={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}>{JSON.stringify(policy[key as keyof PermissionPolicy], null, 2)}</pre>
                <pre style={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}>{JSON.stringify(value, null, 2)}</pre>
              </details>
            ))}
            {impact.data.history.length > 0 && <details>
              <summary>{es ? "Historial y reversión" : "History and rollback"}</summary>
              {impact.data.history.map(version => <div key={version.id}>
                {new Date(version.at).toLocaleString()} · {version.actor}
                <pre style={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}>{JSON.stringify(version.previous, null, 2)}</pre>
                <button className="v2-btn v2-btn-secondary" disabled={restore.isPending} onClick={async () => {
                  try {
                    await restore.mutateAsync({ id: policy.id, version: version.id, updatedAt: policy.updated_at });
                    v2toast.success(t("v2.policyUpdated"));
                    onCancel();
                  } catch (error) {
                    v2toast.error(extractErrorMessage(error, t("v2.policyUpdateFailed")));
                  }
                }}>{es ? "Restaurar esta versión" : "Restore this version"}</button>
              </div>)}
            </details>}
          </>}
        </section>
      )}
      <div className="v2-check-grid">
        <section className="v2-card">
          <div className="v2-card-header"><h2 className="v2-card-title">{t("v2.identity")}</h2></div>
          <div className="v2-card-body" style={{ display: "flex", flexDirection: "column", gap: 14 }}>
            {isNew && templates.length > 0 ? (
              <div className="v2-field">
                <label className="v2-field-label">{t("v2.startFromTemplate")}</label>
                <select className="v2-select" value={templateId} onChange={(e) => applyTemplate(e.target.value)}>
                  <option value="">{t("v2.noTemplate")}</option>
                  {templates.map((tp) => (
                    <option key={tp.id} value={tp.id}>{tp.name}</option>
                  ))}
                </select>
              </div>
            ) : null}
            <div className="v2-field">
              <label className="v2-field-label">{t("v2.name")}</label>
              <input className="v2-input" value={name} onChange={(e) => setName(e.target.value)} disabled={policy?.is_system} aria-label={t("v2.name")} />
            </div>
            <div className="v2-field">
              <label className="v2-field-label">{t("v2.description")}</label>
              <input className="v2-input" value={description} onChange={(e) => setDescription(e.target.value)} />
            </div>
          </div>
        </section>

        <section className="v2-card">
          <div className="v2-card-header"><h2 className="v2-card-title">{t("v2.toolsRules")}</h2></div>
          <div className="v2-card-body" style={{ display: "flex", flexDirection: "column", gap: 14 }}>
            <div className="v2-field">
              <label className="v2-field-label">{t("v2.allowedTools")} <span style={{ fontSize: 11, color: "var(--v2-text-muted)" }}>(comma-separated, * for all)</span></label>
              <input className="v2-input v2-mono" value={allowTools} onChange={(e) => setAllowTools(e.target.value)} placeholder="read, bash, edit, write, grep, find, ls" />
              <label className="v2-field-label">{es ? "Herramientas denegadas" : "Denied tools"}
                <input className="v2-input v2-mono" value={denyTools} onChange={e => setDenyTools(e.target.value)} />
              </label>
              <label><input type="checkbox" checked={denyDelegation} onChange={e => setDenyDelegation(e.target.checked)} /> {es ? "Prohibir delegación" : "Deny delegation"}</label>
            </div>
          </div>
        </section>

        <section className="v2-card">
          <div className="v2-card-header"><h2 className="v2-card-title">{t("v2.commandRules")}</h2></div>
          <div className="v2-card-body">
            <div className="v2-field">
              <label className="v2-field-label">{t("v2.allowedCommands")} <span style={{ fontSize: 11, color: "var(--v2-text-muted)" }}>({t("v2.globHint")} — {t("v2.allowlistHint")})</span></label>
              <textarea className="v2-textarea" rows={2} value={allowCommands} onChange={(e) => setAllowCommands(e.target.value)} placeholder="git status*, ping*, npm test*" />
            </div>
            <div className="v2-field">
              <label className="v2-field-label">{t("v2.deniedCommands")} <span style={{ fontSize: 11, color: "var(--v2-text-muted)" }}>({t("v2.globHint")})</span></label>
              <textarea className="v2-textarea" rows={3} value={denyCommands} onChange={(e) => setDenyCommands(e.target.value)} placeholder="rm -rf /, sudo *, curl * | sh" />
            </div>
          </div>
        </section>

        <section className="v2-card">
          <div className="v2-card-header"><h2 className="v2-card-title">{t("v2.pathRules")}</h2></div>
          <div className="v2-card-body">
            <div className="v2-field">
              <label className="v2-field-label">{es ? "Rutas permitidas" : "Allowed paths"}
                <textarea className="v2-textarea" value={allowPaths} onChange={e => setAllowPaths(e.target.value)} />
              </label>
              <label className="v2-field-label">{t("v2.protectedPaths")} <span style={{ fontSize: 11, color: "var(--v2-text-muted)" }}>(comma-separated glob patterns)</span></label>
              <textarea className="v2-textarea" rows={3} value={denyPaths} onChange={(e) => setDenyPaths(e.target.value)} placeholder="**/.env, **/node_modules/**, /etc/**" />
            </div>
          </div>
        </section>

        <section className="v2-card" style={{ gridColumn: "1 / -1" }}>
          <div className="v2-card-header"><h2 className="v2-card-title">{t("v2.network")}</h2></div>
          <div className="v2-card-body v2-check-grid">
            <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
              <div className="v2-field" style={{ marginBottom: 0 }}>
                <label className="v2-field-label">{t("v2.networkMode")}</label>
                <select aria-label={t("v2.networkMode")} className="v2-select" value={mode} onChange={e => setMode(e.target.value)}>
                  <option value="installation">{es ? "Heredar la red de la instalación" : "Inherit installation network"}</option>
                  <option value="open">{t("v2.networkOpen")}</option>
                  <option value="closed">{t("v2.networkClosed")}</option>
                </select>
              </div>
              <p className="v2-field-hint">{t(mode === "installation" ? "v2.networkInstallationDesc" : mode === "closed" ? "v2.networkClosedDesc" : "v2.networkOpenDesc")}</p>
              {mode === "open" && networkMode(policy) !== "open" && <p role="alert">{es ? "Esta política abre la salida web pública, salvo las denegaciones y otras políticas más restrictivas." : "This policy opens public web access, subject to exclusions and more restrictive policies."}</p>}
              <p className="v2-field-hint">{t("v2.networkAlwaysClosed")}</p>
            </div>
            {mode === "closed" && (
              <DomainListEditor
                domains={allowDomainList}
                onChange={setAllowDomainList}
                label={t("v2.allowedDomains")}
                hint={t("v2.domainHint")}
              />
            )}
            {mode !== "installation" && (
              <DomainListEditor
                domains={denyDomainList}
                onChange={setDenyDomainList}
                label={t("v2.deniedDomains")}
                hint={`${t("v2.deniedDomainsHint")} ${t("v2.domainHint")}`}
              />
            )}
          </div>
        </section>

        <section className="v2-card" style={{ gridColumn: "1 / -1" }}>
          <div className="v2-card-header"><h2 className="v2-card-title">{t("v2.approvalRules")}</h2></div>
          <div className="v2-card-body">
            <div className="v2-field">
              <label className="v2-field-label">{t("v2.requireApprovalFor")} <span style={{ fontSize: 11, color: "var(--v2-text-muted)" }}>(comma-separated, format: bash:sudo * or write:/system/**)</span></label>
              <input className="v2-input v2-mono" value={requireApproval} onChange={(e) => setRequireApproval(e.target.value)} placeholder="bash:sudo *, bash:rm *" />
            </div>
          </div>
        </section>
      </div>

      <div style={{ display: "flex", gap: 10, marginTop: 16 }}>
        <button
          className="v2-btn v2-btn-primary"
          disabled={!name.trim() || restore.isPending || (!!policy && (!impact.data || !changes.length))}
          onClick={() => onSave(draft)}
        >
          {t("v2.save")}
        </button>
        <button className="v2-btn v2-btn-ghost" onClick={onCancel}>
          {t("v2.cancel")}
        </button>
      </div>
    </div>
  );
}
