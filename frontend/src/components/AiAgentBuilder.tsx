import { useEffect, useRef, useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { isAxiosError } from "axios";
import { Link } from "react-router-dom";
import {
  createBuilderSession,
  finalizeAgent,
  sendBuilderMessage,
  type AgentBuilderTurn,
  type AgentDraft,
} from "../api/agentBuilder";
import { useNodes } from "../api/nodes";
import { usePermissionPolicies } from "../api/permissionPolicies";
import { useProviders } from "../api/providers";
import { useSettings } from "../api/settings";
import { useI18n } from "../lib/i18n";
import { useBuilderVoice } from "../v2/useBuilderVoice";
import { v2toast } from "../v2/toast";
import { MarkdownText } from "./MarkdownText";

const templates = [
  ["Soporte al cliente", "Customer support", "Responde preguntas sobre el producto y deriva los casos complejos a una persona.", "Answer product questions and escalate complex cases to a person."],
  ["Resumen de noticias", "News digest", "Resume las noticias del día sobre energía y prepara un boletín para Telegram.", "Summarize today’s energy news and prepare a Telegram bulletin."],
  ["Asistente administrativo", "Office assistant", "Organiza mi calendario, resume mi correo de Microsoft 365 y consulta SharePoint.", "Organize my calendar, summarize Microsoft 365 mail and search SharePoint."],
  ["Análisis de datos", "Data analysis", "Analiza archivos CSV y Excel. Explica tendencias y prepara informes con gráficos.", "Analyze CSV and Excel files. Explain trends and prepare reports with charts."],
  ["Estado de la red", "Network health", "Revisa los informes de disponibilidad de nuestra red y resume las incidencias.", "Review our network availability reports and summarize incidents."],
  ["Gestión de tareas", "Task management", "Delega trabajo al equipo y prepara un resumen de resultados y bloqueos.", "Delegate work to the team and summarize outcomes and blockers."],
];

type Session = {
  id: string;
  messages: { request: string; reply: string }[];
  turn: AgentBuilderTurn | null;
  provider: string;
  node: string;
};

const empty: Session = { id: "", messages: [], turn: null, provider: "", node: "" };

function restore(key: string): Session {
  try {
    const saved = JSON.parse(sessionStorage.getItem(key) ?? "null");
    if (saved?.id && Array.isArray(saved.messages) && saved.turn?.draft) return saved;
  } catch {
    return empty;
  }
  return empty;
}

function errorCode(error: unknown): string {
  const detail = isAxiosError(error) && error.response?.data?.detail;
  return typeof detail === "string" ? detail : "";
}

function errorMessage(error: unknown, es: boolean) {
  const code = errorCode(error);
  if (code === "builder_expired" || code === "builder_model_changed")
    return es ? "La sesión o el modelo cambió. Envía un mensaje para revisar el borrador guardado." : "Session or model changed. Send a message to review the saved draft.";
  if (code === "builder_provider")
    return es ? "Elige un proveedor habilitado con URL, clave y modelo para chat." : "Choose an enabled provider with a chat endpoint, key and model.";
  if (code === "builder_invalid_draft")
    return es ? "El modelo no devolvió un borrador válido. Reintenta o cambia de proveedor." : "The model returned an invalid draft. Retry or change provider.";
  if (code.startsWith("builder_model_")) {
    const status = code.slice("builder_model_".length);
    return es ? `El proveedor respondió HTTP ${status}. Revisa la clave y la disponibilidad del modelo o cambia de proveedor.` : `Provider returned HTTP ${status}. Check the key and model availability or switch providers.`;
  }
  if (code === "builder_node") return es ? "Selecciona un nodo en línea." : "Select an online node.";
  if (code === "builder_busy") return es ? "Hay una solicitud en curso. Reintenta al terminar." : "A request is in progress. Retry when it finishes.";
  if (code === "builder_finished") return es ? "Ya se creó el agente. Inicia una sesión nueva." : "The agent has already been created. Start a new session.";
  if (isAxiosError(error) && error.response?.status === 409)
    return es ? "Ya existe un agente con ese nombre. Elige otro." : "An agent with that name already exists. Choose another name.";
  if (isAxiosError(error) && error.response?.status === 422)
    return es ? "Revisa los campos y la política del borrador." : "Check the draft fields and policy.";
  return es ? "No se completó la solicitud. Revisa la conexión e inténtalo de nuevo." : "Request failed. Check the connection and try again.";
}

export function AiAgentBuilder({ userId, onCreated }: { userId: string; onCreated: (id: string) => void }) {
  const { t, locale } = useI18n();
  const es = locale === "es";
  const key = `hermeshq.builder.v2.${userId}`;
  const [session, setSession] = useState(() => restore(key));
  const [input, setInput] = useState("");
  const [error, setError] = useState("");
  const [thinking, setThinking] = useState(false);
  const request = useRef<AbortController | null>(null);
  const history = useRef<HTMLDivElement>(null);
  const client = useQueryClient();
  const providers = useProviders();
  const settings = useSettings();
  const policies = usePermissionPolicies();
  const nodes = useNodes();
  const voice = useBuilderVoice(es, text => setInput(prev => [prev.trim(), text].filter(Boolean).join(" ")));
  const { turn, messages, provider } = session;
  const draft = turn?.draft;
  const online = (nodes.data ?? []).filter(n => n.status === "online");
  const node = session.node || online[0]?.id;
  const presets = (providers.data ?? []).filter(p => p.enabled && p.api_key_ref && p.default_model && p.base_url);
  const prepared = !provider || presets.some(p => p.slug === provider);
  const ready = turn?.ready_to_create && draft?.friendly_name?.trim() && draft.system_prompt?.trim();

  function save(next: Session) {
    setSession(next);
    try {
      if (next.id) sessionStorage.setItem(key, JSON.stringify(next));
      else sessionStorage.removeItem(key);
    } catch {
      setError(es ? "El navegador no permite guardar el borrador en la pestaña." : "Browser storage is unavailable for this tab.");
    }
  }

  useEffect(() => () => request.current?.abort(), []);
  useEffect(() => {
    if (history.current) history.current.scrollTop = history.current.scrollHeight;
  }, [messages.length, thinking]);

  function edit(values: Partial<AgentDraft>) {
    if (turn) save({ ...session, turn: { ...turn, draft: { ...turn.draft, ...values } } });
  }

  const create = useMutation({
    mutationFn: async () => {
      if (!draft || !ready) throw new Error();
      const { friendly_name, description, system_prompt, runtime_profile, runtime_type, permission_policy_id } = draft;
      return finalizeAgent(session.id, {
        friendly_name, description, system_prompt, runtime_profile, runtime_type, permission_policy_id, node_id: node,
        connectors: draft.connectors ?? [],
      });
    },
    onSuccess: result => {
      save(empty);
      for (const queryKey of [["agents"], ["dashboard"]]) void client.invalidateQueries({ queryKey });
      if (!result.started) v2toast.info(es ? "Agente creado. Revisa su estado e inícialo desde la ficha." : "Agent created. Check its status and start it from its page.");
      if (result.required_connectors.some(c => !c.installed || c.required_fields.length)) {
        v2toast.info(es ? "Hay conectores pendientes. Revisa Integraciones." : "Some connectors need setup. Check Integrations.");
      }
      onCreated(result.agent_id);
    },
    onError: err => setError(errorMessage(err, es)),
  });
  const busy = thinking || create.isPending || voice.status !== "idle";

  async function send(text: string) {
    text = text.trim();
    if (!prepared || busy || !text || text.length > 4000 || request.current) return;
    const controller = new AbortController();
    const { signal } = controller;
    request.current = controller;
    setError("");
    voice.reset();
    setThinking(true);
    setInput(text);
    try {
      let id = session.id || await createBuilderSession(signal);
      const payload = { text, locale, provider_slug: provider || null, draft };
      let next: AgentBuilderTurn;
      try {
        next = await sendBuilderMessage(id, payload, signal);
      } catch (err) {
        if (errorCode(err) !== "builder_expired") throw err;
        id = await createBuilderSession(signal);
        next = await sendBuilderMessage(id, payload, signal);
      }
      if (signal.aborted) return;
      save({ ...session, id, turn: next, messages: [...messages.slice(-19), { request: text, reply: next.assistant_text }] });
      setInput("");
      void voice.speak(next.assistant_text);
    } catch (err) {
      if (!signal.aborted) setError(errorMessage(err, es));
    } finally {
      if (request.current === controller) {
        request.current = null;
        setThinking(false);
      }
    }
  }

  function reset() {
    request.current?.abort();
    request.current = null;
    voice.reset();
    setThinking(false);
    setError("");
    setInput("");
    save(empty);
  }

  const recording = voice.status === "recording";
  const micLabel = recording ? (es ? "Detener grabación" : "Stop recording")
    : voice.status === "transcribing" ? (es ? "Transcribiendo…" : "Transcribing…")
    : (es ? "Dictar" : "Dictate");

  return (
    <div className="v2-builder">
      <div className="builder-toolbar">
        <label className="v2-field">
          <span className="v2-field-label">{es ? "Modelo del constructor y del agente" : "Builder and agent model"}</span>
          <select className="v2-select" value={provider} disabled={busy} onChange={e => {
            setError("");
            save({ ...session, provider: e.target.value, turn: turn && { ...turn, ready_to_create: false } });
          }}>
            <option value="">{es ? "Predeterminado" : "Instance default"} · {settings.data?.default_model || (es ? "sin modelo" : "no model")}</option>
            {presets.map(p => <option key={p.slug} value={p.slug}>{p.name} · {p.default_model}</option>)}
          </select>
        </label>
        <Link to="/v2/settings?tab=providers">{es ? "Proveedores" : "Providers"}</Link>
        <button className="v2-btn" disabled={create.isPending} onClick={reset}>{es ? "Nueva sesión" : "New session"}</button>
        <Link className="v2-btn" to="/v2/agents">← {t("nav.agents")}</Link>
      </div>
      {!prepared && <p role="alert">{es ? "El proveedor guardado no está disponible. Elige otro." : "Saved provider unavailable. Choose another."}</p>}
      <section className="v2-card builder-chat">
        <div ref={history} className="builder-history" role="log" aria-label={es ? "Conversación" : "Conversation"}>
          {!messages.length && !thinking && <>
            <h2 className="v2-card-title">{t("agentBuilder.welcome")}</h2>
            <div className="builder-examples">
              {templates.map(([name, title, prompt, example]) => (
                <button key={name} disabled={busy || !prepared} onClick={() => void send(es ? prompt : example)}>
                  <strong>{es ? name : title}</strong>
                  <span>{es ? prompt : example}</span>
                </button>
              ))}
            </div>
          </>}
          {messages.map(({ request, reply }, i) => (
            <div key={i}>
              <p className="builder-request">{request}</p>
              <MarkdownText>{reply}</MarkdownText>
            </div>
          ))}
          {thinking && <p role="status">{es ? "Preparando el borrador…" : "Preparing draft…"}</p>}
        </div>
        <form onSubmit={e => { e.preventDefault(); void send(input); }}>
          <textarea
            aria-label={t("agentBuilder.welcome")} className="v2-textarea" rows={3} maxLength={4000}
            placeholder={t("agentBuilder.placeholder")} value={input} disabled={busy}
            onChange={e => setInput(e.target.value)}
            onKeyDown={e => {
              if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
                e.preventDefault();
                void send(input);
              }
            }}
          />
          {voice.config?.stt && !voice.supported && <p>{es ? "Para dictar, usa HTTPS y un navegador compatible." : "Dictation requires HTTPS and a compatible browser."}</p>}
          <div className="builder-actions">
            {voice.config?.stt && voice.supported && (
              <button type="button" className="v2-btn" aria-pressed={recording} disabled={busy && !recording} onClick={() => void voice.record()}>{micLabel}</button>
            )}
            {voice.config?.tts && (
              <button type="button" className="v2-btn" aria-pressed={voice.readAloud} disabled={busy} onClick={voice.togglePlayback}>
                {es ? "Leer en voz alta" : "Read aloud"}
              </button>
            )}
            <button type="submit" className="v2-btn v2-btn-primary" disabled={busy || !prepared || !input.trim() || input.length > 4000}>{t("v2.send")}</button>
          </div>
          {input.length > 4000 && <p role="alert">{es ? "Máximo 4000 caracteres." : "Maximum 4000 characters."}</p>}
          {voice.error && <p role="alert">{voice.error}</p>}
          {error && <p role="alert">{error}</p>}
        </form>
      </section>
      <aside className="v2-card builder-draft">
        <h2 className="v2-card-title">{t("agentBuilder.draftTitle")}</h2>
        {!turn || (!draft?.friendly_name && !draft?.system_prompt) ? (
          <p>{es ? "Elige un ejemplo o escribe tu objetivo. Aquí podrás revisar las instrucciones, el motor y los permisos antes de crear el agente." : "Choose an example or describe your goal. Review instructions, engine and permissions here before creating the agent."}</p>
        ) : (
          <fieldset disabled={busy}>
            <label>{t("v2.name")}
              <input className="v2-input" maxLength={128} value={draft.friendly_name ?? ""} onChange={e => edit({ friendly_name: e.target.value })} />
            </label>
            <label>{t("v2.description")}
              <textarea className="v2-textarea" maxLength={4000} rows={2} value={draft.description ?? ""} onChange={e => edit({ description: e.target.value })} />
            </label>
            <label>{es ? "Instrucciones" : "Instructions"}
              <textarea className="v2-textarea" maxLength={16000} rows={6} value={draft.system_prompt ?? ""} onChange={e => edit({ system_prompt: e.target.value })} />
            </label>
            <div className="builder-options">
              <label>{es ? "Motor" : "Engine"}
                <select className="v2-select" value={draft.runtime_type} onChange={e => edit({ runtime_type: e.target.value as AgentDraft["runtime_type"] })}>
                  <option value="hermes">Hermes</option><option value="pi">Pi</option>
                </select>
              </label>
              <label>{t("v2.profile")}
                <select className="v2-select" value={draft.runtime_profile} onChange={e => edit({ runtime_profile: e.target.value as AgentDraft["runtime_profile"] })}>
                  <option value="standard">{t("v2.standard")}</option>
                  <option value="technical">{t("v2.technical")}</option>
                  <option value="security">{es ? "Seguridad" : "Security"}</option>
                </select>
              </label>
            </div>
            <label>{es ? "Política de permisos" : "Permission policy"}
              <select className="v2-select" value={draft.permission_policy_id ?? ""} onChange={e => edit({ permission_policy_id: e.target.value || null })}>
                <option value="">{es ? "Sin política · lista de la instalación" : "No policy · installation list"}</option>
                {policies.data?.map(p => <option key={p.id} value={p.id}>{p.name}</option>)}
              </select>
            </label>
            <label>{t("v2.node")}
              <select className="v2-select" value={node ?? ""} onChange={e => save({ ...session, node: e.target.value })}>
                {online.map(n => <option key={n.id} value={n.id}>{n.name}</option>)}
              </select>
            </label>
            {!online.some(n => n.id === node) && <p role="alert">{t("v2.noComputeNode")}</p>}
            {turn.required_connectors?.length > 0 && <>
              <h3>{t("agentBuilder.connectorsTitle")}</h3>
              {turn.required_connectors.map(c => {
                const action = c.installed
                  ? (es ? "Instalado · verificar en el agente" : "Installed · verify on agent")
                  : (es ? "Pendiente de instalación" : "Installation required");
                const text = `${c.name} · ${action}${c.required_fields.length ? ": " + c.required_fields.join(", ") : ""}`;
                const selected = draft.connectors ?? [];
                return <div key={c.slug}>
                  <label className="builder-connector">
                    <input type="checkbox" checked={selected.includes(c.slug)} onChange={e => edit({
                      connectors: e.target.checked ? [...selected, c.slug] : selected.filter(slug => slug !== c.slug),
                    })} />
                    {text}
                  </label>
                  {!c.installed && <button className="v2-btn" onClick={async () => {
                    try {
                      await navigator.clipboard.writeText(`${text} · ${c.admin_instructions}`);
                      v2toast.success(es ? "Instrucciones copiadas" : "Instructions copied");
                    } catch {
                      setError(es ? "No se pudo copiar. Selecciona el texto." : "Could not copy. Select the text instead.");
                    }
                  }}>{es ? "Copiar instrucciones" : "Copy instructions"}</button>}
                </div>;
              })}
              <Link to="/v2/settings?tab=integrations">{es ? "Revisar integraciones" : "Review integrations"} →</Link>
            </>}
            {!turn.ready_to_create && <p>{es ? "Envía un mensaje para actualizar el borrador con el modelo seleccionado." : "Send a message to update the draft with the selected model."}</p>}
            <button className="v2-btn v2-btn-primary" disabled={!ready || !prepared || !online.some(n => n.id === node)} onClick={() => { setError(""); create.mutate(); }}>
              {create.isPending ? t("agentBuilder.creating") : t("agentBuilder.createButton")}
            </button>
          </fieldset>
        )}
      </aside>
    </div>
  );
}
