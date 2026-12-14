import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { I18nProvider } from "../../lib/i18n";
import { V2BuilderPage } from "./V2BuilderPage";

const api = vi.hoisted(() => ({
  createBuilderSession: vi.fn(),
  sendBuilderMessage: vi.fn(),
  finalizeAgent: vi.fn(),
}));
vi.mock("../../api/agentBuilder", () => api);
vi.mock("../../api/nodes", () => ({ useNodes: () => ({ data: [{ id: "online", status: "online", name: "Local" }] }) }));
vi.mock("../../api/providers", () => ({ useProviders: () => ({ data: [] }) }));
vi.mock("../../api/permissionPolicies", () => ({ usePermissionPolicies: () => ({ data: [] }) }));
vi.mock("../../api/settings", () => ({ useSettings: () => ({ data: { default_model: "model" } }) }));
vi.mock("../../api/voice", () => ({ getVoiceConfig: async () => ({ stt: false, tts: false }) }));
vi.mock("../../stores/sessionStore", () => ({
  useSessionStore: (select: (s: unknown) => unknown) => select({ user: { role: "admin", id: "operator" } }),
}));

const turn = {
  assistant_text: "Revisa el borrador",
  ready_to_create: true,
  draft: {
    friendly_name: "Ana", description: "Anterior", system_prompt: "Resume",
    runtime_type: "hermes", runtime_profile: "standard", connectors: ["sharepoint"],
  },
  required_connectors: [{ slug: "sharepoint", name: "SharePoint", installed: true, required_fields: [] }],
};

function mount() {
  return render(
    <QueryClientProvider client={new QueryClient()}>
      <MemoryRouter><I18nProvider locale="es"><V2BuilderPage /></I18nProvider></MemoryRouter>
    </QueryClientProvider>,
  );
}

describe("Constructor V2", () => {
  beforeEach(() => {
    sessionStorage.clear();
    vi.resetAllMocks();
    api.createBuilderSession.mockResolvedValue("session");
    api.sendBuilderMessage.mockResolvedValue(turn);
  });

  it("conserva las ediciones al recargar y respeta una descripción vacía y los conectores retirados", async () => {
    const view = mount();
    fireEvent.click(screen.getByText("Asistente administrativo"));
    fireEvent.change(await screen.findByLabelText("Nombre"), { target: { value: "María" } });
    fireEvent.change(screen.getByLabelText("Descripción"), { target: { value: "" } });
    fireEvent.change(screen.getByLabelText("Motor"), { target: { value: "pi" } });
    fireEvent.click(screen.getByRole("checkbox", { name: /SharePoint/ }));
    view.unmount();
    mount();
    expect(screen.getByLabelText("Nombre")).toHaveValue("María");
    api.finalizeAgent.mockResolvedValue({ agent_id: "created", started: true, required_connectors: [] });
    fireEvent.click(screen.getByText("Crear Agente"));
    await waitFor(() => expect(api.finalizeAgent).toHaveBeenCalledWith("session", expect.objectContaining({
      friendly_name: "María", description: "", runtime_type: "pi", runtime_profile: "standard",
      node_id: "online", connectors: [],
    })));
    await screen.findByText("Asistente administrativo");
    expect(sessionStorage.length).toBe(0);
  });

  it("una sesión nueva descarta una respuesta tardía y cancela el envío", async () => {
    let finish!: (value: typeof turn) => void;
    api.sendBuilderMessage.mockReturnValue(new Promise(resolve => { finish = resolve; }));
    mount();
    fireEvent.click(screen.getByText("Gestión de tareas"));
    await waitFor(() => expect(api.sendBuilderMessage).toHaveBeenCalledOnce());
    const signal = api.sendBuilderMessage.mock.calls[0][2];
    fireEvent.click(screen.getByText("Nueva sesión"));
    expect(signal.aborted).toBe(true);
    finish(turn);
    await screen.findByText("Gestión de tareas");
    expect(screen.queryByLabelText("Nombre")).toBeNull();
    expect(sessionStorage.length).toBe(0);
  });

  it("retoma el último borrador al caducar la sesión y conserva el pedido si falla el proveedor", async () => {
    mount();
    fireEvent.click(screen.getByText("Gestión de tareas"));
    fireEvent.change(await screen.findByLabelText("Nombre"), { target: { value: "Lucía" } });
    api.createBuilderSession.mockResolvedValue("renewed");
    api.sendBuilderMessage
      .mockRejectedValueOnce({ isAxiosError: true, response: { data: { detail: "builder_expired" } } })
      .mockRejectedValueOnce({ isAxiosError: true, response: { data: { detail: "builder_model_410" } } });
    const input = screen.getByLabelText("Describe el agente que necesitas crear");
    fireEvent.change(input, { target: { value: "Añade un resumen" } });
    fireEvent.click(screen.getByText("Enviar"));
    expect(await screen.findByRole("alert")).toHaveTextContent("HTTP 410");
    expect(api.sendBuilderMessage).toHaveBeenLastCalledWith("renewed", expect.objectContaining({
      draft: expect.objectContaining({ friendly_name: "Lucía" }),
    }), expect.any(AbortSignal));
    expect(input).toHaveValue("Añade un resumen");
    expect(screen.getByLabelText("Nombre")).toHaveValue("Lucía");
  });
});
