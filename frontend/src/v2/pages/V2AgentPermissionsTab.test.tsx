import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { MemoryRouter } from "react-router-dom";

import type { Agent } from "../../types/api";
import { I18nProvider } from "../../lib/i18n";

const consulta = (data: unknown) => ({ data, isLoading: false });
const mutacion = () => ({ mutate: vi.fn(), mutateAsync: vi.fn(), isPending: false });
const probar = vi.fn();
let red: unknown = { mode: "open", allow_domains: [], deny_domains: [], source: "profile" };

vi.mock("../../api/permissionPolicies", () => ({
  usePermissionPolicies: () => consulta([]),
  useEffectivePermissions: () => consulta({ network: red, toolsets: ["safe", "file"], disabled_toolsets: [], full_access: false }),
  useTestPermission: () => ({ ...mutacion(), mutateAsync: probar }),
}));
vi.mock("../../api/agents", () => ({ useUpdateAgent: mutacion }));

const { V2AgentPermissionsTab } = await import("./V2AgentPermissionsTab");

function pintar() {
  render(
    <MemoryRouter>
      <I18nProvider locale="es">
        <V2AgentPermissionsTab agent={{ id: "ag-1", permission_policy_id: null, permission_policy_ids: [] } as unknown as Agent} isAdmin />
      </I18nProvider>
    </MemoryRouter>,
  );
}

describe("V2AgentPermissionsTab: red efectiva", () => {
  beforeEach(() => {
    probar.mockReset();
  });

  it("sin política muestra que usa la lista de la instalación y cómo abrirla", () => {
    red = { mode: "installation", allow_domains: [], deny_domains: [], source: "installation" };
    pintar();
    expect(screen.getByText("Lista de la instalación")).toBeTruthy();
    expect(screen.getByText(/Origen: Lista de la instalación/)).toBeTruthy();
    expect(screen.getByRole("link", { name: "Abrir o cerrar con una política" })).toBeTruthy();
    expect(screen.getByRole("link", { name: "Ver la lista de la instalación" })).toBeTruthy();
  });

  it("con política cerrada muestra sus dominios y el nombre de la política", () => {
    red = { mode: "closed", allow_domains: [".openai.com"], deny_domains: [], source: "policy:Role: Cauteloso" };
    pintar();
    expect(screen.getByText("Red cerrada")).toBeTruthy();
    expect(screen.getByText(/Role: Cauteloso/)).toBeTruthy();
    expect(screen.getByText(".openai.com")).toBeTruthy();
  });

  it("Probar permiso aclara que es una simulación y avisa si la herramienta no está cargada", async () => {
    red = { mode: "open", allow_domains: [], deny_domains: [], source: "policy:Role: Abierto" };
    probar.mockResolvedValue({ allowed: true, reason: null, policy_name: null, requires_approval: false, tool_loaded: false });
    pintar();
    expect(screen.getByText(/Simulación: no ejecuta nada/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Probar" }));
    expect(await screen.findByText("Permitido")).toBeTruthy();
    expect(await waitFor(() => screen.getByRole("alert").textContent)).toContain("no incluye la herramienta");
  });

  it("distingue configuración de ejecución real", async () => {
    red = { mode: "installation", allow_domains: [], deny_domains: [], source: "installation" };
    probar.mockResolvedValue({ allowed: true, reason: null, policy_name: null, requires_approval: false, tool_loaded: true });
    pintar();
    fireEvent.change(screen.getByDisplayValue("ls -la"), { target: { value: "/workspace" } });
    fireEvent.click(screen.getByRole("button", { name: "Probar" }));
    expect(await screen.findByText("Herramienta configurada. Carga y ejecución sin comprobar.")).toBeTruthy();
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("prueba un dominio sin afirmar conectividad y distingue una aprobación requerida", async () => {
    red = { mode: "closed", allow_domains: [".example.org"], deny_domains: ["mail.example.org"], source: "policy:QA" };
    probar.mockResolvedValueOnce({ allowed: false, requires_approval: true }).mockResolvedValueOnce({
      allowed: false, reason: "Destination denied by network policy", requires_approval: false,
    });
    pintar();
    fireEvent.click(screen.getByRole("button", { name: "Probar" }));
    expect(await screen.findByText(/Bloqueado · /)).toBeVisible();
    fireEvent.change(screen.getByDisplayValue("bash"), { target: { value: "network" } });
    fireEvent.change(screen.getByPlaceholderText("api.example.com"), { target: { value: "mail.example.org" } });
    fireEvent.click(screen.getByRole("button", { name: "Probar" }));
    expect(await screen.findByText("La política de red bloquea este destino.")).toBeVisible();
    expect(screen.getByText(/No prueba DNS ni conectividad/)).toBeVisible();
    expect(probar).toHaveBeenLastCalledWith({ agentId: "ag-1", tool: "network", input: { host: "mail.example.org" } });
  });

  it("evalúa la ruta de lectura y descarta la respuesta al cambiarla", async () => {
    red = { mode: "installation", allow_domains: [], deny_domains: [], source: "installation" };
    probar.mockResolvedValue({ allowed: false, reason: "Ruta denegada", policy_name: "Restringida", requires_approval: false });
    pintar();
    fireEvent.change(screen.getByDisplayValue("bash"), { target: { value: "read" } });
    const campo = screen.getByPlaceholderText("/workspace/file.txt");
    fireEvent.change(campo, { target: { value: "/workspace/privado.txt" } });
    fireEvent.click(screen.getByRole("button", { name: "Probar" }));
    expect(await screen.findByText("Ruta denegada")).toBeTruthy();
    expect(probar).toHaveBeenCalledWith({ agentId: "ag-1", tool: "read", input: { path: "/workspace/privado.txt" } });
    fireEvent.change(campo, { target: { value: "/workspace/otro.txt" } });
    expect(screen.queryByText("Ruta denegada")).toBeNull();
  });
});
