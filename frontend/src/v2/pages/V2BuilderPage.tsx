import { useNavigate } from "react-router-dom";

import { AiAgentBuilder } from "../../components/AiAgentBuilder";
import { useSessionStore } from "../../stores/sessionStore";
import { useI18n } from "../../lib/i18n";

export function V2BuilderPage() {
  const navigate = useNavigate();
  const {locale, t} = useI18n();
  const user = useSessionStore(s => s.user);
  if (user?.role !== "admin") return <p>{t("v2.adminAccessRequired")}</p>;

  return (
    <div style={{ maxWidth: 1240, margin: "0 auto" }}>
      <div className="v2-page-header">
        <div>
          <h1 className="v2-page-title">✨ {t("agentBuilder.title")}</h1>
          <p className="v2-page-subtitle">{locale === "es" ? "Describe el agente que necesitas y revisa el diseño antes de crearlo." : "Describe your agent and review its design before creation."}</p>
        </div>
      </div>
      <AiAgentBuilder
        key={user.id}
        userId={user.id}
        onCreated={(agentId) => navigate(`/v2/agents/${agentId}`)}
      />
    </div>
  );
}
