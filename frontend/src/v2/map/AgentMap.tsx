import { useCallback, useEffect, useMemo, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { useAgentMap, type MapView } from "../../api/agentMap";
import { useI18n } from "../../lib/i18n";
import { useSessionStore } from "../../stores/sessionStore";
import { v2toast } from "../toast";
import { allowedSupervisors, buildGraph, emptyFilters, statusLabel, taskState, total, type Filters } from "./graph";
import { MapCanvas } from "./MapCanvas";
import { MapInspector } from "./MapInspector";
import "./map.css";

const views = ["hierarchy", "communication", "dependencies"] as const;
const distinct = (values: string[]) => [...new Set(values)].sort();

type MapProps = { compact?: boolean; agentId?: string; channelId?: string };

export function AgentMap({ compact, agentId, channelId }: MapProps) {
  const { locale, t } = useI18n();
  const es = locale === "es";
  const [params, setParams] = useSearchParams();
  const [localView, setLocalView] = useState<MapView>(channelId ? "dependencies" : "hierarchy");
  const view = compact ? localView : views.find(v => v === params.get("view")) ?? "hierarchy";
  const focus = compact ? agentId : params.get("agent") || undefined;
  const [filters, setFilters] = useState<Filters>({ ...emptyFilters, channel: channelId ?? "" });
  const channel = compact ? filters.channel : params.get("channel") ?? "";
  const [selected, setSelected] = useState("");
  const [expanded, setExpanded] = useState(false);
  const [showFilters, setShowFilters] = useState(false);
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState<string>();
  const user = useSessionStore(s => s.user);
  const canEdit = !compact && user?.role === "admin" && view === "hierarchy";
  const editingHierarchy = canEdit && editing;
  const snapshot = useAgentMap(view, channel);
  const { data } = snapshot;
  const graph = useMemo(() => data && buildGraph(data, view, { ...filters, channel }, focus),
    [data, view, filters, channel, focus]);
  const active = graph?.items.find(i => i.id === selected);
  const choose = useCallback((id: string) => {
    setSelected(id);
    setDraft(undefined);
  }, []);
  useEffect(() => {
    if (!expanded) return;
    function escape(event: KeyboardEvent) {
      if (event.key === "Escape") setExpanded(false);
    }
    const overflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    window.addEventListener("keydown", escape);
    return () => {
      document.body.style.overflow = overflow;
      window.removeEventListener("keydown", escape);
    };
  }, [expanded]);
  function change(next: MapView, group: string, reset = false) {
    setEditing(false);
    choose("");
    setFilters({ ...emptyFilters, channel: group });
    if (compact) setLocalView(next);
    else setParams({ view: next, ...(group && { channel: group }), ...(!reset && focus && { agent: focus }) });
  }
  function reparent(child: string, parent: string) {
    if (!data || !editingHierarchy) return;
    if (!allowedSupervisors(data.agents, child).some(a => a.id === parent)) {
      v2toast.error(es ? "Este cambio crearía un ciclo de supervisión." : "This change would create a supervision cycle.");
      return;
    }
    choose(child);
    setDraft(parent);
  }
  const titles = {
    hierarchy: es ? "Jerarquía" : "Hierarchy",
    communication: es ? "Comunicación" : "Communication",
    dependencies: es ? "Dependencias" : "Dependencies",
  };
  const hints = {
    hierarchy: es ? "Supervisor → agente a cargo" : "Supervisor → direct report",
    communication: es ? "Emisor → destino · últimos 300 mensajes visibles · azul: incluye delegaciones" :
      "Sender → recipient · last 300 visible messages · blue: includes delegations",
    dependencies: es ? "Requisito → tarea dependiente · línea discontinua: requisito pendiente" :
      "Prerequisite → dependent task · dashed: unmet prerequisite",
  };
  const agents = data?.agents ?? [];
  const statuses = distinct(view === "dependencies" ? (data?.tasks ?? []).map(taskState) : agents.map(a => a.status));
  const storageKey = `hermeshq.map.v2.${user?.id}.${view}.${channel}.${focus ?? ""}`;
  const url = `/v2/map?view=${view}${channel ? `&channel=${channel}` : ""}${focus ? `&agent=${focus}` : ""}`;
  const reset = () => change(view, channelId ?? "", true);
  const messages = graph?.links.reduce((sum, l) => sum + (l.traffic ? total(l.traffic) : 0), 0);
  const blocked = graph?.items.filter(i => i.task?.status === "blocked").length;
  const isolated = graph ? graph.items.length - new Set(graph.links.flatMap(l => [l.source, l.target])).size : 0;
  function filter(key: "team" | "engine" | "status", label: string, values: string[]) {
    return (
      <select className="v2-select" aria-label={label} value={filters[key]}
        onChange={event => setFilters({ ...filters, [key]: event.target.value })}>
        <option value="">{label}</option>
        {distinct([...values, ...(filters[key] ? [filters[key]] : [])]).map(value =>
          <option key={value} value={value}>{key === "status" ? statusLabel(value, es) : value}</option>
        )}
      </select>
    );
  }
  return (
    <section className="v2-card agent-map" data-expanded={expanded} data-compact={compact} aria-label={t("dashboard.agentMap")}>
      <div className="map-toolbar">
        <div className="map-tabs">
          {views.map(v => <button key={v} aria-pressed={view === v} onClick={() => change(v, channel)}>{titles[v]}</button>)}
        </div>
        <div className="map-line">
          {compact && <Link to={url}>{es ? "Abrir mapa" : "Open map"} →</Link>}
          {(!compact || expanded) && <button className="v2-btn v2-btn-secondary map-toggle-filters"
            aria-expanded={showFilters} onClick={() => setShowFilters(!showFilters)}>
            {es ? "Filtros" : "Filters"}{(channel || filters.team || filters.status || filters.engine || filters.search) && " •"}
          </button>}
          {canEdit && <button className="v2-btn v2-btn-secondary" aria-pressed={editingHierarchy}
            onClick={() => { setEditing(!editing); setDraft(undefined); }}>
            {editingHierarchy ? (es ? "Salir de edición" : "Finish editing") : (es ? "Editar jerarquía" : "Edit hierarchy")}
          </button>}
          <button className="v2-btn v2-btn-secondary" onClick={() => setExpanded(!expanded)}>
            {expanded ? (es ? "Salir de pantalla completa" : "Exit full screen") : (es ? "Pantalla completa" : "Full screen")}
          </button>
        </div>
      </div>
      {(!compact || expanded) && (
        <div className="map-filters" data-open={showFilters}>
          <input type="search" className="v2-input" value={filters.search} aria-label={es ? "Buscar en el mapa" : "Search map"}
            placeholder={es ? "Buscar en el mapa" : "Search map"} onChange={e => setFilters({ ...filters, search: e.target.value })} />
          {filter("team", es ? "Todos los equipos" : "All teams", agents.flatMap(a => a.team_tags))}
          {filter("engine", es ? "Todos los motores" : "All engines", agents.map(a => a.runtime_type))}
          {filter("status", es ? "Todos los estados" : "All states", statuses)}
          <select className="v2-select" aria-label={es ? "Canal" : "Channel"} value={channel} onChange={e => {
            choose("");
            if (compact) setFilters({ ...filters, channel: e.target.value });
            else {
              const next = new URLSearchParams(params);
              if (e.target.value) next.set("channel", e.target.value);
              else next.delete("channel");
              setParams(next);
            }
          }}>
            <option value="">{es ? "Todos los canales" : "All channels"}</option>
            {data?.channels.map(c => <option key={c.id} value={c.id}>{c.name}</option>)}
            {channel && !data?.channels.some(c => c.id === channel) && <option value={channel}>{es ? "Canal seleccionado" : "Selected channel"}</option>}
          </select>
          <button className="v2-btn v2-btn-ghost" onClick={reset}>{es ? "Restablecer" : "Reset"}</button>
        </div>
      )}
      <div className="map-summary">
        <span>{hints[view]}</span>
        {graph && <strong>
          {view === "dependencies" ? (es ? "Tareas" : "Tasks") : (es ? "Agentes" : "Agents")}: {graph.items.length}
          {" · "}{view === "communication" ? `${es ? "Mensajes" : "Messages"}: ${messages}` :
            view === "dependencies" ? `${es ? "Bloqueadas" : "Blocked"}: ${blocked}` :
            `${es ? "Enlaces" : "Links"}: ${graph.links.length}`}
          {view !== "dependencies" && isolated > 0 && ` · ${es ? "Sin vínculos visibles" : "Without visible links"}: ${isolated}`}
        </strong>}
      </div>
      {focus && !compact && <div className="map-note map-line">
        {es ? "Relaciones directas" : "Direct relationships"} · {agents.find(a => a.id === focus)?.name}
        <button className="v2-btn v2-btn-ghost" onClick={() => change(view, channel, true)}>{es ? "Ver todos" : "Show all"}</button>
      </div>}
      {editingHierarchy && <p className="map-note">{es ?
        "Selecciona un agente o arrástralo sobre su nuevo supervisor. Revisa el cambio y pulsa Guardar supervisor." :
        "Select an agent or drag it onto its new supervisor. Review the change and press Save supervisor."}</p>}
      {data?.truncated && <p className="map-note">{es ?
        "Se muestran hasta 200 tareas, primero las abiertas y luego las más recientes. Filtra por canal para ver más relaciones." :
        "Showing up to 200 tasks, open first, then most recent. Filter by channel to see more relationships."}</p>}
      {(snapshot.isError || snapshot.isPaused) && <div className="v2-refresh-alert" role="alert">
        {es ? "No se pudo actualizar el mapa." : "Map refresh failed."}
        <button className="v2-btn v2-btn-secondary" onClick={() => void snapshot.refetch()}>{t("v2.retry")}</button>
      </div>}
      {snapshot.isLoading && <div className="map-loading" role="status">{t("v2.loading")}</div>}
      {graph && data && (graph.items.length ? (
        <div className="map-body">
          <MapCanvas key={storageKey} storageKey={storageKey} graph={graph} selected={active?.id ?? ""} choose={choose}
            reparent={editingHierarchy ? reparent : undefined} />
          {active && <MapInspector item={active} graph={graph} view={view} data={data} choose={choose}
            edit={editingHierarchy} draft={draft} setDraft={setDraft} />}
        </div>
      ) : <div className="v2-empty">
        <p className="v2-empty-title">{view === "dependencies" ? (es ? "Sin tareas visibles" : "No visible tasks") : (es ? "Sin agentes visibles" : "No visible agents")}</p>
        <button className="v2-btn v2-btn-secondary" onClick={reset}>{es ? "Restablecer filtros" : "Reset filters"}</button>
      </div>)}
    </section>
  );
}
