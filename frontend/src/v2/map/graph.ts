import type { AgentMapData, MapAgent, MapTask, MapTraffic, MapView } from "../../api/agentMap";

export type Item = {
  id: string;
  title: string;
  agent?: MapAgent;
  task?: MapTask;
  channel?: string;
};

export type Relation = {
  source: string;
  target: string;
  traffic?: MapTraffic;
  waiting?: boolean;
};

export type Graph = { items: Item[]; links: Relation[] };
export type Filters = { team: string; engine: string; status: string; channel: string; search: string };
export const emptyFilters: Filters = { team: "", engine: "", status: "", channel: "", search: "" };
export const nameOf = (agent: MapAgent) => agent.friendly_name || agent.name;
export const taskState = (task: MapTask) =>
  task.status === "ready" && task.waiting_for.length ? "waiting" : task.status;
export const total = (traffic: MapTraffic) =>
  traffic.delegate + traffic.delegate_result + traffic.direct + traffic.broadcast + traffic.other;

export function allowedSupervisors(agents: MapAgent[], child: string) {
  const children = new Map<string, string[]>();
  for (const { id, supervisor_agent_id: parent } of agents) {
    if (parent) children.set(parent, [...(children.get(parent) ?? []), id]);
  }
  const excluded = new Set([child]);
  for (const id of excluded) {
    for (const dependent of children.get(id) ?? []) excluded.add(dependent);
  }
  return agents.filter(a => !excluded.has(a.id));
}

export function buildGraph(data: AgentMapData, view: MapView, filters: Filters, focus?: string): Graph {
  const { team, status, engine, channel } = filters;
  const search = filters.search.trim().toLowerCase();
  const agents = new Map(data.agents.map(a => [a.id, a]));
  const channels = new Map(data.channels.map(c => [c.id, c]));
  const members = new Set(channels.get(channel)?.agent_ids);
  const items: Item[] = [];
  const links: Relation[] = [];
  if (view === "dependencies") {
    const byNumber = new Map(data.tasks.map(t => [`${t.channel_id}:${t.number}`, t.id]));
    for (const task of data.tasks) {
      const group = channels.get(task.channel_id);
      if (!group || (channel && group.id !== channel)) continue;
      items.push({
        id: task.id, title: `#${task.number} ${task.title}`, task, channel: group.name,
        agent: agents.get(task.assigned_agent_id ?? ""),
      });
      for (const n of task.depends_on) {
        const source = byNumber.get(`${task.channel_id}:${n}`);
        if (source) links.push({ source, target: task.id, waiting: task.waiting_for.includes(n) });
      }
    }
  } else {
    for (const agent of data.agents) {
      if (channel && !members.has(agent.id)) continue;
      items.push({ id: agent.id, title: nameOf(agent), agent });
      if (view === "hierarchy" && agent.supervisor_agent_id) {
        links.push({ source: agent.supervisor_agent_id, target: agent.id });
      }
    }
    if (view === "communication") {
      for (const traffic of data.traffic) {
        if (total(traffic)) links.push({ source: traffic.source, target: traffic.target, traffic });
      }
    }
  }
  const matches = items.filter(({ title, agent, task }) =>
    (!team || agent?.team_tags.includes(team)) && (!engine || agent?.runtime_type === engine) &&
    (!status || (task ? taskState(task) : agent?.status) === status) &&
    (!search || [title, agent?.name, agent?.friendly_name].some(s => s?.toLowerCase().includes(search)))
  );
  const ids = new Set(matches.filter(i => !focus || i.agent?.id === focus).map(i => i.id));
  if (focus) {
    const roots = new Set(ids);
    for (const { source, target } of links) {
      if (roots.has(source)) ids.add(target);
      if (roots.has(target)) ids.add(source);
    }
  }
  const visible = matches.filter(i => ids.has(i.id));
  const present = new Set(visible.map(i => i.id));
  return { items: visible, links: links.filter(l => present.has(l.source) && present.has(l.target)) };
}

export function statusLabel(status: string, es: boolean) {
  const labels: Record<string, [string, string]> = {
    running: ["Activo", "Running"], stopped: ["Detenido", "Stopped"], starting: ["Iniciando", "Starting"],
    error: ["Error", "Error"], ready: ["Lista", "Ready"], assigned: ["Asignada", "Assigned"], waiting: ["En espera", "Waiting"],
    in_progress: ["En curso", "In progress"], blocked: ["Bloqueada", "Blocked"], done: ["Hecha", "Done"],
    cancelled: ["Cancelada", "Cancelled"], failed: ["Fallida", "Failed"],
  };
  return labels[status]?.[es ? 0 : 1] ?? status;
}

export function taskOwner(item: Item, es: boolean) {
  if (item.agent) return nameOf(item.agent);
  if (item.task?.assigned) return es ? "Agente no visible" : "Agent not visible";
  return es ? "Sin asignar" : "Unassigned";
}
