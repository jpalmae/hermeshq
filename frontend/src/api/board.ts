import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { apiClient } from "./client";

export interface BoardChannel {
  id: string;
  slug: string;
  name: string;
  description: string | null;
  created_by_user_id: string | null;
  next_number: number;
  last_activity_at: string;
  created_at: string;
  updated_at: string;
  agent_ids: string[];
  user_ids: string[];
  open_tasks: number;
}

export interface BoardPost {
  id: string;
  board_task_id: string;
  author_type: string;
  author_user_id: string | null;
  author_agent_id: string | null;
  author_name: string | null;
  kind: string;
  body: string;
  created_at: string;
}

export interface BoardTask {
  id: string;
  channel_id: string;
  number: number;
  title: string;
  body: string;
  status: string;
  priority: number;
  labels: string[];
  created_by_user_id: string | null;
  created_by_agent_id: string | null;
  assigned_agent_id: string | null;
  assigned_agent_name: string | null;
  attempt_count: number;
  result: string | null;
  blocked_reason: string | null;
  depends_on: number[];
  waiting_for: number[];
  queued_at: string;
  last_activity_at: string;
  completed_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface BoardTaskDetail extends BoardTask {
  posts: BoardPost[];
}

export interface BoardTaskPage {
  items: BoardTask[];
  total: number;
}

export function useBoardChannels() {
  return useQuery({
    queryKey: ["board", "channels"],
    queryFn: async () => {
      const { data } = await apiClient.get<BoardChannel[]>("/board/channels");
      return data;
    },
    refetchInterval: 8000,
  });
}

export function useBoardTasks(channelId: string | null, estado?: string, limite = 50) {
  return useQuery({
    queryKey: ["board", "tasks", channelId, estado ?? "", limite],
    queryFn: async () => {
      const { data } = await apiClient.get<BoardTaskPage>(`/board/channels/${channelId}/tasks`, {
        params: { ...(estado ? { estado } : {}), limit: limite },
      });
      return data;
    },
    enabled: Boolean(channelId),
    refetchInterval: 5000,
  });
}

export function useBoardTaskDetail(taskId: string | null) {
  return useQuery({
    queryKey: ["board", "task", taskId],
    queryFn: async () => {
      const { data } = await apiClient.get<BoardTaskDetail>(`/board/tasks/${taskId}`);
      return data;
    },
    enabled: Boolean(taskId),
    refetchInterval: 5000,
  });
}

export function useCreateBoardChannel() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (payload: { name: string; description?: string; agent_ids?: string[]; user_ids?: string[] }) => {
      const { data } = await apiClient.post<BoardChannel>("/board/channels", payload);
      return data;
    },
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: ["board", "channels"] });
    },
  });
}

export function useSetBoardChannelAgents() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async ({ channelId, ids }: { channelId: string; ids: string[] }) => {
      const { data } = await apiClient.put<BoardChannel>(`/board/channels/${channelId}/agents`, { ids });
      return data;
    },
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: ["board", "channels"] });
    },
  });
}

export function useCreateBoardTask() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async ({
      channelId,
      ...payload
    }: {
      channelId: string;
      title: string;
      body?: string;
      priority?: number;
      labels?: string[];
      depends_on?: string[];
    }) => {
      const { data } = await apiClient.post<BoardTask>(`/board/channels/${channelId}/tasks`, payload);
      return data;
    },
    onSuccess: async (_data, variables) => {
      await queryClient.invalidateQueries({ queryKey: ["board", "tasks", variables.channelId] });
      await queryClient.invalidateQueries({ queryKey: ["board", "channels"] });
    },
  });
}

export function useBoardTaskAction() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async ({
      taskId,
      action,
      body,
    }: {
      taskId: string;
      action: "unblock" | "cancel" | "requeue";
      body?: Record<string, unknown>;
    }) => {
      const { data } = await apiClient.post<BoardTask>(`/board/tasks/${taskId}/${action}`, body ?? {});
      return data;
    },
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: ["board"] });
    },
  });
}

export function useCreateBoardPost() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async ({ taskId, body }: { taskId: string; body: string }) => {
      const { data } = await apiClient.post<BoardPost>(`/board/tasks/${taskId}/posts`, { body });
      return data;
    },
    onSuccess: async (_data, variables) => {
      await queryClient.invalidateQueries({ queryKey: ["board", "task", variables.taskId] });
    },
  });
}

export function useDeleteBoardChannel() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (channelId: string) => {
      await apiClient.delete(`/board/channels/${channelId}`);
    },
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: ["board", "channels"] });
    },
  });
}
