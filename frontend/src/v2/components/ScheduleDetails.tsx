import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import { apiClient } from "../../api/client";
import { getScheduleActivity, useSetScheduleDestination } from "../../api/scheduledTasks";
import { useI18n } from "../../lib/i18n";
import { useSessionStore } from "../../stores/sessionStore";
import { isValidCron } from "../../lib/cron";
import { DeliveryItem } from "./DeliveryHistory";

export function SchedulePreview({
  cron,
  zone,
  onChange,
}: {
  cron: string;
  zone: string;
  onChange: (z: string) => void;
}) {
  const { locale } = useI18n();
  const es = locale === "es";
  const [preview, setPreview] = useState(false);
  const dates = useQuery({
    queryKey: ["cron-preview", cron, zone],
    enabled: preview && isValidCron(cron) && !!zone,
    queryFn: async () =>
      (await apiClient.get<string[]>("/scheduled-tasks/preview", { params: { cron, timezone: zone } })).data,
    retry: false,
  });
  return (
    <>
      <label className="v2-field-label">
        {es ? "Zona horaria" : "Time zone"}
        <input
          className="v2-input"
          required
          value={zone}
          onChange={(e) => {
            setPreview(false);
            onChange(e.target.value);
          }}
        />
      </label>
      <button
        type="button"
        className="v2-btn v2-btn-secondary"
        disabled={!zone || !isValidCron(cron)}
        onClick={() => setPreview(!preview)}
      >
        {es ? "Próximas tres ejecuciones" : "Next three runs"}
      </button>
      {preview &&
        (dates.isError ? (
          <p role="alert">{es ? "Revisa la zona y el horario." : "Check time zone and schedule."}</p>
        ) : (
          dates.data?.map((d) => (
            <div key={d} className="v2-agent-meta">
              {new Date(d).toLocaleString(locale, { timeZone: zone })} · {zone}
            </div>
          ))
        ))}
    </>
  );
}

export function ScheduleHistory({ id }: { id: string }) {
  const [open, setOpen] = useState(false);
  const { locale, t } = useI18n();
  const es = locale === "es";
  const userId = useSessionStore((s) => s.user?.id);
  const history = useQuery({
    queryKey: ["scheduled-tasks", "activity", id, userId],
    queryFn: () => getScheduleActivity(id),
    enabled: open && !!userId,
    refetchInterval: open ? 10000 : false,
  });
  const info = history.data;
  const destination = useSetScheduleDestination(id);
  const date = (value: string | null) => (value ? new Date(value).toLocaleString(locale) : "—");
  return (
    <details onToggle={(e) => setOpen(e.currentTarget.open)}>
      <summary>{es ? "Destino e historial" : "Destination and history"}</summary>
      {history.isError ? (
        <button onClick={() => void history.refetch()}>{t("v2.retry")}</button>
      ) : (
        info && (
          <>
            <p>
              {info.owner || "—"} · {info.destinations.join(", ") || (es ? "Sin destino" : "No destination")}
            </p>
            {(!!info.choices.length || !!info.delivery_key_id) && (
              <label>
                {es ? "Destino de avisos automáticos" : "Automatic notification destination"}
                <select
                  className="v2-select"
                  value={info.delivery_key_id || ""}
                  disabled={destination.isPending}
                  onChange={(event) => destination.mutate(event.target.value)}
                >
                  <option value="">{es ? "Automático según preferencias" : "Automatic from preferences"}</option>
                  {info.delivery_key_id && !info.choices.some((c) => c.id === info.delivery_key_id) && (
                    <option disabled value={info.delivery_key_id}>
                      {es ? "Destino inactivo" : "Inactive destination"}
                    </option>
                  )}
                  {info.choices.map((c) => (
                    <option key={c.id} value={c.id}>
                      {c.label}
                    </option>
                  ))}
                </select>
              </label>
            )}
            {destination.isError && <p role="alert">{t("v2.updateFailed")}</p>}
            <p className="v2-agent-meta">
              {es
                ? "Ejecución manual desde la web: resultado aquí, sin aviso al chat."
                : "Manual web runs return results here without a chat notification."}
            </p>
            {!info.runs.length && !info.skipped.length && (
              <p>{es ? "Sin ejecuciones registradas." : "No runs recorded."}</p>
            )}
            {info.runs.map((run) => (
              <article key={run.id} style={{ marginTop: 12 }}>
                <Link to={`/v2/tasks?task=${run.id}`}>
                  {date(run.queued)} · {run.status} ↗
                </Link>
                <p>
                  {es ? "Prevista" : "Expected"}: {date(run.expected)} · {es ? "Inicio" : "Start"}: {date(run.started)}{" "}
                  · {es ? "Fin" : "End"}: {date(run.finished)}
                </p>
                {run.deliveries?.length ? (
                  run.deliveries.map((d) => <DeliveryItem key={d.id} item={d} />)
                ) : (
                  <>
                    {!run.notifications.length && (
                      <p>
                        {run.manual_web
                          ? es
                            ? "Manual · sin aviso al chat"
                            : "Manual · no chat notification"
                          : es
                            ? "Sin entrega registrada"
                            : "No delivery recorded"}
                      </p>
                    )}
                    {run.notifications.map((n, index) => (
                      <p key={index}>
                        {date(n.received || n.created)} ·{" "}
                        {n.status === "delivered"
                          ? es
                            ? "Recogido por el canal · sin acuse de lectura"
                            : "Received by channel · no read receipt"
                          : n.status === "pending"
                            ? es
                              ? "Pendiente de entrega"
                              : "Pending delivery"
                            : n.status}
                      </p>
                    ))}
                  </>
                )}
              </article>
            ))}
            {info.skipped.map((s) => (
              <p key={s.at}>
                {date(s.expected || s.at)} ·{" "}
                {s.reason.endsWith("overlap")
                  ? es
                    ? "Omitida por solapamiento"
                    : "Skipped: overlap"
                  : es
                    ? "Omitida por retraso"
                    : "Skipped: late"}
              </p>
            ))}
          </>
        )
      )}
    </details>
  );
}
