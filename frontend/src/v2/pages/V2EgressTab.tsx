import { useState } from "react";

import { useEgressSettings, useUpdateEgressExtras } from "../../api/settings";
import { useI18n } from "../../lib/i18n";
import { DomainListEditor } from "../components/DomainListEditor";
import { v2toast, extractErrorMessage } from "../toast";

function Dominios({ dominios }: { dominios: string[] }) {
  if (dominios.length === 0) {
    return <p className="v2-field-hint">—</p>;
  }
  return (
    <div style={{ display: "flex", flexWrap: "wrap", gap: 6 }}>
      {dominios.map((dominio) => (
        <span
          key={dominio}
          className="v2-badge v2-mono"
          style={{ background: "var(--v2-bg-sunken)", color: "var(--v2-text-secondary)", fontSize: 12, padding: "3px 8px", borderRadius: 6 }}
        >
          {dominio}
        </span>
      ))}
    </div>
  );
}

export function V2EgressTab() {
  const { t, locale } = useI18n();
  const { data, isLoading, isError, refetch } = useEgressSettings();
  const guardar = useUpdateEgressExtras();
  const [draft, setDraft] = useState<{ extras: string[]; expected_revision: string } | null>(null);

  if (isError) return <div role="alert" className="v2-refresh-alert">{t("dashboard.unavailable")} <button className="v2-btn v2-btn-secondary" onClick={() => void refetch()}>{t("v2.retry")}</button></div>;
  if (isLoading || !data) {
    return (
      <div style={{ padding: 20 }}>
        <div className="v2-skeleton" style={{ height: 200 }} />
      </div>
    );
  }

  const extras = draft?.extras ?? data.extras;
  const conflict = !!draft && draft.expected_revision !== data.revision;
  const sinCambios = [...extras].sort().join(",") === [...data.extras].sort().join(",");

  async function guardarCambios() {
    try {
      const resultado = await guardar.mutateAsync(sinCambios ? null : draft);
      setDraft(null);
      if (resultado.applied) {
        v2toast.success(t("v2.egressSaved"));
      } else {
        v2toast.error(t("v2.egressNotApplied"));
      }
    } catch (e) {
      void refetch();
      v2toast.error(extractErrorMessage(e, t("v2.egressSaveFailed")));
    }
  }

  return (
    <div>
      <div style={{ marginBottom: 16 }}>
        <h2 className="v2-page-title" style={{ fontSize: 20 }}>{t("v2.egressTab")}</h2>
        <p className="v2-page-subtitle">{t("v2.egressDesc")}</p>
      </div>

      <div className="v2-check-grid">
        <section className="v2-card">
          <div className="v2-card-header"><h2 className="v2-card-title">{t("v2.egressFromEnvironment")}</h2></div>
          <div className="v2-card-body" style={{ display: "flex", flexDirection: "column", gap: 10 }}>
            <Dominios dominios={data.from_environment} />
            <p className="v2-field-hint">{t("v2.egressFromEnvironmentHint")}</p>
          </div>
        </section>

        <section className="v2-card">
          <div className="v2-card-header"><h2 className="v2-card-title">{t("v2.egressExtras")}</h2></div>
          <div className="v2-card-body">
            <DomainListEditor
              domains={extras}
              onChange={items => setDraft({ extras: items, expected_revision: draft?.expected_revision ?? data.revision })}
              label={t("v2.egressExtras")}
              hint={`${t("v2.domainHint")} ${t("v2.egressExtrasHint")}`}
              reserved={data.from_environment}
            />
          </div>
        </section>

        <section className="v2-card" style={{ gridColumn: "1 / -1" }}>
          <div className="v2-card-header"><h2 className="v2-card-title">{data.applied ? t("v2.egressEffective") : locale === "es" ? "Lista guardada" : "Saved list"} ({data.effective.length})</h2></div>
          <div className="v2-card-body" style={{ display: "flex", flexDirection: "column", gap: 14 }}>
            <p className="v2-field-hint">{locale === "es" ? "Revisión guardada" : "Saved revision"}: {data.revision?.slice(0, 12)} · Proxy: {data.proxy_revision?.slice(0, 12) ?? "—"}</p>
            {!data.applied && <p role="alert">{t("v2.egressNotApplied")}</p>}
            <Dominios dominios={data.effective} />
            {conflict && <div role="alert">{locale === "es" ? "Otra persona cambió la lista." : "The saved list changed."}
              <button className="v2-btn" onClick={() => setDraft(null)}>{locale === "es" ? "Recargar lista guardada" : "Reload saved list"}</button>
            </div>}
            {!!data.history?.length && <details>
              <summary>{locale === "es" ? "Historial de cambios" : "Change history"}</summary>
              {data.history.map(item => <p key={item.at}>{new Date(item.at).toLocaleString()} · {item.actor ?? "—"}
                {item.added.length > 0 && ` · + ${item.added.join(", ")}`}
                {item.removed.length > 0 && ` · − ${item.removed.join(", ")}`}
              </p>)}
            </details>}
            <div style={{ display: "flex", gap: 10 }}>
              <button className="v2-btn v2-btn-primary" onClick={() => void guardarCambios()} disabled={conflict || sinCambios || guardar.isPending}>
                {t("v2.egressSave")}
              </button>
              {sinCambios && !data.applied ? <button className="v2-btn v2-btn-secondary" disabled={guardar.isPending} onClick={() => void guardarCambios()}>{t("v2.retry")}</button> : sinCambios && <span className="v2-field-hint" style={{ alignSelf: "center" }}>{t("v2.egressNoChanges")}</span>}
            </div>
          </div>
        </section>
      </div>
    </div>
  );
}
