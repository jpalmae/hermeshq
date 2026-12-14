import { lazy, Suspense, useState } from "react";
import { Link } from "react-router-dom";
import { useI18n } from "../../lib/i18n";

const AgentMap = lazy(() => import("../map/AgentMap").then(m => ({ default: m.AgentMap })));

export function MapPreview({ agentId, channelId }: { agentId?: string; channelId?: string }) {
  const { t, locale } = useI18n();
  const es = locale === "es";
  const [open, setOpen] = useState(!!agentId);
  const target = channelId ? `?view=dependencies&channel=${channelId}` : agentId ? `?agent=${agentId}` : "";
  return (
    <div style={{ marginBottom: 18 }}>
      {!agentId && <div className="v2-check-line" style={{ marginBottom: open ? 10 : 0 }}>
        <button className="v2-btn v2-btn-secondary" aria-expanded={open} onClick={() => setOpen(!open)}>
          {open ? "▾ " : "▸ "}{channelId ? (es ? "Mapa de dependencias" : "Dependency map") : t("dashboard.agentMap")}
        </button>
        {!open && <Link to={`/v2/map${target}`}>{es ? "Abrir mapa" : "Open map"} →</Link>}
      </div>}
      {open && <Suspense fallback={<p>{t("v2.loading")}</p>}>
        <AgentMap compact key={channelId ?? agentId} agentId={agentId} channelId={channelId} />
      </Suspense>}
    </div>
  );
}
