import { describe, expect, it } from "vitest";

import { cuerpoDeAprobacion, formatoParaGuardar } from "./scheduledTasks";

describe("formato de salida del cron", () => {
  it("al aprobar en V2 se conserva la zona, versión y destino de la revisión", () => {
    const revision = {
      cron_expression: "0 9 * * 1", timezone: "Europe/Madrid", prompt: "Resume", output_format: "JSON",
      definition_version: 2, updated_at: "2026-12-13T18:01:27.234Z", destinations: ["Chat · Operaciones"],
    };
    expect(cuerpoDeAprobacion(revision)).toEqual(revision);
  });
  it("vacío o con espacios se guarda como null (no crea una versión nueva)", () => {
    expect(formatoParaGuardar("")).toBeNull();
    expect(formatoParaGuardar("   \n")).toBeNull();
    expect(formatoParaGuardar(undefined)).toBeNull();
    expect(formatoParaGuardar("  ## Título  ")).toBe("## Título");
  });

  it("la aprobación envía exactamente prompt, horario y formato vistos", () => {
    expect(
      cuerpoDeAprobacion({ cron_expression: "30 8 * * 1-5", prompt: "Resume", output_format: "## Resumen\n| A |" }),
    ).toEqual({ cron_expression: "30 8 * * 1-5", prompt: "Resume", output_format: "## Resumen\n| A |" });
    expect(cuerpoDeAprobacion({ cron_expression: "0 9 * * *", prompt: "X", output_format: null }).output_format).toBeNull();
  });
});
