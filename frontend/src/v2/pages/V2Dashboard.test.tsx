import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";

import { apiClient } from "../../api/client";
import { I18nProvider } from "../../lib/i18n";
import { V2Shell } from "../components/V2Shell";
import { V2Dashboard } from "./V2Dashboard";

function dashboard() {
  vi.stubGlobal("matchMedia", () => ({ matches: true, addEventListener: vi.fn(), removeEventListener: vi.fn() }));
  const client = new QueryClient();
  const data = new Map<string, unknown>([
    ["/settings/public", { theme_mode: "light" }],
    ["/agents", [{ id: "a", name: "Soporte", status: "running" }]],
    ["/dashboard/health", { status_breakdown: { running: 1 }, recent_errors: [] }],
    ["/dashboard/analytics", { totals: { success_rate: 95 }, time_series: {} }],
    ["/tasks", [{ id: "r", agent_id: "a", title: "Informe diario", status: "completed" }]],
  ]);
  vi.spyOn(apiClient, "get").mockImplementation(async (url) => {
    if (!data.has(url)) throw new Error("Timeout");
    return { data: data.get(url) };
  });
  function open() {
    render(
      <QueryClientProvider client={client}>
        <MemoryRouter initialEntries={["/v2"]}>
          <I18nProvider locale="es">
            <Routes>
              <Route path="/v2" element={<V2Shell />}>
                <Route index element={<V2Dashboard />} />
              </Route>
            </Routes>
          </I18nProvider>
        </MemoryRouter>
      </QueryClientProvider>,
    );
  }
  return { open, data, client };
}

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("Resumen V2", () => {
  it("una respuesta de salud vacía no deja la consola cargando y se puede recuperar", async () => {
    const { open, data } = dashboard();
    const health = data.get("/dashboard/health");
    data.set("/dashboard/health", null);
    open();
    expect(await screen.findByRole("alert")).toHaveTextContent("estado de la flota");
    expect(await screen.findByText("Informe diario")).toBeVisible();
    expect(screen.getByText("95%")).toBeVisible();
    expect(screen.queryByText("Cargando…")).toBeNull();
    expect(screen.queryByRole("button", { name: "Detener" })).toBeNull();
    data.set("/dashboard/health", health);
    fireEvent.click(screen.getByRole("button", { name: "Reintentar" }));
    await waitFor(() => expect(screen.queryByRole("alert")).toBeNull());
    expect(screen.getByText("Sin errores recientes")).toBeVisible();
  });

  it("conserva las ejecuciones anteriores si falla una actualización y no las confunde con una lista vacía", async () => {
    const { open, data, client } = dashboard();
    open();
    expect(await screen.findByText("Informe diario")).toBeVisible();
    data.delete("/tasks");
    await act(async () => { await client.invalidateQueries({ queryKey: ["tasks"] }); });
    expect(await screen.findByRole("alert")).toHaveTextContent("ejecuciones recientes");
    expect(screen.getByText("Informe diario")).toBeVisible();
    expect(screen.queryByText("No hay tareas")).toBeNull();
    data.set("/tasks", []);
    fireEvent.click(screen.getByRole("button", { name: "Reintentar" }));
    expect(await screen.findByText("No hay tareas")).toBeVisible();
    expect(screen.queryByRole("alert")).toBeNull();
  });
});
