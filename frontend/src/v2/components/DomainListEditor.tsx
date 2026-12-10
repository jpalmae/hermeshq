import { useState } from "react";

import { useI18n } from "../../lib/i18n";
import { errorDeDominio, normalizarDominio } from "../../lib/domainList";

export function DomainListEditor({
  domains,
  onChange,
  label,
  hint,
  reserved = [],
}: {
  domains: string[];
  onChange: (next: string[]) => void;
  label: string;
  hint?: string;
  reserved?: string[];
}) {
  const { t } = useI18n();
  const [borrador, setBorrador] = useState("");
  const [error, setError] = useState<string | null>(null);

  function añadir() {
    const dominio = normalizarDominio(borrador);
    if (!dominio) {
      setError("v2.domainInvalid");
      return;
    }
    const conflicto = errorDeDominio(dominio, domains, reserved);
    if (conflicto) {
      setError(conflicto);
      return;
    }
    onChange([...domains, dominio]);
    setBorrador("");
    setError(null);
  }

  return (
    <div className="v2-field">
      <label className="v2-field-label">{label}</label>
      <div style={{ display: "flex", gap: 8 }}>
        <input
          className="v2-input v2-mono"
          value={borrador}
          placeholder={t("v2.domainPlaceholder")}
          aria-label={label}
          onChange={(e) => {
            setBorrador(e.target.value);
            setError(null);
          }}
          onKeyDown={(e) => {
            if (e.key === "Enter") {
              e.preventDefault();
              añadir();
            }
          }}
        />
        <button className="v2-btn v2-btn-ghost" onClick={añadir} disabled={!borrador.trim()}>
          {t("v2.addDomain")}
        </button>
      </div>
      {domains.length > 0 ? (
        <div style={{ display: "flex", flexWrap: "wrap", gap: 6, marginTop: 8 }}>
          {domains.map((dominio) => (
            <span
              key={dominio}
              className="v2-badge"
              style={{
                display: "inline-flex",
                alignItems: "center",
                gap: 6,
                fontSize: 12,
                padding: "3px 8px",
                borderRadius: 6,
                background: "var(--v2-bg-sunken)",
                color: "var(--v2-text-secondary)",
              }}
            >
              <span className="v2-mono">{dominio}</span>
              <button
                type="button"
                aria-label={`${t("v2.removeDomain")} ${dominio}`}
                onClick={() => onChange(domains.filter((item) => item !== dominio))}
                style={{
                  background: "none",
                  border: "none",
                  color: "var(--v2-text-muted)",
                  cursor: "pointer",
                  padding: 0,
                  lineHeight: 1,
                }}
              >
                ×
              </button>
            </span>
          ))}
        </div>
      ) : null}
      {hint ? <span className="v2-field-hint">{hint}</span> : null}
      {error ? (
        <span className="v2-field-hint" role="alert" style={{ color: "var(--v2-danger)" }}>
          {t(error)}
        </span>
      ) : null}
    </div>
  );
}
