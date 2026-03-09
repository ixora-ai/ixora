import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { apiFetch } from "./client";
import type {
  AdminConnectionResponse,
  ConnectionResponse,
  CreateConnectionRequest,
  CreateKeyRequest,
  CreateKeyResponse,
  KeyResponse,
  MeResponse,
  TestConnectionResponse,
  UpdateConnectionRequest,
} from "./types";

// ── Identity ────────────────────────────────────────────────────────────

export function useMe(enabled = true) {
  return useQuery<MeResponse>({
    queryKey: ["me"],
    queryFn: () => apiFetch("/auth/me"),
    enabled,
    retry: false,
  });
}

// ── Connections (user-scoped) ───────────────────────────────────────────

export function useConnections() {
  return useQuery<ConnectionResponse[]>({
    queryKey: ["connections"],
    queryFn: () => apiFetch("/auth/connections"),
  });
}

export function useCreateConnection() {
  const qc = useQueryClient();
  return useMutation<ConnectionResponse, Error, CreateConnectionRequest>({
    mutationFn: (data) =>
      apiFetch("/auth/connections", {
        method: "POST",
        body: JSON.stringify(data),
      }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["connections"] }),
  });
}

export function useUpdateConnection(id: string) {
  const qc = useQueryClient();
  return useMutation<ConnectionResponse, Error, UpdateConnectionRequest>({
    mutationFn: (data) =>
      apiFetch(`/auth/connections/${id}`, {
        method: "PUT",
        body: JSON.stringify(data),
      }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["connections"] }),
  });
}

export function useDeleteConnection() {
  const qc = useQueryClient();
  return useMutation<void, Error, string>({
    mutationFn: (id) =>
      apiFetch(`/auth/connections/${id}`, { method: "DELETE" }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["connections"] }),
  });
}

export function useSetDefault() {
  const qc = useQueryClient();
  return useMutation<ConnectionResponse, Error, string>({
    mutationFn: (id) =>
      apiFetch(`/auth/connections/${id}/default`, { method: "PUT" }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["connections"] }),
  });
}

export function useTestConnection() {
  return useMutation<TestConnectionResponse, Error, string>({
    mutationFn: (id) =>
      apiFetch(`/auth/connections/${id}/test`, { method: "POST" }),
  });
}

// ── API Keys (admin) ────────────────────────────────────────────────────

export function useKeys() {
  return useQuery<KeyResponse[]>({
    queryKey: ["keys"],
    queryFn: () => apiFetch("/auth/keys"),
  });
}

export function useCreateKey() {
  const qc = useQueryClient();
  return useMutation<CreateKeyResponse, Error, CreateKeyRequest>({
    mutationFn: (data) =>
      apiFetch("/auth/keys", { method: "POST", body: JSON.stringify(data) }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["keys"] }),
  });
}

export function useRevokeKey() {
  const qc = useQueryClient();
  return useMutation<void, Error, string>({
    mutationFn: (id) => apiFetch(`/auth/keys/${id}`, { method: "DELETE" }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["keys"] }),
  });
}

export function useRotateKey() {
  const qc = useQueryClient();
  return useMutation<CreateKeyResponse, Error, string>({
    mutationFn: (id) =>
      apiFetch(`/auth/keys/${id}/rotate`, { method: "POST" }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["keys"] }),
  });
}

// ── Admin connections ───────────────────────────────────────────────────

export function useAdminConnections(apiKeyId?: string) {
  const params = apiKeyId ? `?api_key_id=${apiKeyId}` : "";
  return useQuery<AdminConnectionResponse[]>({
    queryKey: ["admin-connections", apiKeyId],
    queryFn: () => apiFetch(`/auth/connections/admin/all${params}`),
  });
}
