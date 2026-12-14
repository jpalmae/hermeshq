import type { components } from "../types/openapi";
import { apiClient } from "./client";

type Schema = components["schemas"];
export type AgentDraft = Schema["AgentDraft"];
export type AgentBuilderTurn = Schema["AgentBuilderTurn"];

const sessions = "/agent-builder/sessions";

export async function createBuilderSession(signal: AbortSignal) {
  const { data } = await apiClient.post<Schema["AgentBuilderSessionCreated"]>(sessions, null, { signal });
  return data.session_id;
}

export async function sendBuilderMessage(id: string, payload: Schema["AgentBuilderMessage"], signal: AbortSignal) {
  const { data } = await apiClient.post<AgentBuilderTurn>(`${sessions}/${id}/message`, payload, {
    headers: { Accept: "application/json" },
    signal,
    timeout: 170_000,
  });
  return data;
}

export async function finalizeAgent(id: string, overrides: Schema["BuilderOverrides"]) {
  const { data } = await apiClient.post<Schema["AgentBuilderFinalizeResult"]>(`${sessions}/${id}/finalize`, overrides);
  return data;
}
