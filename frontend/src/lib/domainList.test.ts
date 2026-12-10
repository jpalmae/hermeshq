import { describe, expect, it } from "vitest";

import { errorDeDominio, normalizarDominio } from "./domainList";

describe("domainList", () => {
  it("normaliza lo que escribe el usuario", () => {
    expect(normalizarDominio(" *.TechCrunch.com. ")).toBe(".techcrunch.com");
    expect(normalizarDominio("Ejemplo.COM")).toBe("ejemplo.com");
  });

  it("rechaza lo que no es un dominio", () => {
    for (const valor of ["", "techcrunch.com:443", "https://a.com", "con espacio.com", "a", "a..com"]) {
      expect(normalizarDominio(valor)).toBeNull();
    }
  });

  it("avisa de repetidos y del dominio con y sin punto", () => {
    expect(errorDeDominio(".a.com", [".a.com"])).toBe("v2.domainExists");
    expect(errorDeDominio("a.com", [".a.com"])).toBe("v2.domainDotConflict");
    expect(errorDeDominio(".a.com", [], ["a.com"])).toBe("v2.domainDotConflict");
    expect(errorDeDominio(".b.com", [".a.com"], ["c.com"])).toBeNull();
  });
});
