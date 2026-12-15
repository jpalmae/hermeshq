import { useMutation, useQueries, useQuery, useQueryClient } from "@tanstack/react-query";

import { apiClient } from "./client";
import type { Task, TaskBoardUpdate } from "../types/api";

export const BOARD_COLUMNS = ["inbox", "planned", "running", "blocked", "review", "done", "failed"];
export const PAGE_SIZE = 100;

export function useTasks(agentId?: string, page?: number, conversationOnly = false) {
  return useQuery({
    queryKey: ["tasks", agentId ?? "all", conversationOnly ? "conversation" : page ?? "recent"],
    queryFn: async () => {
      const { data } = await apiClient.get<Task[]>("/tasks", {
        params: {agent_id: agentId || undefined, conversation_only: conversationOnly || undefined, ...(page === undefined ? {} : {limit:PAGE_SIZE+1,offset:page*PAGE_SIZE})},
      });
      return data;
    },
    refetchInterval: 5000,
  });
}

export function useTaskDetail(id: string | null) {
  return useQuery({
    queryKey: ["task",id],
    enabled: !!id,
    queryFn: async () => (await apiClient.get<Task>(`/tasks/${id}`)).data,
    refetchInterval: q => TERMINAL_STATUSES.has(q.state.data?.status ?? "") ? false : 3000,
    retry: false,
  });
}

const TERMINAL_STATUSES = new Set(["completed", "failed", "cancelled"]);

function needsMessageDetails(task: Task): boolean {
  if (task.messages_json || task.response?.trim()) {
    return false;
  }
  return task.status === "running" || TERMINAL_STATUSES.has(task.status);
}

export function useConversationTaskDetails(tasks: Task[]): Record<string, Task> {
  const pending = tasks.filter(needsMessageDetails);
  return useQueries({
    queries: pending.map((task) => {
      const isRunning = task.status === "running";
      return {
        queryKey: ["task", task.id] as const,
        queryFn: async () => {
          const { data } = await apiClient.get<Task>(`/tasks/${task.id}`);
          return data;
        },
        staleTime: isRunning ? 0 : Infinity,
        refetchInterval: isRunning ? 2000 : false,
      };
    }),
    combine: (results) => {
      const details: Record<string, Task> = {};
      for (const result of results) {
        if (result.data) {
          details[result.data.id] = result.data;
        }
      }
      return details;
    },
  });
}

export function useCreateTask() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (payload: Record<string, unknown>) => {
      const { data } = await apiClient.post<Task>("/tasks", payload);
      return data;
    },
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: ["tasks"] });
      await queryClient.invalidateQueries({ queryKey: ["dashboard"] });
      await queryClient.invalidateQueries({ queryKey: ["agents"] });
    },
  });
}

export function useCancelTask() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (taskId: string) => {
      const { data } = await apiClient.post<Task>(`/tasks/${taskId}/cancel`);
      return data;
    },
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: ["tasks"] });
      await queryClient.invalidateQueries({ queryKey: ["dashboard"] });
    },
  });
}

export function useDeleteTask() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (taskId: string) => {
      await apiClient.delete(`/tasks/${taskId}`);
    },
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: ["tasks"] });
      await queryClient.invalidateQueries({ queryKey: ["dashboard"] });
    },
  });
}

export function useUpdateTaskBoard() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async ({ taskId, payload }: { taskId: string; payload: TaskBoardUpdate }) => {
      const { data } = await apiClient.patch<Task>(`/tasks/${taskId}/board`, payload);
      return data;
    },
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: ["tasks"] });
      await queryClient.invalidateQueries({ queryKey: ["dashboard"] });
    },
  });
}
