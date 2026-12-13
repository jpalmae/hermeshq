import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import { apiClient } from "../../api/client";
import { useI18n } from "../../lib/i18n";
import { useSessionStore } from "../../stores/sessionStore";
import type { components } from "../../types/openapi";

export type Delivery = components["schemas"]["DeliveryRead"];

const labels: Record<string, [string, string]> = {
  pending: ["Pendiente de recogida", "Awaiting pickup"],
  expired: ["Venció sin confirmación", "Expired without confirmation"],
  ack: ["Recogido por el conector", "Picked up by connector"],
  sent: ["Enviado", "Sent"],
  received: ["Recepción confirmada", "Receipt confirmed"],
  read: ["Lectura confirmada", "Read confirmed"],
  failed: ["Entrega fallida", "Delivery failed"],
  no_destination: [
    "Sin destino disponible. Revisa el canal y las preferencias.",
    "No destination available. Check the channel and preferences.",
  ],
  rejected: ["Destino rechazado", "Destination rejected"],
  unreachable: ["Destino no disponible", "Destination unreachable"],
  timeout: ["Tiempo de espera agotado", "Timed out"],
  provider_error: ["Error del proveedor", "Provider error"],
  attachment_error: ["Error en el adjunto", "Attachment error"],
  cron: ["Programación", "Schedule"],
  segundo_plano: ["Segundo plano", "Background job"],
  respuesta_tardia: ["Respuesta diferida", "Late reply"],
  progreso: ["Progreso", "Progress"],
  delegacion: ["Delegación", "Delegation"],
  traspaso: ["Paso a segundo plano", "Background handoff"],
};

export function DeliveryItem({ item, links = false }: { item: Delivery; links?: boolean }) {
  const { locale } = useI18n();
  const es = locale === "es";
  const label = (key: string) => labels[key]?.[es ? 0 : 1] ?? key;
  const stamp = (date: string) => <time dateTime={date}>{new Date(date).toLocaleString(locale)}</time>;
  const tone =
    item.stage === "failed" || item.stage === "expired"
      ? "error"
      : item.stage === "read" || item.stage === "received"
        ? "success"
        : item.stage === "pending"
          ? "warn"
          : "info";
  const events = Object.entries(item.events).sort((a, b) => Date.parse(a[1]) - Date.parse(b[1]));
  return (
    <article className="v2-delivery">
      <div className="v2-check-line">
        <strong>{item.destination ?? (es ? "Sin destino" : "No destination")}</strong>
        {item.recipient && <span>@{item.recipient}</span>}
        <span className="v2-pill" data-tone={tone}>
          {label(item.stage)}
        </span>
      </div>
      <div className="v2-agent-meta">
        {item.origin && `${label(item.origin)} · `}
        {stamp(item.created)}
      </div>
      {item.stage === "ack" && (
        <p>{es ? "Envío al destinatario sin confirmar." : "Sending to the recipient is unconfirmed."}</p>
      )}
      {item.stage === "sent" && <p>{es ? "Sin confirmación de recepción." : "No delivery receipt."}</p>}
      {item.stage === "received" && <p>{es ? "Sin acuse de lectura." : "No read receipt."}</p>}
      {item.stage === "failed" && item.failure && <p>{label(item.failure)}</p>}
      <details>
        <summary>{es ? "Historial del aviso" : "Notification history"}</summary>
        <ol>
          <li>
            {es ? "Registro" : "Recorded"} · {stamp(item.created)}
          </li>
          {events.map(([key, at]) => (
            <li key={key}>
              {label(key)} · {stamp(at)}
              {key === "failed" && item.failure ? ` · ${label(item.failure)}` : ""}
            </li>
          ))}
        </ol>
        <small>
          {es ? "Horas de registro en el servidor" : "Server recording times"} · ID {item.id}
        </small>
      </details>
      {links && (
        <div className="v2-check-line">
          {item.task_id && <Link to={`/v2/tasks?task=${item.task_id}`}>{es ? "Ver ejecución" : "View run"} ↗</Link>}
          {item.schedule_id && (
            <Link to={`/v2/schedules?schedule=${item.schedule_id}`}>
              {es ? "Ver programación" : "View schedule"} ↗
            </Link>
          )}
        </div>
      )}
    </article>
  );
}

export function DeliveryHistory({
  agentId,
  taskId,
}: { agentId: string; taskId?: never } | { agentId?: never; taskId: string }) {
  const { locale, t } = useI18n();
  const es = locale === "es";
  const [page, setPage] = useState(0);
  const userId = useSessionStore((s) => s.user?.id);
  const size = 20;
  const path = taskId ? `/tasks/${taskId}/deliveries` : `/agents/${agentId}/deliveries`;
  const history = useQuery({
    queryKey: ["deliveries", path, page, userId],
    enabled: !!userId,
    queryFn: async () =>
      (
        await apiClient.get<Delivery[]>(path, {
          params: taskId ? undefined : { offset: page * size, limit: size + 1 },
        })
      ).data,
    refetchInterval: 15000,
    retry: false,
  });
  const rows = taskId ? history.data : history.data?.slice(0, size);
  if (taskId && !history.isError && !rows?.length) return null;
  return (
    <section className="v2-card v2-section">
      <div className="v2-card-header">
        <h2 className="v2-card-title">{es ? "Entregas de avisos" : "Notification deliveries"}</h2>
        <button
          className="v2-btn v2-btn-secondary"
          disabled={history.isFetching}
          onClick={() => void history.refetch()}
        >
          {history.isError ? t("v2.retry") : es ? "Actualizar" : "Refresh"}
        </button>
      </div>
      <div className="v2-card-body">
        {history.isLoading && t("v2.loading")}
        {history.isError && (
          <p role="alert">{es ? "No se pudo actualizar el historial." : "Delivery history unavailable."}</p>
        )}
        {history.isSuccess && !rows?.length && (
          <p>{es ? "No hay avisos registrados." : "No notifications recorded."}</p>
        )}
        {rows?.map((item) => (
          <DeliveryItem key={item.id} item={item} links={!!agentId} />
        ))}
        {!!agentId && (page > 0 || (history.data?.length ?? 0) > size) && (
          <div className="v2-check-line">
            <button className="v2-btn" disabled={!page} onClick={() => setPage(page - 1)}>
              ← {es ? "Anteriores" : "Previous"}
            </button>
            <span>{page + 1}</span>
            <button className="v2-btn" disabled={(history.data?.length ?? 0) <= size} onClick={() => setPage(page + 1)}>
              {es ? "Siguientes" : "Next"} →
            </button>
          </div>
        )}
      </div>
    </section>
  );
}
