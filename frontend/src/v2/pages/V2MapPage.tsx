import { useI18n } from "../../lib/i18n";
import { AgentMap } from "../map/AgentMap";

export function V2MapPage() {
  const { t, locale } = useI18n();
  return (
    <>
      <div className="v2-page-header">
        <div>
          <h1 className="v2-page-title">{t("dashboard.agentMap")}</h1>
          <p className="v2-page-subtitle">{locale === "es"
            ? "Selecciona una tarjeta para explorar sus relaciones. Arrástrala para organizar tu vista."
            : "Select a card to explore its relationships. Drag it to arrange your view."}</p>
        </div>
      </div>
      <AgentMap />
    </>
  );
}
