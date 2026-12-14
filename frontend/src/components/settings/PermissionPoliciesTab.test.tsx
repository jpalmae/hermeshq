import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import type { PermissionPolicy } from "../../api/permissionPolicies";
import { I18nProvider } from "../../lib/i18n";

const consulta = (data: unknown) => ({ data, isLoading: false });
const mutacion = () => ({ mutate: vi.fn(), mutateAsync: vi.fn(), isPending: false });
const crear = vi.fn();
const editar = vi.fn();
let politicas: PermissionPolicy[] = [];

vi.mock("../../api/permissionPolicies", () => ({
  usePermissionPolicies: () => consulta(politicas),
  useCreatePermissionPolicy: () => ({ ...mutacion(), mutateAsync: crear }),
  useUpdatePermissionPolicy: () => ({ ...mutacion(), mutateAsync: editar }),
  usePolicyImpact: () => consulta({ agents: ["Contabilidad"], templates: ["Oficina"], history: [] }),
  useRestorePolicy: mutacion,
  useDeletePermissionPolicy: mutacion,
}));
vi.mock("../../v2/toast", () => ({ v2toast: { success: vi.fn(), error: vi.fn() }, extractErrorMessage: () => "error" }));

const { PermissionPoliciesTab } = await import("./PermissionPoliciesTab");

function politica(id: string, reglas: Record<string, unknown>): PermissionPolicy {
  return {
    id,
    name: id,
    description: null,
    tool_rules: { allow: ["*"], deny: [] },
    path_rules: {},
    command_rules: {},
    network_rules: reglas,
    approval_rules: {},
    is_system: false,
    created_at: "",
    updated_at: "",
  } as PermissionPolicy;
}

function pintar() {
  render(
    <I18nProvider locale="es">
      <PermissionPoliciesTab />
    </I18nProvider>,
  );
}

describe("PermissionPoliciesTab", () => {
  it("resume la red de cada política", () => {
    politicas = [
      politica("Abierta", { deny_all: false, deny_domains: [".a.com", ".b.com"] }),
      politica("Cerrada", { deny_all: true, allow_domains: [".c.com"] }),
      politica("Libre", { deny_all: false }),
    ];
    pintar();
    expect(screen.getByText("Red abierta: 2 denegados")).toBeTruthy();
    expect(screen.getByText("Red cerrada: 1 permitidos")).toBeTruthy();
    expect(screen.getByText("Red abierta: web pública")).toBeTruthy();
  });

  it("una política abierta se cierra por dominios y guarda la lista de denegados", async () => {
    politicas = [];
    pintar();
    fireEvent.click(screen.getByRole("button", { name: "Nueva Política" }));
    expect(screen.getByRole("combobox")).toHaveValue("installation");
    fireEvent.change(screen.getByRole("combobox"), { target: { value: "open" } });
    expect(screen.getByText("Dominios denegados")).toBeTruthy();
    fireEvent.change(screen.getByLabelText("Nombre"), { target: { value: "Rol a medida" } });
    fireEvent.change(screen.getByLabelText("Dominios denegados"), { target: { value: "*.Example.com" } });
    fireEvent.click(screen.getByRole("button", { name: "Añadir" }));
    fireEvent.click(screen.getByRole("button", { name: "Guardar" }));
    await screen.findByRole("button", { name: "Nueva Política" });
    expect(crear).toHaveBeenCalledTimes(1);
    const payload = crear.mock.calls[0][0] as { network_rules: Record<string, unknown> };
    expect(payload.network_rules).toEqual({ allow_domains: [], deny_domains: [".example.com"], deny_all: false });
  });

  it("una política cerrada se abre por dominios y guarda la lista de permitidos", async () => {
    politicas = [];
    pintar();
    fireEvent.click(screen.getByRole("button", { name: "Nueva Política" }));
    fireEvent.change(screen.getByRole("combobox"), { target: { value: "closed" } });
    expect(screen.getByText("Dominios permitidos")).toBeTruthy();
    expect(screen.getByText("Dominios denegados")).toBeTruthy();
    fireEvent.change(screen.getByLabelText("Nombre"), { target: { value: "Cauteloso" } });
    fireEvent.change(screen.getByLabelText("Dominios permitidos"), { target: { value: ".openai.com" } });
    fireEvent.keyDown(screen.getByLabelText("Dominios permitidos"), { key: "Enter" });
    fireEvent.click(screen.getByRole("button", { name: "Guardar" }));
    await screen.findByRole("button", { name: "Nueva Política" });
    const payload = crear.mock.calls[0][0] as { network_rules: Record<string, unknown> };
    expect(payload.network_rules).toEqual({ allow_domains: [".openai.com"], deny_domains: [], deny_all: true });
  });

  it("solo envía el nombre modificado y muestra las dependencias de la política", async () => {
    politicas = [{
      ...politica("Original", { deny_all: true, allow_domains: [".example.org"], deny_domains: ["privado.example.org"] }),
      tool_rules: { allow: ["read"], deny: ["edit"], deny_delegation: true },
      path_rules: { allow_paths: ["/workspace/notas/**"] },
      approval_rules: { auto_approve_threshold: "low", require_approval_for: ["read"] },
      updated_at: "2026-12-13T20:00:00Z",
    }];
    pintar();
    fireEvent.click(screen.getByRole("button", { name: "Editar" }));
    expect(screen.getByText(/Contabilidad/)).toBeVisible();
    expect(screen.getByText(/Oficina/)).toBeVisible();
    expect(screen.getByRole("checkbox", { name: "Prohibir delegación" })).toBeChecked();
    fireEvent.change(screen.getByLabelText("Nombre"), { target: { value: "Actualizada" } });
    fireEvent.click(screen.getByRole("button", { name: "Guardar" }));
    await screen.findByRole("button", { name: "Editar" });
    expect(editar).toHaveBeenCalledWith({ id: "Original", payload: { name: "Actualizada", expected_updated_at: politicas[0].updated_at } });
  });
});
