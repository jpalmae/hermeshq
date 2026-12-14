import { fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { I18nProvider } from "../../lib/i18n";

const guardarAsync = vi.fn(async (draft: { extras: string[] } | null) => ({ ...datos, extras: draft?.extras ?? datos.extras }));
const datos = {
  from_environment: [".api.openai.com"],
  extras: ["uport-b.sixmanager.io"],
  effective: [".api.openai.com", "uport-b.sixmanager.io"],
  applied: true,
  revision: "saved",
  proxy_revision: "saved",
};

vi.mock("../../api/settings", () => ({
  useEgressSettings: () => ({ data: datos, isLoading: false }),
  useUpdateEgressExtras: () => ({ mutateAsync: guardarAsync, mutate: vi.fn(), isPending: false }),
}));
vi.mock("../toast", () => ({ v2toast: { success: vi.fn(), error: vi.fn() }, extractErrorMessage: () => "error" }));

const { V2EgressTab } = await import("./V2EgressTab");

function pintar() {
  return render(
    <I18nProvider locale="es">
      <V2EgressTab />
    </I18nProvider>,
  );
}

describe("V2EgressTab", () => {
  beforeEach(() => {
    guardarAsync.mockClear();
    datos.applied = true;
    datos.proxy_revision = datos.revision;
  });

  it("muestra lo que viene del despliegue y la lista que aplica", () => {
    pintar();
    expect(screen.getByText("Del despliegue")).toBeTruthy();
    expect(screen.getAllByText(".api.openai.com").length).toBe(2);
    expect(screen.getByText(/Lista que aplica hoy \(2\)/)).toBeTruthy();
  });

  it("permite quitar y añadir dominios y guardar la lista", async () => {
    pintar();
    fireEvent.click(screen.getByRole("button", { name: "Quitar uport-b.sixmanager.io" }));
    fireEvent.change(screen.getByLabelText("Añadidos desde la interfaz"), { target: { value: "*.techcrunch.com" } });
    fireEvent.click(screen.getByRole("button", { name: "Añadir" }));
    fireEvent.click(screen.getByRole("button", { name: "Guardar lista" }));
    await Promise.resolve();
    expect(guardarAsync).toHaveBeenCalledWith({ extras: [".techcrunch.com"], expected_revision: "saved" });
  });

  it("reintenta el envío al proxy sin sobrescribir la lista guardada", () => {
    datos.applied = false;
    datos.proxy_revision = "other";
    pintar();
    expect(screen.getByRole("alert")).toHaveTextContent("No se ha confirmado");
    expect(screen.getByText(/Lista guardada \(2\)/)).toBeVisible();
    fireEvent.click(screen.getByRole("button", { name: /Reintentar/ }));
    expect(guardarAsync).toHaveBeenCalledWith(null);
  });

  it("no deja añadir un dominio que ya está en el despliegue con otra forma", () => {
    pintar();
    fireEvent.change(screen.getByLabelText("Añadidos desde la interfaz"), { target: { value: "api.openai.com" } });
    fireEvent.click(screen.getByRole("button", { name: "Añadir" }));
    expect(screen.getByRole("alert").textContent).toContain("con y sin punto inicial");
  });
});
