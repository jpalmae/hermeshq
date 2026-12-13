import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { apiClient } from "./client";
import type { Agent } from "../types/api";

export interface AgentTemplate {
  id: string;
  name: string;
  description?: string | null;
  config: Partial<Agent>;
}

export function useTemplates(enabled = true) {
  return useQuery({
    queryKey: ["templates"],
    queryFn: async () => {
      const { data } = await apiClient.get("/templates");
      return data as AgentTemplate[];
    },
    enabled,
  });
}

export function useCreateTemplate() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async ({ id, ...payload }: Partial<AgentTemplate>) => {
      const { data } = id ? await apiClient.put(`/templates/${id}`, payload) : await apiClient.post("/templates", payload);
      return data;
    },
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: ["templates"] });
    },
  });
}

export function useTemplateActions() {
  const client = useQueryClient();
  const remove = useMutation({
    mutationFn: (id: string) => apiClient.delete(`/templates/${id}`),
    onSuccess: () => client.invalidateQueries({queryKey:["templates"]}),
  });
  const deploy = useMutation({
    mutationFn: async ({id, name, node}: {id:string; name:string; node:string}) => {
      const {data} = await apiClient.post<Agent>(`/agents/from-template/${id}`, {
        name, friendly_name: name, node_id:node, slug: "",
      });
      return data;
    },
    onSuccess: () => client.invalidateQueries({queryKey:["agents"]}),
  });
  return { remove, deploy };
}
