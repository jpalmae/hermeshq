import { FormEvent, useEffect, useMemo, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { useSearchParams } from "react-router-dom";
import { MapPreview } from "../components/MapPreview";

import { useAgents } from "../../api/agents";
import { useUsers } from "../../api/users";
import { apiClient } from "../../api/client";
import { useSessionStore } from "../../stores/sessionStore";
import {
  useBoardChannels,
  useBoardTaskAction,
  useBoardTaskDetail,
  useBoardTasks,
  useCreateBoardChannel,
  useCreateBoardPost,
  useCreateBoardTask,
  useDeleteBoardChannel,
} from "../../api/board";
import { v2toast, extractErrorMessage } from "../toast";
import { useI18n } from "../../lib/i18n";
import { useRealtimeStore } from "../../stores/realtimeStore";

const STATUS_ORDER = ["ready", "assigned", "in_progress", "blocked", "done", "failed", "cancelled"] as const;
const ACTION_TOAST = { unblock: "v2.boardActionUnblock", cancel: "v2.boardActionCancel", requeue: "v2.boardActionRequeue" } as const;
const POST_KIND_LABEL: Record<string, string> = {
  report: "v2.boardPostReport",
  update: "v2.boardPostUpdate",
  system: "v2.boardPostSystem",
  result: "v2.boardPostResult",
};
const PAGE_SIZE = 50;
const PAGE_CAP = 200;

function statusTone(status: string): "success" | "warning" | "error" | "neutral" | "info" {
  switch (status) {
    case "done":
      return "success";
    case "in_progress":
    case "assigned":
      return "info";
    case "blocked":
      return "warning";
    case "failed":
    case "cancelled":
      return "error";
    default:
      return "neutral";
  }
}

export function V2BoardPage() {
  const { t, locale } = useI18n();
  const es = locale === "es";
  const me = useSessionStore((s) => s.user);
  const admin = me?.role === "admin";
  const { data: channels, isLoading, isError, refetch } = useBoardChannels();
  const { data: agents } = useAgents();
  const { data: users } = useUsers(admin);
  const createChannel = useCreateBoardChannel();
  const deleteChannel = useDeleteBoardChannel();
  const createTask = useCreateBoardTask();
  const taskAction = useBoardTaskAction();
  const createPost = useCreateBoardPost();

  const [params, setParams] = useSearchParams();
  const channel = channels?.find(c => c.id === params.get("channel")) ?? channels?.[0];
  const channelId = channel?.id ?? "";
  const [estado, setEstado] = useState<string>("");
  const requestedTask = params.get("task");
  const taskId = channelId === params.get("channel") && requestedTask && /^[\w-]+$/.test(requestedTask) ? requestedTask : null;
  const queryClient = useQueryClient();
  const [newChannelName, setNewChannelName] = useState("");
  const [newChannelDescription, setNewChannelDescription] = useState("");
  const [newChannelAgents, setNewChannelAgents] = useState<string[]>([]);
  const [newChannelUsers, setNewChannelUsers] = useState<string[]>([]);
  const [editingMembers, setEditingMembers] = useState(false);
  const [savingMembers, setSavingMembers] = useState(false);
  const [showNewChannel, setShowNewChannel] = useState(false);
  const [newTaskTitle, setNewTaskTitle] = useState("");
  const [newTaskBody, setNewTaskBody] = useState("");
  const [newTaskPriority, setNewTaskPriority] = useState(5);
  const [newTaskDepends, setNewTaskDepends] = useState("");
  const [limite, setLimite] = useState(PAGE_SIZE);
  const [comment, setComment] = useState("");
  const boardEvent = useRealtimeStore((state) => state.events.find(event=>event.type==="board.updated"));

  useEffect(() => {
    if (!boardEvent) return;
    const refresh = window.setTimeout(()=>{
      void queryClient.invalidateQueries({ queryKey: ["board", "channels"] });
      if (!boardEvent.channel_id || boardEvent.channel_id === channelId) {
        void queryClient.invalidateQueries({ queryKey: ["board", "tasks",channelId] });
        if (taskId) void queryClient.invalidateQueries({ queryKey: ["board","task",taskId] });
      }
    }, 450);
    return ()=>window.clearTimeout(refresh);
  }, [boardEvent, queryClient, channelId, taskId]);

  const { data: tasksPage } = useBoardTasks(channel?.id ?? null, estado || undefined, limite);
  const { data: selectedTask } = useBoardTaskDetail(channel ? taskId : null);
  const detail = selectedTask?.channel_id === channelId ? selectedTask : undefined;

  const agentMap = useMemo(() => new Map((agents ?? []).map((a) => [a.id, a])), [agents]);
  const userMap = useMemo(() => new Map((users ?? []).map((u) => [u.id, u])), [users]);

  function selectChannel(id: string) {
    setParams(id ? { channel: id } : {}, { replace: true });
    setEstado("");
    setLimite(PAGE_SIZE);
  }

  useEffect(() => {
    setComment("");
  }, [taskId]);

  const canManageTask = admin || (!!me && detail?.created_by_user_id === me.id);
  const tasks = useMemo(() => tasksPage?.items ?? [], [tasksPage]);
  const tasksByStatus = useMemo(() => {
    const map = new Map<string, typeof tasks>();
    for (const status of STATUS_ORDER) map.set(status, []);
    for (const task of tasks) {
      const list = map.get(task.status) ?? [];
      list.push(task);
      map.set(task.status, list);
    }
    return map;
  }, [tasks]);

  const agentesParaNuevoCanal = useMemo(() => (agents ?? []).filter((a) => !a.is_archived), [agents]);

  const stoppedMembers = useMemo(() => {
    if (!agents || !channel) return [];
    return channel.agent_ids
      .map((id) => agentMap.get(id))
      .filter((a): a is NonNullable<typeof a> => a !== undefined && a.status !== "running");
  }, [agents, channel, agentMap]);

  async function onCreateChannel(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    try {
      if (editingMembers && channel) {
        setSavingMembers(true);
        if (channel.agent_ids.join() !== newChannelAgents.join()) {
          await apiClient.put(`/board/channels/${channel.id}/agents`, { ids: newChannelAgents });
        }
        if (channel.user_ids.join() !== newChannelUsers.join()) {
          await apiClient.put(`/board/channels/${channel.id}/users`, { ids: newChannelUsers });
        }
        v2toast.success(es ? "Miembros actualizados" : "Members updated");
      } else {
        const created = await createChannel.mutateAsync({
          name: newChannelName,
          description: newChannelDescription || undefined,
          agent_ids: newChannelAgents,
          ...(newChannelUsers.length ? { user_ids: newChannelUsers } : {}),
        });
        if (created.id) {
          selectChannel(created.id);
        }
        v2toast.success(t("v2.boardChannelCreated"));
      }
      setEditingMembers(false);
      setNewChannelUsers([]);
      setNewChannelName("");
      setNewChannelDescription("");
      setNewChannelAgents([]);
      setShowNewChannel(false);
    } catch (error) {
      v2toast.error(extractErrorMessage(error, t("v2.boardChannelCreateFailed")));
    } finally {
      if (editingMembers) await queryClient.invalidateQueries({ queryKey: ["board", "channels"] });
      setSavingMembers(false);
    }
  }

  async function onCreateTask(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!channelId) return;
    const depends = newTaskDepends
      .split(",")
      .map((s) => s.trim())
      .filter(Boolean);
    try {
      await createTask.mutateAsync({
        channelId,
        title: newTaskTitle,
        body: newTaskBody || undefined,
        priority: newTaskPriority,
        depends_on: depends,
      });
      v2toast.success(t("v2.boardTaskCreated"));
      setNewTaskTitle("");
      setNewTaskBody("");
      setNewTaskPriority(5);
      setNewTaskDepends("");
    } catch (error) {
      v2toast.error(extractErrorMessage(error, t("v2.boardTaskCreateFailed")));
    }
  }

  async function onAction(taskBoardId: string, action: "unblock" | "cancel" | "requeue") {
    try {
      await taskAction.mutateAsync({ taskId: taskBoardId, action });
      v2toast.success(t(ACTION_TOAST[action]));
    } catch (error) {
      v2toast.error(extractErrorMessage(error, t("v2.boardActionFailed")));
    }
  }

  async function onComment(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!taskId || !comment.trim()) return;
    try {
      await createPost.mutateAsync({ taskId, body: comment });
      setComment("");
    } catch (error) {
      v2toast.error(extractErrorMessage(error, t("v2.boardCommentFailed")));
    }
  }

  async function onDeleteChannel() {
    if (!channel) return;
    if (!window.confirm(t("v2.boardDeleteChannelConfirm", { name: channel.name }))) return;
    try {
      await deleteChannel.mutateAsync(channel.id);
      selectChannel("");
      v2toast.success(t("v2.boardChannelDeleted"));
    } catch (error) {
      v2toast.error(extractErrorMessage(error, t("v2.boardChannelDeleteFailed")));
    }
  }

  const statusLabels: Record<string, string> = {
    ready: t("v2.boardReady"),
    assigned: t("v2.boardAssigned"),
    in_progress: t("v2.boardInProgress"),
    blocked: t("v2.boardBlocked"),
    done: t("v2.boardDone"),
    failed: t("v2.boardFailed"),
    cancelled: t("v2.boardCancelled"),
  };

  return (
    <div>
      <div className="v2-page-header">
        <div>
          <h1 className="v2-page-title">{t("v2.board")}</h1>
          <p className="v2-page-subtitle">{t("v2.boardSubtitle")}</p>
        </div>
      </div>

      {isLoading ? (
        <section className="v2-card">
          <div style={{ padding: 20 }}>
            {[1, 2].map((i) => (
              <div key={i} className="v2-skeleton" style={{ height: 56, marginBottom: 8 }} />
            ))}
          </div>
        </section>
      ) : isError ? (
        <button className="v2-btn" onClick={() => void refetch()}>{t("v2.retry")}</button>
      ) : !channels?.length && !admin ? (
        <section className="v2-card">
          <div className="v2-empty">
            <p className="v2-empty-title">{t("v2.boardNoChannels")}</p>
            <p className="v2-empty-text">{es ? "Pide al administrador que te invite a un canal." : "Ask an administrator to invite you to a channel."}</p>
          </div>
        </section>
      ) : (
        <>
          <section className="v2-card" style={{ marginBottom: 16 }}>
            <div className="v2-card-header">
              <h2 className="v2-card-title">{t("v2.boardChannels")}</h2>
              {admin && <button
                className="v2-btn v2-btn-secondary"
                style={{ padding: "4px 12px", fontSize: 12.5 }}
                disabled={savingMembers}
                onClick={() => {
                  setEditingMembers(false);
                  setNewChannelAgents([]);
                  setNewChannelUsers([]);
                  setShowNewChannel((v) => !v);
                }}
              >
                {showNewChannel ? t("v2.cancel") : t("v2.boardNewChannel")}
              </button>}
            </div>
            <div className="v2-card-body" style={{ display: "flex", flexWrap: "wrap", gap: 8 }}>
              {!channels?.length && <div><p className="v2-empty-title">{t("v2.boardNoChannels")}</p><p>{t("v2.boardNoChannelsHint")}</p></div>}
              {(channels ?? []).map((c) => (
                <button
                  key={c.id}
                  className={c.id === channelId ? "v2-btn v2-btn-primary" : "v2-btn v2-btn-secondary"}
                  style={{ padding: "6px 12px", fontSize: 12.5 }}
                  onClick={() => {
                    selectChannel(c.id);
                    setShowNewChannel(false);
                    setEditingMembers(false);
                  }}
                >
                  {c.name}
                  <span className="v2-mono" style={{ marginLeft: 8, fontSize: 11, opacity: 0.8 }}>
                    {c.open_tasks}
                  </span>
                </button>
              ))}
            </div>
            {channel && (
              <div className="v2-card-body" style={{ borderTop: "1px solid var(--v2-border)", display: "flex", flexDirection: "column", gap: 8 }}>
                <div className="v2-agent-meta">
                  {channel.description || t("v2.boardNoDescription")}
                </div>
                <div style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
                  {channel.agent_ids.map((id) => {
                    const agent = agentMap.get(id);
                    return (
                      <span key={id} className="v2-pill" data-tone={agent?.status === "running" ? "success" : "warning"}>
                        <span className="v2-pill-dot" />
                        {agent?.name ?? id.slice(0, 8)}
                      </span>
                    );
                  })}
                  {channel.user_ids.map((id) => {
                    const user = userMap.get(id);
                    return (
                      <span key={id} className="v2-pill" data-tone="neutral">
                        <span className="v2-pill-dot" />
                        {user?.display_name ?? user?.username ?? id.slice(0, 8)}
                      </span>
                    );
                  })}
                </div>
                {stoppedMembers.length > 0 && (
                  <div className="v2-agent-meta" style={{ color: "var(--v2-warning)" }}>
                    {t("v2.boardStoppedMembers", { names: stoppedMembers.map((a) => a.name).join(", ") })}
                  </div>
                )}
                {admin && !showNewChannel && <button className="v2-btn v2-btn-secondary" style={{ alignSelf: "flex-start" }} onClick={() => {
                  setNewChannelUsers(channel.user_ids);
                  setNewChannelAgents(channel.agent_ids);
                  setEditingMembers(true);
                  setShowNewChannel(true);
                }}>{es ? "Gestionar miembros" : "Manage members"}</button>}
                {admin && <button
                  className="v2-btn v2-btn-secondary"
                  style={{ alignSelf: "flex-start", padding: "4px 12px", fontSize: 12.5, color: "var(--v2-error)" }}
                  onClick={onDeleteChannel}
                >
                  {t("v2.boardDeleteChannel")}
                </button>}
              </div>
            )}
          </section>

          {admin && showNewChannel && (
            <form className="v2-card" style={{ marginBottom: 16 }} onSubmit={onCreateChannel}>
              <div className="v2-card-header">
                <h2 className="v2-card-title">{editingMembers ? channel?.name : t("v2.boardNewChannelTitle")}</h2>
              </div>
              <div className="v2-card-body" style={{ display: "flex", flexDirection: "column", gap: 14 }}>
                {!editingMembers && <><div className="v2-field">
                  <label htmlFor="board-name" className="v2-field-label">{t("v2.boardChannelName")}</label>
                  <input
                    id="board-name"
                    className="v2-input"
                    aria-label={t("v2.boardChannelName")}
                    value={newChannelName}
                    onChange={(e) => setNewChannelName(e.target.value)}
                    required
                    maxLength={128}
                  />
                </div>
                <div className="v2-field">
                  <label htmlFor="board-description" className="v2-field-label">{t("v2.boardChannelDescription")}</label>
                  <textarea
                    id="board-description"
                    className="v2-input"
                    style={{ minHeight: 60 }}
                    value={newChannelDescription}
                    onChange={(e) => setNewChannelDescription(e.target.value)}
                    maxLength={4000}
                  />
                </div></>}
                <div className="v2-field">
                  <label htmlFor="board-agents" className="v2-field-label">{t("v2.boardChannelAgents")}</label>
                  <select
                    id="board-agents"
                    aria-label={t("v2.boardChannelAgents")}
                    className="v2-select"
                    multiple
                    size={Math.min(6, Math.max(3, agentesParaNuevoCanal.length))}
                    value={newChannelAgents}
                    onChange={(e) =>
                      setNewChannelAgents([...e.target.selectedOptions].map((o) => o.value))
                    }
                  >
                    {agentesParaNuevoCanal.map((agent) => (
                      <option key={agent.id} value={agent.id}>
                        {agent.friendly_name || agent.name}
                      </option>
                    ))}
                  </select>
                </div>
                <fieldset>
                  <legend className="v2-field-label">{es ? "Personas invitadas" : "Invited people"}</legend>
                  {users?.filter((u) => u.role !== "admin").map((u) => (
                    <label key={u.id} style={{ display: "block" }}>
                      <input type="checkbox" checked={newChannelUsers.includes(u.id)} onChange={(e) => setNewChannelUsers(e.target.checked ? [...newChannelUsers, u.id] : newChannelUsers.filter((id) => id !== u.id))} />
                      {" "}{u.display_name} (@{u.username})
                    </label>
                  ))}
                </fieldset>
                <button className="v2-btn v2-btn-primary" style={{ alignSelf: "flex-start" }} disabled={createChannel.isPending || savingMembers || !users}>
                  {editingMembers ? (es ? "Guardar miembros" : "Save members") : t("v2.boardCreateChannel")}
                </button>
              </div>
            </form>
          )}

          {channel && <MapPreview channelId={channel.id} />}
          {channel && <div className="v2-grid-2" style={{ alignItems: "start" }}>
            <div style={{ display: "flex", flexDirection: "column", gap: 16 }}>
              <form className="v2-card" onSubmit={onCreateTask}>
                <div className="v2-card-header">
                  <h2 className="v2-card-title">{t("v2.boardNewTask")}</h2>
                </div>
                <div className="v2-card-body" style={{ display: "flex", flexDirection: "column", gap: 14 }}>
                  <div className="v2-field">
                    <label htmlFor="board-task-name" className="v2-field-label">{t("v2.boardTaskTitle")}</label>
                    <input
                      id="board-task-name"
                      className="v2-input"
                      value={newTaskTitle}
                      onChange={(e) => setNewTaskTitle(e.target.value)}
                      required
                      maxLength={512}
                    />
                  </div>
                  <div className="v2-field">
                    <label htmlFor="board-task-body" className="v2-field-label">{t("v2.boardTaskBody")}</label>
                    <textarea
                      id="board-task-body"
                      className="v2-input"
                      style={{ minHeight: 60 }}
                      value={newTaskBody}
                      onChange={(e) => setNewTaskBody(e.target.value)}
                      maxLength={32000}
                    />
                  </div>
                  <div style={{ display: "flex", gap: 12 }}>
                    <div className="v2-field" style={{ flex: 1 }}>
                      <label htmlFor="board-priority" className="v2-field-label">{t("v2.boardPriority")}</label>
                      <input
                        id="board-priority"
                        className="v2-input"
                        type="number"
                        min={0}
                        max={9}
                        value={newTaskPriority}
                        onChange={(e) => setNewTaskPriority(Number(e.target.value))}
                      />
                    </div>
                    <div className="v2-field" style={{ flex: 2 }}>
                      <label htmlFor="board-depends" className="v2-field-label">{t("v2.boardDependsOn")}</label>
                      <input
                        id="board-depends"
                        className="v2-input"
                        placeholder="1, 3"
                        value={newTaskDepends}
                        onChange={(e) => setNewTaskDepends(e.target.value)}
                      />
                    </div>
                  </div>
                  <button className="v2-btn v2-btn-primary" style={{ alignSelf: "flex-start" }} disabled={createTask.isPending || !channelId}>
                    {t("v2.boardCreateTask")}
                  </button>
                </div>
              </form>

              <section className="v2-card">
                <div className="v2-card-header">
                  <h2 className="v2-card-title">{t("v2.boardColumns")}</h2>
                  <select
                    className="v2-select"
                    style={{ width: "auto", fontSize: 12.5 }}
                    value={estado}
                    onChange={(e) => setEstado(e.target.value)}
                  >
                    <option value="">{t("v2.boardAllStates")}</option>
                    {STATUS_ORDER.map((s) => (
                      <option key={s} value={s}>
                        {statusLabels[s]}
                      </option>
                    ))}
                  </select>
                </div>
                <div className="v2-card-body" style={{ display: "flex", flexDirection: "column", gap: 12 }}>
                  {STATUS_ORDER.map((status) => {
                    const list = tasksByStatus.get(status) ?? [];
                    if (!list.length) return null;
                    return (
                      <div key={status}>
                        <div className="v2-agent-meta" style={{ marginBottom: 6 }}>
                          {statusLabels[status]} ({list.length})
                        </div>
                        <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
                          {list.map((task) => (
                            <button
                              key={task.id}
                              className="v2-btn v2-btn-secondary"
                              style={{ justifyContent: "space-between", textAlign: "left", padding: "10px 14px", whiteSpace: "normal", overflowWrap: "anywhere", flexWrap: "wrap" }}
                              onClick={() => setParams({ channel: channelId, ...(task.id !== taskId && { task: task.id }) }, { replace: true })}
                            >
                              <span>
                                <span className="v2-mono" style={{ fontSize: 11, opacity: 0.7 }}>
                                  #{task.number}
                                </span>{" "}
                                {task.title}
                                <div className="v2-agent-meta" style={{ marginTop: 2 }}>
                                  {task.assigned_agent_name && <>{task.assigned_agent_name} · </>}
                                  {t("v2.boardAttempts", { count: task.attempt_count })}
                                  {task.waiting_for.length > 0 && (
                                    <> · {t("v2.boardWaiting", { numbers: task.waiting_for.join(", #") })}</>
                                  )}
                                  {task.blocked_reason && (
                                    <> · {t("v2.boardBlockedReason", { reason: task.blocked_reason.slice(0, 120) })}</>
                                  )}
                                </div>
                              </span>
                              <span className="v2-pill" data-tone={statusTone(task.status)}>
                                <span className="v2-pill-dot" />
                                {statusLabels[task.status]}
                              </span>
                            </button>
                          ))}
                        </div>
                      </div>
                    );
                  })}
                  {tasks.length === 0 && (
                    <div className="v2-empty">
                      <p className="v2-empty-title">{t("v2.boardNoTasks")}</p>
                    </div>
                  )}
                  {tasksPage && tasksPage.total > tasks.length && tasks.length < PAGE_CAP && (
                    <button
                      className="v2-btn v2-btn-secondary"
                      style={{ alignSelf: "flex-start" }}
                      onClick={() => setLimite((n) => Math.min(PAGE_CAP, n + PAGE_SIZE))}
                    >
                      {t("v2.boardLoadMore", { shown: tasks.length, total: tasksPage.total })}
                    </button>
                  )}
                  {tasksPage && tasksPage.total > tasks.length && tasks.length >= PAGE_CAP && (
                    <div className="v2-agent-meta">
                      {t("v2.boardTooMany", { shown: tasks.length, total: tasksPage.total })}
                    </div>
                  )}
                </div>
              </section>
            </div>

            <section className="v2-card" style={{ position: "sticky", top: 16 }}>
              <div className="v2-card-header">
                <h2 className="v2-card-title">{t("v2.boardTaskDetail")}</h2>
              </div>
              {detail ? (
                <div className="v2-card-body" style={{ display: "flex", flexDirection: "column", gap: 14 }}>
                  <div>
                    <span className="v2-mono" style={{ fontSize: 11, opacity: 0.7 }}>
                      #{detail.number}
                    </span>
                    <h3 style={{ margin: "4px 0 8px", fontSize: 16, fontWeight: 600 }}>{detail.title}</h3>
                    <span className="v2-pill" data-tone={statusTone(detail.status)}>
                      <span className="v2-pill-dot" />
                      {statusLabels[detail.status]}
                    </span>
                    <div className="v2-agent-meta" style={{ marginTop: 8 }}>
                      {detail.assigned_agent_name && <>{detail.assigned_agent_name} · </>}
                      {t("v2.boardAttempts", { count: detail.attempt_count })}
                    </div>
                  </div>
                  <div>
                    <div className="v2-field-label">{t("v2.boardRequest")}</div>
                    <p style={{ whiteSpace: "pre-wrap", fontSize: 13.5, lineHeight: 1.5 }}>{detail.body}</p>
                  </div>
                  {detail.blocked_reason && (
                    <div style={{ padding: "10px 14px", border: "1px solid var(--v2-warning)", borderRadius: 8 }}>
                      <div className="v2-field-label" style={{ color: "var(--v2-warning)" }}>
                        {t("v2.boardBlockedLabel")}
                      </div>
                      <p style={{ whiteSpace: "pre-wrap", fontSize: 13 }}>{detail.blocked_reason}</p>
                    </div>
                  )}
                  {detail.depends_on.length > 0 && (
                    <div className="v2-agent-meta">
                      {t("v2.boardDependsList", { numbers: detail.depends_on.join(", #") })}
                      {detail.waiting_for.length > 0 && (
                        <> — {t("v2.boardWaiting", { numbers: detail.waiting_for.join(", #") })}</>
                      )}
                    </div>
                  )}
                  {detail.result && (
                    <div style={{ padding: "10px 14px", border: "1px solid var(--v2-border)", borderRadius: 8 }}>
                      <div className="v2-field-label">{t("v2.boardResult")}</div>
                      <p style={{ whiteSpace: "pre-wrap", fontSize: 13 }}>{detail.result}</p>
                    </div>
                  )}
                  <div>
                    <div className="v2-field-label">{t("v2.boardThread")}</div>
                    <div style={{ display: "flex", flexDirection: "column", gap: 8, marginTop: 6 }}>
                      {detail.posts.map((post) => (
                        <div key={post.id} style={{ padding: "8px 12px", border: "1px solid var(--v2-border)", borderRadius: 8 }}>
                          <div className="v2-agent-meta">
                            {post.author_name ?? post.author_type} ·{" "}
                            {post.kind === "update" && post.author_type === "user"
                              ? t("v2.boardComment")
                              : POST_KIND_LABEL[post.kind]
                                ? t(POST_KIND_LABEL[post.kind])
                                : post.kind}{" "}
                            ·{" "}
                            {new Date(post.created_at).toLocaleString()}
                          </div>
                          <p style={{ whiteSpace: "pre-wrap", fontSize: 13, marginTop: 4 }}>{post.body}</p>
                        </div>
                      ))}
                    </div>
                  </div>
                  {canManageTask && detail.status === "blocked" && (
                    <button
                      className="v2-btn v2-btn-primary"
                      style={{ alignSelf: "flex-start" }}
                      onClick={() => onAction(detail.id, "unblock")}
                      disabled={taskAction.isPending}
                    >
                      {t("v2.boardUnblock")}
                    </button>
                  )}
                  {canManageTask && ["ready", "assigned", "in_progress", "blocked"].includes(detail.status) && (
                    <button
                      className="v2-btn v2-btn-secondary"
                      style={{ alignSelf: "flex-start", color: "var(--v2-error)" }}
                      onClick={() => onAction(detail.id, "cancel")}
                      disabled={taskAction.isPending}
                    >
                      {t("v2.boardCancel")}
                    </button>
                  )}
                  {canManageTask && detail.status === "failed" && (
                    <button
                      className="v2-btn v2-btn-primary"
                      style={{ alignSelf: "flex-start" }}
                      onClick={() => onAction(detail.id, "requeue")}
                      disabled={taskAction.isPending}
                    >
                      {t("v2.boardRequeue")}
                    </button>
                  )}
                  {!["done", "failed", "cancelled"].includes(detail.status) && (
                    <form onSubmit={onComment}>
                      <div className="v2-field">
                        <label htmlFor="board-comment" className="v2-field-label">{t("v2.boardComment")}</label>
                        <textarea
                          id="board-comment"
                          className="v2-input"
                          style={{ minHeight: 48 }}
                          value={comment}
                          onChange={(e) => setComment(e.target.value)}
                          maxLength={32000}
                        />
                      </div>
                      <button
                        className="v2-btn v2-btn-secondary"
                        style={{ alignSelf: "flex-start", marginTop: 8 }}
                        disabled={createPost.isPending || !comment.trim()}
                      >
                        {t("v2.boardCommentSend")}
                      </button>
                    </form>
                  )}
                </div>
              ) : (
                <div className="v2-empty">
                  <p className="v2-empty-title">{t("v2.boardSelectTask")}</p>
                </div>
              )}
            </section>
          </div>}
        </>
      )}
    </div>
  );
}
