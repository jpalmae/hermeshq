import { useEffect, useState } from "react";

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
  const { t } = useI18n();
  const { data, isLoading } = useEgressSettings();
  const guardar = useUpdateEgressExtras();
  const [extras, setExtras] = useState<string[] | null>(null);

  useEffect(() => {
    if (data && extras === null) {
      setExtras(data.extras);
    }
  }, [data, extras]);

  if (isLoading || !data || extras === null) {
    return (
      <div style={{ padding: 20 }}>
        <div className="v2-skeleton" style={{ height: 200 }} />
      </div>
    );
  }

  const lista = extras;
  const sinCambios = [...lista].sort().join(",") === [...data.extras].sort().join(",");

  async function guardarCambios() {
    try {
      const resultado = await guardar.mutateAsync(lista);
      if (resultado.applied) {
        v2toast.success(t("v2.egressSaved"));
      } else {
        v2toast.error(t("v2.egressNotApplied"));
      }
    } catch (e) {
      v2toast.error(extractErrorMessage(e, t("v2.egressSaveFailed")));
    }
  }

  return (
    <div>
      <div style={{ marginBottom: 16 }}>
        <h2 className="v2-page-title" style={{ fontSize: 20 }}>{t("v2.egressTab")}</h2>
        <p className="v2-page-subtitle">{t("v2.egressDesc")}</p>
      </div>

      <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 20, alignItems: "start" }}>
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
              onChange={setExtras}
              label={t("v2.egressExtras")}
              hint={`${t("v2.domainHint")} ${t("v2.egressExtrasHint")}`}
              reserved={data.from_environment}
            />
          </div>
        </section>

        <section className="v2-card" style={{ gridColumn: "1 / -1" }}>
          <div className="v2-card-header"><h2 className="v2-card-title">{t("v2.egressEffective")} ({data.effective.length})</h2></div>
          <div className="v2-card-body" style={{ display: "flex", flexDirection: "column", gap: 14 }}>
            <Dominios dominios={data.effective} />
            <div style={{ display: "flex", gap: 10 }}>
              <button className="v2-btn v2-btn-primary" onClick={() => void guardarCambios()} disabled={sinCambios || guardar.isPending}>
                {t("v2.egressSave")}
              </button>
              {sinCambios ? <span className="v2-field-hint" style={{ alignSelf: "center" }}>{t("v2.egressNoChanges")}</span> : null}
            </div>
          </div>
        </section>
      </div>
    </div>
  );
}
