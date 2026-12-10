import { describe, expect, it } from "vitest";

import { pestañaPedida } from "./settingsTab";

describe("pestañaPedida", () => {
  const validas = ["general", "permissionPolicies", "egress"];

  it("toma la pestaña de la URL si existe", () => {
    expect(pestañaPedida("?tab=egress", validas)).toBe("egress");
    expect(pestañaPedida("?tab=permissionPolicies", validas)).toBe("permissionPolicies");
  });

  it("no inventa una pestaña que no existe o que no se pidió", () => {
    expect(pestañaPedida("?tab=otra", validas)).toBeNull();
    expect(pestañaPedida("", validas)).toBeNull();
  });
});
