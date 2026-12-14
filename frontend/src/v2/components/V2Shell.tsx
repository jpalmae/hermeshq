import { Link, NavLink, Outlet } from "react-router-dom";
import { useContext } from "react";
import { StreamContext } from "../../hooks/useWebSocket";
import { useUpdateMyPreferences } from "../../api/auth";
import { resolveEffectiveThemeMode, useV2Theme } from "../../lib/theme";
import { v2toast } from "../toast";

import { useFleetHealth } from "../../api/dashboard";
import { useAgents } from "../../api/agents";
import { usePublicBranding } from "../../api/settings";
import { V2Brand } from "./V2Brand";
import { useI18n } from "../../lib/i18n";
import { useSessionStore } from "../../stores/sessionStore";
import { useV2ToastStore } from "../toast";

type V2Theme = "paper" | "slate" | "enterprise";

const THEME_LABELS: Record<V2Theme, string> = {
  paper: "Paper",
  slate: "Slate",
  enterprise: "Corp",
};

export function V2Shell() {
  const { t, locale } = useI18n();
  const es = locale === "es";
  const stream = useContext(StreamContext);
  const preferences = useUpdateMyPreferences();
  const { data: branding } = usePublicBranding();
  const appName = branding?.app_name || "HermesHQ";
  const metrics = useFleetHealth();
  const fleet = useAgents();
  const {data:health} = metrics;
  const {data:agents} = fleet;
  const currentUser = useSessionStore((state) => state.user);
  const toasts = useV2ToastStore((state) => state.toasts);
  const dismissToast = useV2ToastStore((state) => state.dismiss);

  const admin = currentUser?.role === "admin";
  const theme = useV2Theme(resolveEffectiveThemeMode(branding?.theme_mode,currentUser?.theme_preference));
  const healthUnavailable = metrics.isError || metrics.isPaused;
  const agentsUnavailable = fleet.isError || fleet.isPaused;
  const unavailable = healthUnavailable || agentsUnavailable;

  const errorAgents = (agents ?? []).filter((a) => a.status === "error").length;
  const recentErrors = health?.recent_errors?.length ?? 0;
  const healthTone = unavailable || errorAgents > 0 || recentErrors > 0 ? "error" : !health || !agents?.length ? "neutral" : "success";
  const healthText = unavailable ? t("dashboard.unavailable")
    : !health || !agents ? t("v2.loading")
    : !agents.length ? (es ? "Sin agentes" : "No agents")
    : errorAgents ? `${errorAgents} ${es ? "con error" : "in error"}`
    : recentErrors ? `${recentErrors} ${es ? "errores recientes" : "recent errors"}`
    : es ? "Sin errores recientes" : "No recent errors";

  const navItems = [
    { to: "/v2", label: t("nav.overview"), end: true },
    { to: "/v2/agents", label: t("nav.agents") },
    { to: "/v2/map", label: es ? "Mapa" : "Map" },
    ...(admin ? [{ to: "/v2/builder", label: es ? "Constructor" : "Builder" }] : []),
    { to: "/v2/tasks", label: es ? "Ejecuciones" : "Runs" },
    { to: "/v2/board", label: t("nav.board") },
    { to: "/v2/approvals", label: es ? "Aprobaciones" : "Approvals" },
    { to: "/v2/schedules", label: t("nav.schedules") },
    { to: "/v2/comms", label: t("nav.comms") },
    { to: "/v2/audit", label: es ? "Actividad" : "Activity" },
    ...(admin ? [{ to: "/v2/users", label: t("nav.users") }, { to: "/v2/nodes", label: t("v2.nodes") }, { to: "/v2/settings", label: t("nav.settings") }] : []),
  ];

  return (
    <div className="v2-root" data-v2theme={theme}>
      <header className="v2-topbar">
        <div className="v2-topbar-inner">
          <Link to="/v2" className="v2-brand">
            <V2Brand data={branding} />
          </Link>
          <nav className="v2-nav" aria-label={es ? "Principal" : "Main"}>
            {navItems.map((item) => (
              <NavLink
                key={item.to}
                to={item.to}
                end={item.end}
                className="v2-nav-link"
                style={({ isActive }) => (isActive ? { color: "var(--v2-text)", background: "var(--v2-bg-sunken)", fontWeight: 600 } : undefined)}
              >
                {item.label}
              </NavLink>
            ))}
          </nav>
          <Link to="/v2/agents" className="v2-health" data-tone={healthTone} title={health?.last_updated ? new Date(health.last_updated).toLocaleString() : healthText}>
            <span className="v2-health-dot" />
            {healthText}
          </Link>
          <div className="v2-theme-switcher">
            {(Object.keys(THEME_LABELS) as V2Theme[]).map((t) => (
              <button
                key={t}
                className="v2-theme-btn"
                data-active={theme === t}
                  disabled={preferences.isPending || !currentUser}
                  onClick={() => preferences.mutate({theme_preference: t === "paper" ? "light" : t === "slate" ? "dark" : "enterprise", locale_preference: currentUser?.locale_preference ?? "default"}, {
                    onSuccess: user => useSessionStore.getState().setUser(user),
                    onError: () => v2toast.error(es ? "No se guardó el tema" : "Theme not saved"),
                  })}
              >
                {THEME_LABELS[t]}
              </button>
            ))}
          </div>
          <Link to="/v2/account" className="v2-agent-avatar" style={{ width: 30, height: 30, fontSize: 12, textDecoration: "none" }} title={t("v2.myAccount")} aria-label={t("v2.myAccount")}>
            {(currentUser?.display_name || currentUser?.username || "U").slice(0, 1).toUpperCase()}
          </Link>
        </div>
      </header>

      <main className="v2-page">
        {unavailable && (
          <div className="v2-refresh-alert" role="alert">
            <span>
              {healthUnavailable && t("dashboard.healthError")} {agentsUnavailable && t("dashboard.agentsError")}
              {healthUnavailable && health?.last_updated && ` ${t("dashboard.lastUpdated")}: ${new Date(health.last_updated).toLocaleString()}`}
            </span>
            <button className="v2-btn v2-btn-secondary" onClick={() => {
              if (healthUnavailable) void metrics.refetch();
              if (agentsUnavailable) void fleet.refetch();
            }}>{t("v2.retry")}</button>
          </div>
        )}
        <Outlet context={{ theme }} />
      </main>

      <footer style={{ borderTop: "1px solid var(--v2-border)", padding: "14px 24px", display: "flex", justifyContent: "space-between", alignItems: "center", maxWidth: 1440, margin: "0 auto" }}>
        <span style={{ fontSize: 12, color: "var(--v2-text-muted)" }}>{appName} · {stream === "connected" ? (es ? "En vivo" : "Live") : (es ? "Eventos desconectados · consulta periódica" : "Events offline · polling")}</span>
        <div style={{ display: "flex", gap: 16 }}>
          <Link to="/v2/manual" style={{ fontSize: 12, color: "var(--v2-text-secondary)", textDecoration: "none" }}>{t("nav.manual")}</Link>
          <Link to="/v1" style={{ fontSize: 12, color: "var(--v2-text-secondary)", textDecoration: "none" }}>V1</Link>
        </div>
      </footer>

      <div className="v2-toast-stack">
        {toasts.map((toast) => (
          <div key={toast.id} className="v2-toast" data-tone={toast.tone} onClick={() => dismissToast(toast.id)}>
            {toast.message}
          </div>
        ))}
      </div>
    </div>
  );
}
