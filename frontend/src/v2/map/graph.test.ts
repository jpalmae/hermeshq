import { describe, expect, it } from "vitest";
import type { AgentMapData, MapAgent, MapTask } from "../../api/agentMap";
import { allowedSupervisors, buildGraph, emptyFilters, taskOwner } from "./graph";

function agent(id: string, supervisor: string | null = null): MapAgent {
  return {
    id, name: id, friendly_name: null, avatar_url: null, has_avatar: false, status: "running",
    team_tags: ["Ventas"], runtime_type: "hermes", supervisor_agent_id: supervisor, running: 0, queued: 0,
  };
}

function task(channel: string, number: number, agentId: string | null): MapTask {
  return {
    id: `${channel}-${number}`, channel_id: channel, title: "Informe", number, status: "ready",
    assigned: !!agentId, assigned_agent_id: agentId, blocked_reason: null, depends_on: [], waiting_for: [],
  };
}

const data: AgentMapData = {
  agents: [agent("a"), agent("b", "a"), agent("c", "b"), { ...agent("d"), runtime_type: "pi" }],
  traffic: [
    { source: "a", target: "d", delegate: 2, direct: 0, broadcast: 0, delegate_result: 0, other: 0 },
    { source: "d", target: "a", delegate: 0, direct: 0, broadcast: 0, delegate_result: 1, other: 0 },
  ],
  channels: [{ id: "one", name: "Uno", agent_ids: ["a", "b"] }, { id: "two", name: "Dos", agent_ids: ["c"] }],
  tasks: [
    { ...task("one", 1, "a"), status: "done" },
    { ...task("one", 2, "b"), status: "blocked", depends_on: [1], blocked_reason: "Elegir horario" },
    { ...task("one", 3, null), depends_on: [2], waiting_for: [2] },
    { ...task("two", 1, null), assigned: true },
    { ...task("two", 2, "c"), depends_on: [1], waiting_for: [1] },
  ],
  truncated: false,
};

describe("Mapa V2", () => {
  it("conserva independientes y no convierte mensajes en supervisión", () => {
    const graph = buildGraph(data, "hierarchy", emptyFilters);
    expect(graph.items.map(i => i.id)).toEqual(["a", "b", "c", "d"]);
    expect(graph.links).toEqual([{ source: "a", target: "b" }, { source: "b", target: "c" }]);
    expect(allowedSupervisors(data.agents, "a").map(a => a.id)).toEqual(["d"]);
    expect(allowedSupervisors(data.agents, "c").map(a => a.id)).toEqual(["a", "b", "d"]);
  });

  it("mantiene ambos sentidos del tráfico y acota la ficha a los vecinos directos", () => {
    const graph = buildGraph(data, "communication", emptyFilters, "a");
    expect(graph.items.map(i => i.id)).toEqual(["a", "d"]);
    expect(graph.links.map(l => l.traffic)).toEqual(data.traffic);
    const report = buildGraph(data, "hierarchy", emptyFilters, "a");
    expect(report.items.map(i => i.id)).toEqual(["a", "b"]);
  });

  it("vincula por canal y número, sin asignar trabajo pendiente a un agente por inferencia", () => {
    const graph = buildGraph(data, "dependencies", emptyFilters);
    expect(graph.links).toEqual([
      { source: "one-1", target: "one-2", waiting: false },
      { source: "one-2", target: "one-3", waiting: true },
      { source: "two-1", target: "two-2", waiting: true },
    ]);
    expect(taskOwner(graph.items[2], true)).toBe("Sin asignar");
    expect(taskOwner(graph.items[3], true)).toBe("Agente no visible");
    const detail = buildGraph(data, "dependencies", emptyFilters, "b");
    expect(detail.items.map(i => i.id)).toEqual(["one-1", "one-2", "one-3"]);
  });

  it("quita vínculos a elementos ocultos al combinar filtros y ante una página parcial", () => {
    const filters = { ...emptyFilters, channel: "one", engine: "hermes", team: "Ventas", status: "running" };
    expect(buildGraph(data, "hierarchy", filters).links).toHaveLength(1);
    expect(buildGraph(data, "communication", filters).links).toHaveLength(0);
    const graph = buildGraph({ ...data, tasks: data.tasks.slice(1), truncated: true }, "dependencies", { ...emptyFilters, channel: "one" });
    expect(graph.links).toEqual([{ source: "one-2", target: "one-3", waiting: true }]);
    expect(graph.items[0].task?.depends_on).toEqual([1]);
  });

  it("distingue tareas listas de las que todavía esperan un requisito", () => {
    const byState = (status: string) => buildGraph(data, "dependencies", { ...emptyFilters, status }).items.map(i => i.id);
    expect(byState("ready")).toEqual(["two-1"]);
    expect(byState("waiting")).toEqual(["one-3", "two-2"]);
    expect(byState("blocked")).toEqual(["one-2"]);
  });
});
