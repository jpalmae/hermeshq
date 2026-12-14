import { Link } from "react-router-dom";
import { useMemo } from "react";

import { useAgents, useAgentAction } from "../../api/agents";
import { useDashboardTasks, useFleetHealth, useTaskAnalytics } from "../../api/dashboard";
import { v2toast, extractErrorMessage } from "../toast";
import { AgentAvatar } from "../../components/AgentAvatar";
import { AreaChart, DonutChart, HBarChart, formatDuration } from "../charts";
import { useI18n } from "../../lib/i18n";
import { useSessionStore } from "../../stores/sessionStore";
import { MapPreview } from "../components/MapPreview";

function statusTone(status: string): "success" | "error" | "warn" | "neutral" {
  if (status === "running") return "success";
  if (status === "error" || status === "failed") return "error";
  if (status === "starting" || status === "paused") return "warn";
  return "neutral";
}

function taskTone(status: string): "success" | "error" | "warn" | "info" | "neutral" {
  if (status === "completed") return "success";
  if (status === "failed" || status === "cancelled") return "error";
  if (status === "running") return "info";
  if (status === "queued") return "warn";
  return "neutral";
}

function shortDate(iso: string, locale: string): string {
  const d = new Date(iso);
  return d.toLocaleDateString(locale, { day: "numeric", month: "short", timeZone:"UTC" });
}

