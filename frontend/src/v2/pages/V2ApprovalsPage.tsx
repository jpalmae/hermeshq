import { useQuery, useMutation } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import { apiClient } from "../../api/client";
import { useScheduledTasks } from "../../api/scheduledTasks";
import { useSessionStore } from "../../stores/sessionStore";
import { useI18n } from "../../lib/i18n";
import { extractErrorMessage, v2toast } from "../toast";

interface Approval {
  id: string;
  agent_id: string;
  tipo_accion: string;
  vista_previa: string;
  estado: string;
  envio_estado: string;
  expira_en: string;
  huella: string;
  conversacion_id: string;
  requiere_conciliacion: boolean;
}

export function V2ApprovalsPage() {
  const { locale, t } = useI18n();
  const es = locale === "es";
  const me = useSessionStore((s) => s.user);
  const schedules = useScheduledTasks();
  const awaiting = schedules.data?.filter((s) => s.owner_user_id === me?.id && s.approval_status === "pending");
  const items = useQuery({
    queryKey: ["approvals", me?.id],
    queryFn: async () => (await apiClient.get<Approval[]>("/aprobaciones")).data,
    refetchInterval: 15000,
  });
  const decision = useMutation({
    mutationFn: async ({ item, action, body }: { item: Approval; action: string; body?: object }) =>
      (await apiClient.post(`/aprobaciones/${item.id}/${action}`, body)).data,
    onSuccess: async (result) => {
      v2toast.success(result.mensaje || result.estado || t("v2.save"));
      await items.refetch();
    },
    onError: (e) => v2toast.error(extractErrorMessage(e)),
  });
  const pending = items.data?.filter((x) => x.estado === "pendiente" || x.requiere_conciliacion);
  return (
    <>
      <h1 className="v2-page-title">{es ? "Aprobaciones pendientes" : "Pending approvals"}</h1>
      {items.isError ? (
        <button onClick={() => void items.refetch()}>{t("v2.retry")}</button>
      ) : items.isLoading || schedules.isLoading ? (
        t("v2.loading")
      ) : (
        !pending?.length &&
        !awaiting?.length &&
        !schedules.isError && <p>{es ? "Sin acciones pendientes." : "No pending actions."}</p>
      )}
      {schedules.isError && (
        <button onClick={() => void schedules.refetch()}>
          {t("v2.schedules")} · {t("v2.retry")}
        </button>
      )}
      {awaiting?.map((s) => (
        <section key={s.id} className="v2-card v2-section">
          <h2 className="v2-card-header">
            {s.name} · {s.timezone}
          </h2>
          <div className="v2-card-body">
            <Link to={`/v2/schedules?agentId=${s.agent_id}&schedule=${s.id}`}>
              {es ? "Revisar programación" : "Review schedule"} ↗
            </Link>
          </div>
        </section>
      ))}
      {pending?.map((item) => {
        const body = { huella: item.huella, conversacion_id: item.conversacion_id };
        const button = (text: string, action: string, data?: object) => (
          <button
            className="v2-btn v2-btn-secondary"
            disabled={decision.isPending || items.isFetching || items.isError}
            onClick={() => decision.mutate({ item, action, body: data })}
          >
            {text}
          </button>
        );
        return (
          <section key={item.id} className="v2-card v2-section">
            <h2 className="v2-card-header">
              {item.tipo_accion} · {item.envio_estado} · {item.expira_en && new Date(item.expira_en).toLocaleString(locale)}
            </h2>
            <div className="v2-card-body">
              <Link to={`/v2/agents/${item.agent_id}`}>{es ? "Ver agente" : "View agent"}</Link>
              <pre style={{ whiteSpace: "pre-wrap" }}>{item.vista_previa}</pre>
              {item.estado === "pendiente" ? (
                <>
                  {button(es ? "Aprobar" : "Approve", "aprobar", body)}
                  {button(es ? "Rechazar" : "Reject", "rechazar", body)}
                </>
              ) : (
                <>
                  <p>
                    {es
                      ? "Resultado incierto. Comprueba si la acción se ejecutó antes de repetirla."
                      : "Uncertain outcome. Verify the operation before retrying."}
                  </p>
                  {item.tipo_accion.startsWith("correo.") ? (
                    button(es ? "Revisar enviados" : "Check sent mail", "conciliar")
                  ) : (
                    <>
                      {button(es ? "Sí se aplicó" : "Applied", "conciliar", { ejecutada: true })}
                      {button(es ? "No se aplicó" : "Not applied", "conciliar", { ejecutada: false })}
                    </>
                  )}
                </>
              )}
            </div>
          </section>
        );
      })}
    </>
  );
}
