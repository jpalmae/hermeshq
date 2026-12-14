import { useEffect, useRef } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useRealtimeStore } from "../stores/realtimeStore";
import { useSessionStore } from "../stores/sessionStore";
import type { components } from "../types/openapi";
import { apiClient, SUMMARY_TIMEOUT_MS } from "./client";

export type MapView = "hierarchy" | "communication" | "dependencies";
export type AgentMapData = components["schemas"]["AgentMapRead"];
export type MapAgent = components["schemas"]["MapAgent"];
export type MapTask = components["schemas"]["MapTask"];
export type MapTraffic = components["schemas"]["MapTraffic"];

export function useAgentMap(view: MapView, channel: string) {
  const user = useSessionStore(s => s.user);
  const client = useQueryClient();
  const scope = view === "dependencies" ? channel : "";
  const event = useRealtimeStore(s => s.events.find(e =>
    e.type.startsWith("agent.") || e.type === "board.updated" ||
    (e.type.startsWith("task.") && e.type !== "task.progress") ||
    (view === "communication" && e.type === "comms.message")
  ));
  const seen = useRef(event);
  useEffect(() => {
    if (!event || seen.current === event) return;
    const timer = window.setTimeout(() => {
      seen.current = event;
      void client.invalidateQueries({ queryKey: ["dashboard", "agent-map", user?.id, user?.role, view, scope] });
    }, 450);
    return () => window.clearTimeout(timer);
  }, [event, client, user?.id, user?.role, view, scope]);
  return useQuery({
    queryKey: ["dashboard", "agent-map", user?.id, user?.role, view, scope],
    queryFn: async ({ signal }) => {
      const { data } = await apiClient.get<AgentMapData>("/dashboard/agent-map", {
        params: { view, channel_id: scope || undefined },
        signal, timeout: SUMMARY_TIMEOUT_MS,
      });
      if (!Array.isArray(data?.agents) || !Array.isArray(data.channels) ||
          !Array.isArray(data.traffic) || !Array.isArray(data.tasks)) throw new Error("Invalid map");
      return data;
    },
    enabled: !!user,
    retry: false,
    refetchInterval: 15_000,
  });
}