export function V2Dashboard() {
  const { t, locale } = useI18n();
  const admin = useSessionStore(s => s.user?.role === "admin");
  const es = locale === "es";
  const { data: agents, isLoading: agentsLoading } = useAgents();
  const { data: health, isLoading: healthLoading } = useFleetHealth();
  const metrics = useTaskAnalytics(14);
  const analytics = metrics.data;
  const runs = useDashboardTasks();
  const startAgent = useAgentAction("start");
  const stopAgent = useAgentAction("stop");

  const running = (agents ?? []).filter((a) => a.status === "running").length;
  const errored = (agents ?? []).filter((a) => a.status === "error").length;
  const recentTasks = runs.data ?? [];
  const statusTotals=Object.values(analytics?.time_series ?? {}).reduce((total,day)=>({
    queued: total.queued+(day.queued ?? 0),
    running: total.running+(day.running ?? 0),
  }),{queued:0,running:0});

  const trendSeries = useMemo(() => {
    if (!analytics?.time_series) return [];
    const days = Object.keys(analytics.time_series).sort();
    const completed = { name: t("v2.completed"), color: "var(--v2-success)", points: [] as { label: string; value: number }[] };
    const failed = { name: t("v2.failed"), color: "var(--v2-danger)", points: [] as { label: string; value: number }[] };
    const other = { name: t("v2.other"), color: "var(--v2-text-muted)", points: [] as { label: string; value: number }[] };
    for (const day of days) {
      const bucket = analytics.time_series[day] ?? {};
      const label = shortDate(day,locale);
      completed.points.push({ label, value: bucket.completed ?? 0 });
      failed.points.push({ label, value: bucket.failed ?? 0 });
      const otherCount = Object.entries(bucket)
        .filter(([k]) => k !== "completed" && k !== "failed")
        .reduce((sum, [, v]) => sum + v, 0);
      other.points.push({ label, value: otherCount });
    }
    return [completed, failed, other];
  }, [analytics, t,locale]);

  const agentStatusSegments = useMemo(() => {
    const breakdown = health?.status_breakdown ?? {};
    return [
      { label: t("v2.running"), value: breakdown.running ?? 0, color: "var(--v2-success)" },
      { label: t("v2.stopped"), value: breakdown.stopped ?? 0, color: "var(--v2-text-muted)" },
      { label: t("v2.errorLabel"), value: breakdown.error ?? 0, color: "var(--v2-danger)" },
      { label: t("v2.starting"), value: breakdown.starting ?? 0, color: "var(--v2-warning)" },
    ].filter((s) => s.value > 0 || s.label === t("v2.running"));
  }, [health, t]);

  const topFailing = useMemo(
    () =>
      (analytics?.top_failing_agents ?? []).slice(0, 5).map((a) => ({
        label: a.agent_name,
        value: a.fail_count,
        color: "var(--v2-danger)",
      })),
    [analytics],
  );

  const successRate = analytics?.totals?.success_rate ?? null;

  async function handleStart(agentId: string, name: string) {
    try {
      await startAgent.mutateAsync(agentId);
      v2toast.success(t("v2.agentStarted", { name }));
    } catch (error) {
      v2toast.error(extractErrorMessage(error, t("v2.failedToStart", { name })));
    }
  }

  async function handleStop(agentId: string, name: string) {
    try {
      await stopAgent.mutateAsync(agentId);
      v2toast.success(t("v2.agentStopped", { name }));
    } catch (error) {
      v2toast.error(extractErrorMessage(error, t("v2.failedToStop", { name })));
    }
  }

  return (
    <div>
      <div className="v2-page-header">
        <div>
          <h1 className="v2-page-title">{t("v2.fleetOverview")}</h1>
          <p className="v2-page-subtitle">
            {agents ? `${agents.length} ${t("v2.agentsConfigured")} · ${running} ${t("v2.running")}` : "—"}
          </p>
        </div>
        <div style={{display:"flex",gap:8}}>
          <Link to="/v2/approvals" className="v2-btn v2-btn-secondary">{es?"Aprobaciones":"Approvals"}</Link>
          {admin && <Link to="/v2/agents?new=1" className="v2-btn v2-btn-primary">{t("v2.newAgent")}</Link>}
        </div>
      </div>

      {(metrics.isError || metrics.isPaused) && (
        <div className="v2-refresh-alert" role="alert">
          {t("dashboard.metricsError")}
          <button className="v2-btn v2-btn-secondary" onClick={() => void metrics.refetch()}>{t("v2.retry")}</button>
        </div>
      )}
      <div className="v2-kpi-strip">
        <div className="v2-kpi" data-tone={running > 0 ? "success" : undefined}>
          <div className="v2-kpi-label">{t("v2.running")}</div>
          <div className="v2-kpi-value">{agents ? running : "—"}</div>
          <div className="v2-kpi-hint">{t("v2.activeNow")}</div>
        </div>
        <div className="v2-kpi" data-tone={errored > 0 ? "error" : undefined}>
          <div className="v2-kpi-label">{t("v2.errors")}</div>
          <div className="v2-kpi-value">{agents ? errored : "—"}</div>
          <div className="v2-kpi-hint">{t("v2.needAttention")}</div>
        </div>
        <div className="v2-kpi" data-tone={successRate === null ? undefined : successRate < 90 ? "warn" : "success"}>
          <div className="v2-kpi-label">{t("v2.successRate")}</div>
          <div className="v2-kpi-value">{!analytics ? "—" : successRate !== null ? `${successRate}%` : es ? "Sin datos" : "No data"}</div>
          {analytics && <div className="v2-kpi-hint">{t("v2.lastNDays", { n: analytics.period_days })} · {analytics.totals.evaluated} {es ? "evaluadas" : "evaluated"} · {analytics.totals.partial} {es ? "parciales" : "partial"} · {analytics.totals.cancelled} {es ? "canceladas" : "cancelled"}</div>}
          {analytics && <div className="v2-kpi-hint">{statusTotals.queued} {es?"en cola":"queued"} · {statusTotals.running} {es?"en curso":"running"} · {analytics.totals.failed} {es?"fallidas":"failed"}</div>}
        </div>
        <div className="v2-kpi">
          <div className="v2-kpi-label">{t("v2.avgCompletion")}</div>
          <div className="v2-kpi-value" style={{ fontSize: 24 }}>
            {analytics?.completion_metrics && successRate !== null ? formatDuration(analytics.completion_metrics.avg_seconds) : "—"}
          </div>
          <div className="v2-kpi-hint">
            p95 {analytics?.completion_metrics && successRate !== null ? formatDuration(analytics.completion_metrics.p95_seconds) : "—"}
          </div>
        </div>
      </div>

      <MapPreview />
      <div className="v2-grid-2 v2-section" style={{ alignItems: "stretch" }}>
        <section className="v2-card">
          <div className="v2-card-header">
            <h2 className="v2-card-title">{t("v2.taskVolume")}</h2>
          </div>
          <div className="v2-card-body">
            {!analytics ? (
              <p className="v2-empty-text">{metrics.isLoading ? t("v2.loading") : t("dashboard.unavailable")}</p>
            ) : trendSeries.length > 0 && trendSeries[0].points.length > 0 ? (
              <AreaChart series={trendSeries} height={190} stacked />
            ) : (
              <div className="v2-empty">
                <p className="v2-empty-text">{t("v2.noTaskDataYet")}</p>
              </div>
            )}
          </div>
        </section>

        <div style={{ display: "flex", flexDirection: "column", gap: 16 }}>
          <section className="v2-card">
            <div className="v2-card-header">
              <h2 className="v2-card-title">{t("v2.fleetStatus")}</h2>
            </div>
            <div className="v2-card-body">
              {health ? (
                <DonutChart
                  segments={agentStatusSegments}
                  size={130}
                  centerValue={Object.values(health.status_breakdown).reduce((sum, count) => sum + count, 0)}
                  centerLabel={t("v2.agents")}
                />
              ) : (
                <p className="v2-empty-text">{healthLoading ? t("v2.loading") : t("dashboard.unavailable")}</p>
              )}
            </div>
          </section>

          {topFailing.length > 0 ? (
            <section className="v2-card">
              <div className="v2-card-header">
                <h2 className="v2-card-title">{t("v2.topFailingAgents")}</h2>
              </div>
              <div className="v2-card-body">
                <HBarChart bars={topFailing} formatValue={(v) => `${v} ${t("v2.fails")}`} />
              </div>
            </section>
          ) : null}
        </div>
      </div>

      <div className="v2-grid-2">
        <section className="v2-card">
          <div className="v2-card-header">
            <h2 className="v2-card-title">{t("v2.agents")}</h2>
            <Link to="/v2/agents" className="v2-btn v2-btn-ghost" style={{ fontSize: 12 }}>
              {t("v2.viewAll")} →
            </Link>
          </div>
          <div>
            {agentsLoading ? (
              <div style={{ padding: 20 }}>
                <div className="v2-skeleton" style={{ height: 48, marginBottom: 8 }} />
                <div className="v2-skeleton" style={{ height: 48, marginBottom: 8 }} />
                <div className="v2-skeleton" style={{ height: 48 }} />
              </div>
            ) : !agents ? (
              <p className="v2-card-body v2-empty-text">{t("dashboard.unavailable")}</p>
            ) : agents.length === 0 ? (
              <div className="v2-empty">
                <p className="v2-empty-title">{t("v2.noAgentsYet")}</p>
                <p className="v2-empty-text">{admin ? t("v2.createFirstAgent") : es ? "Pide al administrador que te asigne un agente." : "Ask an administrator to assign you an agent."}</p>
                {admin && <div className="v2-empty-action">
                  <Link to="/v2/agents?new=1" className="v2-btn v2-btn-primary">{t("v2.createAgent")}</Link>
                </div>}
              </div>
            ) : (
              agents.slice(0, 6).map((agent) => {
                const name = agent.friendly_name || agent.name;
                const isRunning = agent.status === "running";
                return (
                  <div key={agent.id} className="v2-agent-row">
                    <Link to={`/v2/agents/${agent.id}`} style={{ display: "flex", alignItems: "center", gap: 14, flex: 1, textDecoration: "none", color: "inherit", minWidth: 0 }}>
                      <AgentAvatar agent={agent} sizeClass="h-9 w-9" roundedClass="rounded-lg" />
                      <div style={{ minWidth: 0 }}>
                        <div className="v2-agent-name">{name}</div>
                        <div className="v2-agent-meta">{agent.model?.split("/").pop() ?? agent.provider}</div>
                      </div>
                    </Link>
                    <span className="v2-pill" data-tone={statusTone(agent.status)}>
                      <span className="v2-pill-dot" />
                      {agent.status}
                    </span>
                    {isRunning ? (
                      admin && <button
                        className="v2-btn v2-btn-secondary"
                        style={{ padding: "5px 10px", fontSize: 12 }}
                        disabled={stopAgent.isPending}
                        onClick={() => void handleStop(agent.id, name)}
                      >
                        {t("v2.stop")}
                      </button>
                    ) : (
                      <button
                        className="v2-btn v2-btn-secondary"
                        style={{ padding: "5px 10px", fontSize: 12 }}
                        disabled={startAgent.isPending}
                        onClick={() => void handleStart(agent.id, name)}
                      >
                        {t("v2.start")}
                      </button>
                    )}
                  </div>
                );
              })
            )}
          </div>
        </section>

        <section className="v2-card">
          <div className="v2-card-header">
            <h2 className="v2-card-title">{t("v2.recentTasks")}</h2>
            <Link to="/v2/tasks" className="v2-btn v2-btn-ghost" style={{ fontSize: 12 }}>
              {es ? "Ejecuciones" : "Runs"} →
            </Link>
          </div>
          <div>
            {(runs.isError || runs.isPaused) && (
              <div className="v2-refresh-alert" role="alert">
                {t("dashboard.tasksError")}
                <button className="v2-btn v2-btn-secondary" onClick={() => void runs.refetch()}>{t("v2.retry")}</button>
              </div>
            )}
            {runs.isLoading ? (
              <p className="v2-card-body v2-empty-text">{t("v2.loading")}</p>
            ) : !runs.data ? null : recentTasks.length === 0 ? (
              <div className="v2-empty">
                <p className="v2-empty-title">{t("v2.noTasksYet")}</p>
                <p className="v2-empty-text">{t("v2.noTasksDispatched")}</p>
              </div>
            ) : (
              recentTasks.map((task) => (
                <div key={task.id} className="v2-agent-row" style={{ gap: 10 }}>
                  <div style={{ flex: 1, minWidth: 0 }}>
                    <div className="v2-agent-name" style={{ fontSize: 13, whiteSpace: "nowrap", overflow: "hidden", textOverflow: "ellipsis" }}>
                      <Link to={`/v2/tasks?task=${task.id}`}>{task.title || task.prompt.slice(0, 60)}</Link>
                    </div>
                    <div className="v2-agent-meta">
                      {(agents ?? []).find((a) => a.id === task.agent_id)?.friendly_name ?? task.agent_id.slice(0, 8)}
                    </div>
                  </div>
                  <span className="v2-pill" data-tone={taskTone(task.status)}>
                    <span className="v2-pill-dot" />
                    {task.metadata?.resultado_incompleto ? (es ? "Parcial" : "Partial") : task.status}
                  </span>
                </div>
              ))
            )}
          </div>
        </section>
      </div>

      {(health?.recent_errors?.length ?? 0) > 0 ? (
        <section className="v2-card v2-section" style={{ marginTop: 16 }}>
          <div className="v2-card-header">
            <h2 className="v2-card-title" style={{ color: "var(--v2-danger)" }}>{t("v2.needsAttention")}</h2>
          </div>
          <div>
            {health!.recent_errors.slice(0, 5).map((error, i) => (
              <div key={i} className="v2-agent-row">
                <span className="v2-pill" data-tone="error">
                  <span className="v2-pill-dot" />
                  {t("v2.error")}
                </span>
                <div style={{ flex: 1, minWidth: 0 }}>
                  <div className="v2-agent-name" style={{ fontSize: 13 }}>{error.agent_name}</div>
                  <div className="v2-agent-meta" style={{ whiteSpace: "nowrap", overflow: "hidden", textOverflow: "ellipsis" }}>
                    {error.message ?? t("v2.unknownError")}
                  </div>
                </div>
              </div>
            ))}
          </div>
        </section>
      ) : null}
    </div>
  );
}
