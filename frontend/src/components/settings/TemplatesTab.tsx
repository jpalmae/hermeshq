import { useState, type FormEvent } from "react";
import { useNavigate } from "react-router-dom";
import { useAgents } from "../../api/agents";
import { useNodes } from "../../api/nodes";
import { useCreateTemplate, useTemplateActions, useTemplates, type AgentTemplate } from "../../api/templates";
import { useI18n } from "../../lib/i18n";
import { extractErrorMessage } from "../../v2/toast";
import type { Agent } from "../../types/api";

function preset(a: Agent): Partial<Agent> {
  const keys = [
    "run_mode",
    "runtime_type",
    "runtime_profile",
    "pi_config",
    "permission_policy_id",
    "permission_policy_ids",
    "enabled_toolsets",
    "disabled_toolsets",
    "skills",
    "hermes_version",
    "system_prompt",
    "soul_md",
    "provider",
    "model",
    "base_url",
    "api_key_ref",
    "use_provider_default",
    "fallback_provider",
    "fallback_model",
    "fallback_base_url",
    "fallback_api_key_ref",
    "integration_configs",
    "team_tags",
  ];
  return Object.fromEntries(Object.entries(a).filter(([key]) => keys.includes(key)));
}

export function TemplatesTab() {
  const { locale, t } = useI18n();
  const es = locale === "es";
  const { data: agents } = useAgents();
  const { data: nodes } = useNodes();
  const { data: templates } = useTemplates();
  const save = useCreateTemplate();
  const { remove, deploy } = useTemplateActions();
  const navigate = useNavigate();
  const [editing, setEditing] = useState<AgentTemplate>();
  const [source, setSource] = useState("");
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [nodeId, setNodeId] = useState("");
  const [error, setError] = useState("");
  const node = nodeId || nodes?.[0]?.id;
  const fail = (e: unknown) => setError(extractErrorMessage(e, t("v2.saveFailed")));
  function edit(template?: AgentTemplate) {
    setEditing(template);
    setName(template?.name ?? "");
    setDescription(template?.description ?? "");
    setSource("");
    setNodeId(nodes?.find((n) => n.id === template?.config.node_id)?.id ?? "");
    setError("");
  }
  async function submit(event: FormEvent) {
    event.preventDefault();
    const agent = agents?.find((a) => a.id === source);
    const config = agent ? preset(agent) : (editing?.config ?? { run_mode: "hybrid", runtime_profile: "standard" });
    try {
      await save.mutateAsync({
        id: editing?.id,
        name,
        description,
        config: {
          ...config,
          node_id: node,
          name,
          friendly_name: name,
          slug: name.toLowerCase().replace(/\s+/g, "-"),
        },
      });
      edit();
    } catch (e) {
      fail(e);
    }
  }
  return (
    <section className="grid gap-6 xl:grid-cols-2">
      <form className="panel-frame p-6 space-y-4" onSubmit={submit}>
        <h2>{es ? "Plantillas de agente" : "Agent presets"}</h2>
        <label className="panel-field">
          {t("v2.name")}
          <input required value={name} onChange={(e) => setName(e.target.value)} />
        </label>
        <label className="panel-field">
          {t("v2.description")}
          <textarea value={description} onChange={(e) => setDescription(e.target.value)} />
        </label>
        <label className="panel-field">
          {es ? "Copiar configuración de" : "Copy settings from"}
          <select value={source} onChange={(e) => setSource(e.target.value)}>
            <option value="">{editing ? t("v2.current") : "Standard"}</option>
            {agents?.map((a) => (
              <option key={a.id} value={a.id}>
                {a.friendly_name || a.name}
              </option>
            ))}
          </select>
        </label>
        <label className="panel-field">
          {es ? "Nodo de destino para guardar o crear" : "Target node for saving or creating"}
          <select required value={node ?? ""} onChange={(e) => setNodeId(e.target.value)}>
            {nodes?.map((n) => (
              <option key={n.id} value={n.id}>
                {n.name}
              </option>
            ))}
          </select>
        </label>
        <button className="panel-button-primary" disabled={!node || !name.trim() || save.isPending}>
          {es ? "Guardar plantilla" : "Save template"}
        </button>
        {editing && (
          <button type="button" onClick={() => edit()}>
            {t("v2.cancel")}
          </button>
        )}
        {error && <p role="alert">{error}</p>}
      </form>
      <div className="panel-frame p-6 space-y-4">
        {templates?.map((item) => (
          <article key={item.id}>
            <strong>{item.name}</strong>
            <p>{item.description}</p>
            <p>
              {item.config.runtime_type || "hermes"} · {item.config.runtime_profile || "standard"} · {item.config.model}
            </p>
            <button className="panel-button-secondary" onClick={() => edit(item)}>
              {t("v2.edit")}
            </button>
            <button
              className="panel-button-secondary"
              disabled={!node || deploy.isPending}
              onClick={() => {
                const next = window.prompt(es ? "Nombre del nuevo agente" : "New agent name", item.name)?.trim();
                if (next && node)
                  deploy.mutate(
                    { id: item.id, name: next, node },
                    {
                      onSuccess: (a) => navigate(`${window.location.pathname.startsWith("/v2/") ? "/v2" : ""}/agents/${a.id}`),
                      onError: fail,
                    },
                  );
              }}
            >
              {es ? "Crear desde plantilla" : "Create from template"}
            </button>
            <button
              className="panel-button-secondary"
              disabled={remove.isPending}
              onClick={() => {
                if (window.confirm(`${t("v2.delete")} ${item.name}?`))
                  remove.mutate(item.id, { onError: fail, onSuccess: () => edit() });
              }}
            >
              {t("v2.delete")}
            </button>
          </article>
        ))}
      </div>
    </section>
  );
}

export default TemplatesTab;
