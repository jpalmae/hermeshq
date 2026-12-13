import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { expect, it } from "vitest";
import { I18nProvider } from "../../lib/i18n";
import { DeliveryItem, type Delivery } from "./DeliveryHistory";

const created = "2026-12-13T20:00:00Z";
const delivery: Delivery = {
  id: "n1",
  task_id: "t1",
  schedule_id: "s1",
  recipient: "ana",
  destination: "Avisos",
  origin: "cron",
  created,
  stage: "ack",
  events: { ack: created },
  failure: null,
};

function show(item: Delivery) {
  return (
    <MemoryRouter>
      <I18nProvider locale="es">
        <DeliveryItem item={item} links />
      </I18nProvider>
    </MemoryRouter>
  );
}

it("un acuse del conector no acredita que la persona haya recibido o leído el aviso", () => {
  const view = render(show(delivery));
  expect(screen.getByText("Envío al destinatario sin confirmar.")).toBeTruthy();
  expect(screen.queryByText("Lectura confirmada")).toBeNull();
  expect(screen.getByRole("link", { name: /Ver ejecución/ }).getAttribute("href")).toBe("/v2/tasks?task=t1");
  view.rerender(show({ ...delivery, stage: "received", events: { received: created } }));
  expect(screen.getByText("Sin acuse de lectura.")).toBeTruthy();
  view.rerender(show({ ...delivery, stage: "read", events: { read: created } }));
  expect(screen.getByText("Lectura confirmada")).toBeTruthy();
  expect(screen.queryByText("Sin acuse de lectura.")).toBeNull();
});

it("muestra por qué falló un aviso aunque no haya destino", () => {
  render(
    show({ ...delivery, destination: null, stage: "failed", failure: "no_destination", events: { failed: created } }),
  );
  expect(screen.getByText("Entrega fallida")).toBeTruthy();
  expect(screen.getByText(/Revisa el canal y las preferencias/, { selector: "p" })).toBeTruthy();
});
