import { Link } from "react-router-dom";
import type { Task } from "../types/api";
import { apiClient } from "../api/client";
import { useI18n } from "../lib/i18n";
import { v2toast } from "../v2/toast";
import { DeliveryHistory } from "../v2/components/DeliveryHistory";
import { MarkdownText } from "./MarkdownText";

export function TaskFiles({ task, input = false }: { task: Task; input?: boolean }) {
  const { locale } = useI18n();
  const files = input ? task.metadata?.attachments : task.metadata?.response_attachments;
  if (!Array.isArray(files)) return null;
  async function download(id: string, name: string) {
    try {
      const { data } = await apiClient.get<Blob>(`/agents/${task.agent_id}/attachments/${encodeURIComponent(id)}`, {
        responseType: "blob",
      });
      const a = document.createElement("a");
      a.href = URL.createObjectURL(data);
      a.download = name;
      a.click();
      window.setTimeout(() => URL.revokeObjectURL(a.href), 1000);
    } catch {
      v2toast.error(locale === "es" ? "El archivo no está disponible." : "File unavailable.");
    }
  }
  return (
    <>
      {files.map((file) => {
        const id = file?.file_id ?? /^uploads\/([0-9a-f-]{36})\./i.exec(file?.path ?? "")?.[1];
        if (file?.deleted) return <small key={id}>{locale === "es" ? "Archivo eliminado" : "Deleted file"} · {file.filename}</small>;
        return (
          id && (
            <button key={id} className="v2-btn v2-btn-secondary" onClick={() => void download(id, file.filename || id)}>
              ↓ {file.filename || id}
            </button>
          )
        );
      })}
    </>
  );
}

export function ExecutionResult({ task }: { task: Task }) {
  const { locale } = useI18n();
  const es = locale === "es";
  const m = task.metadata || {};
  const source = m.board_task_id
    ? es
      ? "Tablero"
      : "Board"
    : m.scheduled_task_id
      ? es
        ? "Programación"
        : "Schedule"
      : m.delegated
        ? es
          ? "Delegación"
          : "Delegation"
        : m.source === "public_chat" ? (es ? "Chat público" : "Public chat")
        : m.conversation ? "Chat" : String(m.source || (es?"Consola":"Console"));
  return (
    <section className="v2-card v2-section">
      <div className="v2-card-header">
        <h2 className="v2-card-title">
          {source} · {task.title || task.id}
        </h2>
        <Link to={`/v2/agents/${task.agent_id}`}>{es ? "Ver agente" : "View agent"}</Link>
        <Link to={`/v2/audit?task=${task.id}`}>{es ? "Actividad" : "Activity"}</Link>
        {typeof m.scheduled_task_id==="string" && <Link to={`/v2/schedules?schedule=${m.scheduled_task_id}`}>{source}</Link>}
      </div>
      <div className="v2-card-body">
        <p>
          {m.resultado_incompleto ? (es ? "Parcial" : "Partial") : task.status} · {String(m.end_reason ?? "")}
        </p>
        <p className="v2-agent-meta">
          {[task.queued_at, task.started_at, task.completed_at]
            .map(
              (dt, i) =>
                `${(es ? ["Solicitud", "Inicio", "Fin"] : ["Requested", "Started", "Finished"])[i]}: ${dt ? new Date(dt).toLocaleString() : "—"}`,
            )
            .join(" · ")}
        </p>
        <details>
          <summary>{es ? "Instrucción" : "Prompt"}</summary>
          <p style={{ whiteSpace: "pre-wrap" }}>{task.prompt}</p>
          <TaskFiles task={task} input />
        </details>
        {task.error_message && <p role="alert">{task.error_message}</p>}
        {task.response && <MarkdownText>{task.response}</MarkdownText>}
        <TaskFiles task={task} />
        <DeliveryHistory key={task.id} taskId={task.id} />
        {!!task.tool_calls?.length && (
          <details>
            <summary>
              {es ? "Herramientas" : "Tools"} ({task.tool_calls.length})
            </summary>
            {task.tool_calls.map((c, i) => (
              <p key={i}>
                {c.name || (c as { tool?: string }).tool || "—"} · {c.status}
              </p>
            ))}
          </details>
        )}
      </div>
    </section>
  );
}
