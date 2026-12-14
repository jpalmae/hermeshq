import { Link } from "react-router-dom";
import { useAgentAction, useUpdateAgent } from "../../api/agents";
import type { AgentMapData, MapView } from "../../api/agentMap";
import { useI18n } from "../../lib/i18n";
import { useSessionStore } from "../../stores/sessionStore";
import { extractErrorMessage, v2toast } from "../toast";
import { allowedSupervisors, nameOf, statusLabel, taskOwner, taskState, type Graph, type Item } from "./graph";

type DetailsProps = {
  item: Item;
  data: AgentMapData;
  graph: Graph;
  view: MapView;
  choose: (id: string) => void;
  edit: boolean;
  draft?: string;
  setDraft: (id: string | undefined) => void;
};

export function MapInspector({ item, data, graph, view, choose, edit, draft, setDraft }: DetailsProps) {
  const { locale, t } = useI18n();
  const es = locale === "es";
  const update = useUpdateAgent();
  const { agent, task } = item;
  const admin = useSessionStore(s => s.user?.role === "admin");
  const running = agent?.status === "running";
  const action = useAgentAction(running ? "stop" : "start");
  const candidates = edit && agent ? allowedSupervisors(data.agents, agent.id) : [];
  const supervisor = data.agents.find(a => a.id === agent?.supervisor_agent_id);
  const next = draft ?? supervisor?.id ?? "";
  const relations = graph.links.filter(l => l.source === item.id || l.target === item.id);
  async function changeStatus() {
    if (!agent) return;
    try {
      await action.mutateAsync(agent.id);
      v2toast.success(t(running ? "v2.agentStopped" : "v2.agentStarted", { name: nameOf(agent) }));
    } catch (error) {
      v2toast.error(extractErrorMessage(error, t(running ? "v2.failedToStop" : "v2.failedToStart")));
    }
  }
  async function save() {
    if (!edit || !agent || (next && !candidates.some(a => a.id === next))) return;
    try {
      await update.mutateAsync({ agentId: agent.id, payload: { supervisor_agent_id: next || null } });
      setDraft(undefined);
      v2toast.success(es ? "Jerarquía actualizada" : "Hierarchy updated");
    } catch (error) {
      v2toast.error(extractErrorMessage(error, es ? "No se pudo guardar" : "Could not save"));
    }
  }
  return (
    <aside className="map-inspector" aria-label={es ? "Detalle del mapa" : "Map details"}>
      <div className="map-line">
        <h3>{item.title}</h3>
        <button className="map-close" aria-label={es ? "Cerrar detalle" : "Close details"} onClick={() => choose("")}>×</button>
      </div>
      {task ? (
        <>
          <p>{item.channel} · {statusLabel(taskState(task), es)}</p>
          <p>{es ? "Responsable" : "Assignee"}: {taskOwner(item, es)}</p>
          {task.blocked_reason && <p className="map-note">{task.blocked_reason}</p>}
          {!!task.depends_on.length && <p>{es ? "Depende de" : "Depends on"} #{task.depends_on.join(", #")}</p>}
          {!!task.waiting_for.length && <p>{es ? "Espera a" : "Waiting for"} #{task.waiting_for.join(", #")}</p>}
          <Link className="v2-btn v2-btn-primary" to={`/v2/board?channel=${task.channel_id}&task=${task.id}`}>
            {es ? "Abrir en el tablero" : "Open on board"} →
          </Link>
        </>
      ) : agent && (
        <>
          <p>{statusLabel(agent.status, es)} · {agent.runtime_type.toUpperCase()}</p>
          <p>{es ? `${agent.running} en curso · ${agent.queued} en cola` : `${agent.running} running · ${agent.queued} queued`}</p>
          {!!agent.team_tags.length && <p>{agent.team_tags.join(" · ")}</p>}
          {view === "hierarchy" && <p>Supervisor: {supervisor ? nameOf(supervisor) : es ? "Sin supervisor visible" : "No visible supervisor"}</p>}
          {edit && (
            <div className="map-edit">
              <label htmlFor="map-parent">{es ? "Cambiar supervisor" : "Change supervisor"}</label>
              <select className="v2-select" id="map-parent" value={next} onChange={e => setDraft(e.target.value)}>
                <option value="">{es ? "Sin supervisor" : "No supervisor"}</option>
                {candidates.map(parent => <option value={parent.id} key={parent.id}>{nameOf(parent)}</option>)}
              </select>
              {next !== (supervisor?.id ?? "") && (
                <small>{es ? "El cambio afecta a la delegación y reinicia los canales de mensajería activos de este agente." :
                  "This changes delegation and restarts this agent’s active messaging channels."}</small>
              )}
              <button className="v2-btn v2-btn-primary" onClick={() => void save()}
                disabled={update.isPending || next === (supervisor?.id ?? "") || (!!next && !candidates.some(c => c.id === next))}>
                {es ? "Guardar supervisor" : "Save supervisor"}
              </button>
            </div>
          )}
        </>
      )}
      {agent && (
        <div className="map-line">
          <Link to={`/v2/agents/${agent.id}`}>{es ? "Abrir agente" : "Open agent"} →</Link>
          <Link to={`/v2/tasks?agent=${agent.id}`}>{es ? "Ejecuciones" : "Runs"} →</Link>
          <Link to={`/v2/agents/${agent.id}?tab=diagnostics`}>{es ? "Diagnóstico" : "Diagnostics"} →</Link>
          {!task && !edit && (agent.status === "stopped" || (running && admin && !agent.running && !agent.queued)) &&
            <button className="v2-btn v2-btn-secondary" disabled={action.isPending} onClick={() => void changeStatus()}>
              {t(running ? "v2.stop" : "v2.start")}
            </button>}
        </div>
      )}
      <h4>{es ? "Relaciones visibles" : "Visible relationships"} · {relations.length}</h4>
      {relations.map(({ source, target, traffic }) => {
        const outbound = source === item.id;
        const other = graph.items.find(i => i.id === (outbound ? target : source));
        if (!other) return null;
        return (
          <button className="map-relation" key={`${source}:${target}`} onClick={() => choose(other.id)}>
            {outbound ? "→" : "←"} {other.title}
            {traffic && <small>{[
              traffic.direct && `${es ? "Directos" : "Direct"}: ${traffic.direct}`,
              traffic.delegate && `${es ? "Delegaciones" : "Delegations"}: ${traffic.delegate}`,
              traffic.delegate_result && `${es ? "Resultados" : "Results"}: ${traffic.delegate_result}`,
              traffic.broadcast && `${es ? "Difusiones" : "Broadcasts"}: ${traffic.broadcast}`,
              traffic.other && `${es ? "Otros" : "Other"}: ${traffic.other}`,
            ].filter(Boolean).join(" · ")}</small>}
            {other.task && <small>{taskOwner(other, es)} · {statusLabel(taskState(other.task), es)}</small>}
          </button>
        );
      })}
      {agent && data.channels.filter(c => c.agent_ids.includes(agent.id)).map(c =>
        <Link to={`/v2/map?view=dependencies&channel=${c.id}`} key={c.id}>{c.name} →</Link>
      )}
    </aside>
  );
}
