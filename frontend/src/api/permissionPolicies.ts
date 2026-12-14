import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { apiClient } from "./client";

export interface PermissionPolicy {
  id: string;
  name: string;
  description: string | null;
  tool_rules: {
    allow?: string[];
    deny?: string[];
    deny_delegation?: boolean;
  };
  path_rules: {
    allow_paths?: string[];
    deny_paths?: string[];
  };
  command_rules: {
    allow?: string[];
    deny?: string[];
  };
  network_rules: {
    inherit?: boolean;
    allow_domains?: string[];
    deny_domains?: string[];
    deny_all?: boolean;
  };
  approval_rules: {
    require_approval_for?: string[];
    auto_approve_threshold?: string;
  };
  is_system: boolean;
  created_at: string;
  updated_at: string;
}

export interface PermissionPolicyCreate {
  name: string;
  description?: string | null;
  tool_rules?: PermissionPolicy["tool_rules"];
  path_rules?: PermissionPolicy["path_rules"];
  command_rules?: PermissionPolicy["command_rules"];
  network_rules?: PermissionPolicy["network_rules"];
  approval_rules?: PermissionPolicy["approval_rules"];
}

export type PolicyChange = Partial<PermissionPolicyCreate> & { expected_updated_at?: string };

export interface PolicyImpact {
  agents: string[];
  templates: string[];
  history: { id: string; at: string; actor: string; previous: PermissionPolicyCreate }[];
}

export interface PermissionTestResult {
  allowed: boolean;
  reason: string | null;
  policy_name: string | null;
  requires_approval: boolean;
  tool_loaded?: boolean | null;
  indeterminate?: boolean;
}

export type EffectiveNetworkMode = "open" | "closed" | "installation";

export interface EffectivePermissions {
  network: { mode: EffectiveNetworkMode; allow_domains: string[]; deny_domains: string[]; source: string };
  toolsets: string[];
  disabled_toolsets: string[];
  full_access: boolean;
  model_hosts: string[];
  blocked_model_hosts: string[];
  policy_error?: string | null;
  revision: string;
}

export function usePolicyImpact(id?: string) {
  return useQuery({
    enabled: !!id,
    queryKey: ["policy-impact", id],
    queryFn: async () => (await apiClient.get<PolicyImpact>(`/permission-policies/${id}/impact`)).data,
    retry: false,
  });
}

export function useRestorePolicy() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async ({ id, version, updatedAt }: { id: string; version: string; updatedAt: string }) =>
      (await apiClient.post<PermissionPolicy>(`/permission-policies/${id}/restore/${version}`, null, {
        params: { expected_updated_at: updatedAt },
      })).data,
    onSuccess: async () => {
      await Promise.all(["permission-policies", "effective-permissions", "policy-impact", "agents"].map(
        key => qc.invalidateQueries({ queryKey: [key] }),
      ));
    },
  });
}

export function usePermissionPolicies() {
  return useQuery({
    queryKey: ["permission-policies"],
    queryFn: async () => {
      const { data } = await apiClient.get<PermissionPolicy[]>("/permission-policies");
      return data;
    },
  });
}

export function useCreatePermissionPolicy() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (payload: PermissionPolicyCreate) => {
      const { data } = await apiClient.post<PermissionPolicy>("/permission-policies", payload);
      return data;
    },
    onSuccess: async () => {
      await qc.invalidateQueries({ queryKey: ["permission-policies"] });
      await qc.invalidateQueries({ queryKey: ["effective-permissions"] });
    },
  });
}

export function useUpdatePermissionPolicy() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async ({ id, payload }: { id: string; payload: PolicyChange }) => {
      const { data } = await apiClient.put<PermissionPolicy>(`/permission-policies/${id}`, payload);
      return data;
    },
    onSuccess: async () => {
      await qc.invalidateQueries({ queryKey: ["permission-policies"] });
      await qc.invalidateQueries({ queryKey: ["effective-permissions"] });
      await qc.invalidateQueries({ queryKey: ["policy-impact"] });
      await qc.invalidateQueries({ queryKey: ["agents"] });
    },
  });
}

export function useDeletePermissionPolicy() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (id: string) => {
      await apiClient.delete(`/permission-policies/${id}`);
    },
    onSuccess: async () => {
      await qc.invalidateQueries({ queryKey: ["permission-policies"] });
      await qc.invalidateQueries({ queryKey: ["effective-permissions"] });
    },
  });
}

export function useEffectivePermissions(agentId: string) {
  return useQuery({
    queryKey: ["effective-permissions", agentId],
    queryFn: async () => {
      const { data } = await apiClient.get<EffectivePermissions>(`/agents/${agentId}/effective-permissions`);
      return data;
    },
  });
}

export function useTestPermission() {
  return useMutation({
    mutationFn: async ({ agentId, tool, input }: { agentId: string; tool: string; input: Record<string, unknown> }) => {
      const { data } = await apiClient.post<PermissionTestResult>(
        `/agents/${agentId}/test-permission`,
        { tool, input },
      );
      return data;
    },
  });
}
