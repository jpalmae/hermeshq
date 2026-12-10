import { fireEvent, render, screen } from "@testing-library/react";
import { useState } from "react";
import { describe, expect, it, vi } from "vitest";

import { I18nProvider } from "../../lib/i18n";
import { DomainListEditor } from "./DomainListEditor";

function Prueba({ onChange, reserved = [] }: { onChange: (next: string[]) => void; reserved?: string[] }) {
  const [dominios, setDominios] = useState([".uno.com"]);
  return (
    <DomainListEditor
      domains={dominios}
      onChange={(next) => {
        setDominios(next);
        onChange(next);
      }}
      label="Mis dominios"
      reserved={reserved}
    />
  );
}

function pintar(onChange = vi.fn(), reserved: string[] = []) {
  render(
    <I18nProvider locale="es">
      <Prueba onChange={onChange} reserved={reserved} />
    </I18nProvider>,
  );
  return onChange;
}

describe("DomainListEditor", () => {
  it("añade un dominio normalizado y permite quitarlo", () => {
    const onChange = pintar();
    fireEvent.change(screen.getByLabelText("Mis dominios"), { target: { value: "*.TechCrunch.com" } });
    fireEvent.click(screen.getByRole("button", { name: "Añadir" }));
    expect(onChange).toHaveBeenLastCalledWith([".uno.com", ".techcrunch.com"]);
    fireEvent.click(screen.getByRole("button", { name: "Quitar .uno.com" }));
    expect(onChange).toHaveBeenLastCalledWith([".techcrunch.com"]);
  });

  it("no añade lo que no es un dominio y avisa", () => {
    const onChange = pintar();
    fireEvent.change(screen.getByLabelText("Mis dominios"), { target: { value: "techcrunch.com:443" } });
    fireEvent.click(screen.getByRole("button", { name: "Añadir" }));
    expect(onChange).not.toHaveBeenCalled();
    expect(screen.getByRole("alert").textContent).toBe("No es un dominio válido.");
  });

  it("impide el dominio que ya está con y sin punto en otra lista", () => {
    const onChange = pintar(vi.fn(), ["techcrunch.com"]);
    fireEvent.change(screen.getByLabelText("Mis dominios"), { target: { value: ".techcrunch.com" } });
    fireEvent.keyDown(screen.getByLabelText("Mis dominios"), { key: "Enter" });
    expect(onChange).not.toHaveBeenCalled();
    expect(screen.getByRole("alert").textContent).toContain("con y sin punto inicial");
  });
});
