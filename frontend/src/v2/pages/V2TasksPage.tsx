import { useMemo, useState, useEffect } from "react";
import { useQueryClient } from "@tanstack/react-query";

import { Link, useSearchParams } from "react-router-dom";
import { ExecutionResult } from "../../components/ExecutionResult";
import { useAgents, useAgentAction } from "../../api/agents";
import { useCancelTask, useDeleteTask, useTasks, useUpdateTaskBoard } from "../../api/tasks";
import { BOARD_COLUMNS as COLUMNS, PAGE_SIZE, useCreateTask, useTaskDetail } from "../../api/tasks";
import { useRealtimeStore } from "../../stores/realtimeStore";
import { v2toast, extractErrorMessage } from "../toast";
import { useI18n } from "../../lib/i18n";


function taskTone(status: string): "success" | "error" | "warn" | "info" | "neutral" {
  if (status === "completed") return "success";
  if (status === "failed" || status === "cancelled") return "error";
  if (status === "running") return "info";
  if (status === "queued") return "warn";
  return "neutral";
}

function excerpt(text: string | null | undefined, max = 110): string {
  if (!text) return "";
  return text.length > max ? `${text.slice(0, max).trimEnd()}…` : text;
}

export function V2TasksPage() {
  const { t, locale } = useI18n();
  const es = locale === "es";
  const queryClient = useQueryClient();
  const { data: agents } = useAgents();
  const [params,setParams] = useSearchParams();
  const agentFilter = params.get("agent") ?? "";
  const page = Math.max(0, Number.parseInt(params.get("page") ?? "0",10) || 0);
  const listParams = (filter=agentFilter,index=page) => {
    const next = new URLSearchParams();
    if (filter) next.set("agent",filter);
    if (index>0) next.set("page",String(index));
    return next;
  };
  const setPage=(index:number)=>setParams(listParams(agentFilter,index));
  function detailParams(id:string,filter=agentFilter,index=page) {
    const next=listParams(filter,index);
    next.set("task",id);
    return next;
  }
  const { data: tasks, isError, isLoading, refetch } = useTasks(agentFilter, page);
  const detail = useTaskDetail(params.get("task"));
  const start = useAgentAction("start");
  const [startFirst,setStartFirst] = useState(false);
  const createTask = useCreateTask();
  const cancelTask = useCancelTask();
  const deleteTask = useDeleteTask();
  const updateBoard = useUpdateTaskBoard();
  const events = useRealtimeStore((state) => state.events);

  useEffect(() => {
    const latest = events[0];
    if (!latest) return;
    if (latest.type?.startsWith("task.") && latest.type !== "task.progress") {
      queryClient.invalidateQueries({ queryKey: ["tasks"] });
    }
  }, [events, queryClient]);

  const COLUMN_LABELS: Record<string, string> = {
    inbox: t("v2.inbox"),
    planned: es ? "Planificada" : "Planned",
    running: t("v2.inProgress"),
    review: t("v2.review"),
    done: t("v2.done"),
    blocked: t("v2.blocked"),
    failed: es ? "Fallidas o canceladas" : "Failed or cancelled",
  };

  const [draggedId, setDraggedId] = useState<string | null>(null);
  const [prompt, setPrompt] = useState("");
  const [agentId, setAgentId] = useState("");

  const agentsById = useMemo(() => new Map((agents ?? []).map((a) => [a.id, a])), [agents]);
  const stopped = !!agentId && agentsById.get(agentId)?.status !== "running";

  const grouped = useMemo(() => {
    const map = new Map<string, typeof tasks>();
    for (const col of COLUMNS) map.set(col, []);
    for (const task of tasks?.slice(0,PAGE_SIZE) ?? []) {
      if (agentFilter && task.agent_id !== agentFilter) continue;
      const col = COLUMNS.includes(task.board_column) ? task.board_column : "inbox";
      map.set(col, [...(map.get(col) ?? []), task]);
    }
    return map;
  }, [tasks, agentFilter]);

  const draggedTaskColumn = draggedId ? (tasks ?? []).find((t) => t.id === draggedId)?.board_column : null;

  async function handleMove(taskId: string, column: string) {
    try {
      await updateBoard.mutateAsync({ taskId, payload: { board_column: column } });
      v2toast.success(t("v2.movedTo", { column: COLUMN_LABELS[column] ?? column }));
    } catch (error) {
      v2toast.error(extractErrorMessage(error, t("v2.moveFailed")));
    }
  }

  async function handleCancel(taskId: string) {
    try {
      await cancelTask.mutateAsync(taskId);
      v2toast.success(t("v2.taskCancelled"));
    } catch (error) {
      v2toast.error(extractErrorMessage(error, t("v2.cancelFailed")));
    }
  }

  async function handleDelete(taskId: string) {
    if (!window.confirm(es ? "¿Eliminar la ejecución y su historial?" : "Delete this run and its history?")) return;
    try {
      await deleteTask.mutateAsync(taskId);
      if (params.get("task")===taskId) setParams(listParams());
      v2toast.success(t("v2.taskDeleted"));
    } catch (error) {
      v2toast.error(extractErrorMessage(error, t("v2.deleteFailed")));
    }
  }

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    if (!prompt.trim() || !agentId) return;
    try {
      if (stopped && startFirst) await start.mutateAsync(agentId);
      const created = await createTask.mutateAsync({ agent_id: agentId, prompt: prompt.trim() });
      setParams(detailParams(created.id,agentFilter ? agentId : "",0));
      setPrompt("");
      v2toast.success(stopped && !startFirst ? (es ? "En cola: inicia el agente para ejecutar." : "Queued: start the agent to run.") : t("v2.queued"));
    } catch (error) {
      v2toast.error(extractErrorMessage(error, t("v2.dispatchFailed")));
    }
  }

  return (
    <div>
      <div className="v2-page-header">
        <div>
          <h1 className="v2-page-title">{es ? "Ejecuciones" : "Runs"}</h1>
          <p className="v2-page-subtitle">{t("v2.dragCardsOrDispatch")}</p>
        </div>
        <select
          className="v2-select"
          style={{ width: 200 }}
          aria-label={t("v2.allAgents")}
          value={agentFilter}
          onChange={(e) => setParams(listParams(e.target.value,0))}
        >
          <option value="">{t("v2.allAgents")}</option>
          {(agents ?? []).map((agent) => (
            <option key={agent.id} value={agent.id}>
              {agent.friendly_name || agent.name}
            </option>
          ))}
        </select>
      </div>

      <form onSubmit={handleSubmit} className="v2-card" style={{ padding: 14, marginBottom: 20, display: "flex", gap: 10, alignItems: "center" }}>
        <select
          className="v2-select"
          style={{ width: 220 }}
          aria-label={t("v2.selectAgent")}
          value={agentId}
          onChange={(e) => {setAgentId(e.target.value);setStartFirst(false);}}
          required
        >
          <option value="">{t("v2.selectAgent")}</option>
          {(agents ?? []).map((agent) => (
            <option key={agent.id} value={agent.id}>
              {agent.friendly_name || agent.name}
            </option>
          ))}
        </select>
        <input
          className="v2-input"
          style={{ flex: 1 }}
          placeholder={t("v2.whatShouldAgentDo")}
          aria-label={t("v2.whatShouldAgentDo")}
          value={prompt}
          onChange={(e) => setPrompt(e.target.value)}
          required
        />
        {stopped && <label><input type="checkbox" checked={startFirst} onChange={e=>setStartFirst(e.target.checked)} /> {es ? "Iniciar agente detenido" : "Start stopped agent"}</label>}
        <button type="submit" className="v2-btn v2-btn-primary" disabled={start.isPending || createTask.isPending || !prompt.trim() || !agentId}>
          {createTask.isPending ? t("v2.sending") : stopped && !startFirst ? (es ? "Dejar en cola" : "Queue only") : t("v2.dispatch")}
        </button>
      </form>

      {params.has("task") && <>
        <button className="v2-btn" onClick={()=>setParams(listParams())}>{t("v2.close")}</button>
        {detail.isError ? <p role="alert">{es ? "Ejecución no disponible" : "Run unavailable"}</p>
          : detail.data ? <ExecutionResult task={detail.data}/> : t("v2.loading")}
      </>}
      {isError && <div role="alert">{es ? "No se pudo actualizar el historial." : "Unable to refresh history."} <button onClick={()=>void refetch()}>{t("v2.retry")}</button></div>}
      {(page > 0 || (tasks?.length ?? 0) > PAGE_SIZE) && <div>
        <button className="v2-btn" disabled={!page} onClick={()=>setPage(page-1)}>← {es ? "Anteriores" : "Previous"}</button>
        {page+1}
        <button className="v2-btn" disabled={(tasks?.length ?? 0)<=PAGE_SIZE} onClick={()=>setPage(page+1)}>{es ? "Siguientes" : "Next"} →</button>
      </div>}
      {isLoading ? t("v2.loading") : tasks && <div className="v2-board">
        {COLUMNS.map((column) => {
          const columnTasks = grouped.get(column) ?? [];
          const isDropTarget = draggedId && draggedTaskColumn !== column;
          return (
            <section
              key={column}
              className="v2-board-column"
              data-drop-target={isDropTarget || undefined}
              onDragOver={(e) => e.preventDefault()}
              onDrop={(e) => {
                e.preventDefault();
                if (draggedId) void handleMove(draggedId, column);
                setDraggedId(null);
              }}
            >
              <div className="v2-board-column-header">
                <span className="v2-board-column-title">{COLUMN_LABELS[column]}</span>
                <span className="v2-board-column-count">{columnTasks.length}</span>
              </div>
              <div className="v2-board-column-body">
                {columnTasks.length === 0 ? (
                  <p style={{ fontSize: 12, color: "var(--v2-text-muted)", textAlign: "center", padding: "16px 0" }}>{t("v2.noTasks")}</p>
                ) : (
                  columnTasks.map((task) => {
                    const agent = agentsById.get(task.agent_id);
                    return (
                      <article
                        key={task.id}
                        className="v2-board-card"
                        draggable
                        onDragStart={() => setDraggedId(task.id)}
                        onDragEnd={() => setDraggedId(null)}
                      >
                        <div style={{ display: "flex", justifyContent: "space-between", gap: 8, alignItems: "flex-start" }}>
                          <Link className="v2-board-card-title" to={`?${detailParams(task.id)}`}>{task.title || excerpt(task.prompt, 48) || task.id}</Link>
                          <span className={`v2-pill`} data-tone={taskTone(task.status)}>
                            <span className="v2-pill-dot" />
                            {task.metadata?.resultado_incompleto ? (es ? "Parcial" : "Partial") : task.status}
                          </span>
                        </div>
                        <div className="v2-board-card-text">{excerpt(task.error_message || task.response || task.prompt)}</div>
                        {task.status==="queued" && agent?.status==="stopped" && <button className="v2-btn" disabled={start.isPending} onClick={()=>start.mutate(agent.id,{onError:e=>v2toast.error(extractErrorMessage(e))})}>{es ? "Iniciar agente detenido" : "Start stopped agent"}</button>}
                        <div className="v2-board-card-meta">
                          <span className="v2-mono" style={{ color: "var(--v2-text-muted)", fontSize: 11 }}>
                            {agent?.friendly_name || agent?.name || task.agent_id.slice(0, 8)}
                          </span>
                        </div>
                        <div className="v2-board-card-meta" style={{ marginTop: 10 }}>
                          <select
                            className="v2-select"
                            style={{ fontSize: 11.5, padding: "3px 6px", width: "auto" }}
                            value={task.board_column ?? "inbox"}
                            aria-label={`${es?"Columna":"Column"} · ${task.title || task.id}`}
                            onChange={(e) => void handleMove(task.id, e.target.value)}
                          >
                            {COLUMNS.map((col) => (
                              <option key={col} value={col}>{COLUMN_LABELS[col]}</option>
                            ))}
                          </select>
                          {task.status === "running" || task.status === "queued" ? (
                            <button className="v2-btn v2-btn-ghost" style={{ padding: "2px 8px", fontSize: 11.5 }} onClick={() => void handleCancel(task.id)}>
                              {t("v2.cancel2")}
                            </button>
                          ) : (
                            <button className="v2-btn v2-btn-ghost" style={{ padding: "2px 8px", fontSize: 11.5, color: "var(--v2-danger)" }} onClick={() => void handleDelete(task.id)}>
                              {t("v2.delete")}
                            </button>
                          )}
                        </div>
                      </article>
                    );
                  })
                )}
              </div>
            </section>
          );
        })}
      </div>}
    </div>
  );
}
