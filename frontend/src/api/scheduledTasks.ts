import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { apiClient } from "./client";
import type { ScheduledTask } from "../types/api";

export function useScheduledTasks() {
  return useQuery({
    queryKey: ["scheduled-tasks"],
    queryFn: async () => {
      const { data } = await apiClient.get("/scheduled-tasks");
      return data as ScheduledTask[];
    },
    refetchInterval: 10000,
  });
}

export function useCreateScheduledTask() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (payload: Record<string, unknown>) => {
      const { data } = await apiClient.post<ScheduledTask>("/scheduled-tasks", payload);
      return data;
    },
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: ["scheduled-tasks"] });
    },
  });
}

export function useDeleteScheduledTask() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (scheduledTaskId: string) => {
      await apiClient.delete(`/scheduled-tasks/${scheduledTaskId}`);
      return scheduledTaskId;
    },
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: ["scheduled-tasks"] });
      await queryClient.invalidateQueries({ queryKey: ["tasks"] });
    },
  });
}

export function useUpdateScheduledTask() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async ({ id, ...payload }: Record<string, unknown> & { id: string }) => {
      const { data } = await apiClient.put<ScheduledTask>(`/scheduled-tasks/${id}`, payload);
      return data;
    },
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: ["scheduled-tasks"] });
    },
  });
}

export function useRunScheduledTaskNow() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (scheduledTaskId: string) => {
      const { data } = await apiClient.post<ScheduledTask>(`/scheduled-tasks/${scheduledTaskId}/run`);
      return data;
    },
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: ["scheduled-tasks"] });
      await queryClient.invalidateQueries({ queryKey: ["tasks"] });
    },
  });
}

/** Formato tal como se guarda: vacío = sin formato (null), para no versionar una definición sin cambios. */
export function formatoParaGuardar(texto: string | null | undefined): string | null {
  const limpio = (texto ?? "").trim();
  return limpio ? limpio : null;
}

/** Lo que se aprueba es exactamente lo que se vio: prompt, horario y formato (el backend rechaza un formato distinto). */
type Approval = Pick<ScheduledTask, "cron_expression" | "prompt" | "output_format" | "definition_version"> &
  Partial<Pick<ScheduledTask, "timezone" | "updated_at">> & { destinations?: string[] };

export function cuerpoDeAprobacion(schedule: Approval) {
  return {
    cron_expression: schedule.cron_expression,
    prompt: schedule.prompt,
    output_format: formatoParaGuardar(schedule.output_format),
    timezone: schedule.timezone,
    definition_version: schedule.definition_version,
    updated_at: schedule.updated_at,
    destinations: schedule.destinations,
  };
}

export function useApproveScheduledTask() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (schedule: Approval & { id: string }) => {
      const { data } = await apiClient.post<ScheduledTask>(
        `/scheduled-tasks/${schedule.id}/approve`,
        cuerpoDeAprobacion(schedule),
      );
      return data;
    },
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: ["scheduled-tasks"] });
    },
  });
}

export interface ScheduleActivity {
  owner: string | null;
  destinations: string[];
  choices: { id: string; label: string }[];
  delivery_key_id: string | null;
  runs: {
    id: string;
    status: string;
    expected: string | null;
    queued: string;
    started: string | null;
    finished: string | null;
    deliveries: import("../types/openapi").components["schemas"]["DeliveryRead"][];
    manual_web: boolean;
    notifications: { status: string; created: string; received: string | null }[];
  }[];
  skipped: { at: string; reason: string; expected: string | null }[];
}

export async function getScheduleActivity(id: string) {
  return (await apiClient.get<ScheduleActivity>(`/scheduled-tasks/${id}/activity`)).data;
}

export function useSetScheduleDestination(id: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: async (key: string) => apiClient.patch(`/scheduled-tasks/${id}`, { delivery_key_id: key || null }),
    onSuccess: () => client.invalidateQueries({ queryKey: ["scheduled-tasks"] }),
  });
}
