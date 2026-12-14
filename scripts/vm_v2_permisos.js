const assert = require("node:assert/strict");
const { randomBytes } = require("node:crypto");
const { chromium } = require("playwright-core");

const base = process.env.HQ_URL;
const tag = randomBytes(4).toString("hex");
const policies = "/permission-policies";
const name = `Prueba ${tag}`;
const updated = `Actualizada ${tag}`;

async function login(page, username, password) {
  await page.goto(`${base}/login`);
  await page.getByLabel(/Username|Usuario/i).fill(username);
  await page.getByLabel(/Password|Contraseña/i).fill(password);
  const [response] = await Promise.all([
    page.waitForResponse(r => r.url().endsWith("/api/auth/login")),
    page.locator("form button[type=submit]").click(),
  ]);
  await page.waitForURL(`${base}/v2`);
  const token = (await response.json()).access_token;
  assert.ok(token);
  return async (method, path, data, status) => {
    const r = await page.request.fetch(`${base}/api${path}`, { method, data, headers: { Authorization: `Bearer ${token}` } });
    assert.ok(status ? r.status() === status : r.ok(), `${method} ${path}: HTTP ${r.status()}`);
    return r.status() === 204 ? null : r.json();
  };
}

async function run() {
  assert.equal(process.env.HQ_EMPTY, "1");
  assert.ok(["localhost", "127.0.0.1"].includes(new URL(base).hostname));
  const browser = await chromium.launch({ channel: "chrome", headless: true });
  try {
    const page = await browser.newPage();
    const user = await browser.newPage();
    for (const p of [page, user]) p.setDefaultTimeout(15000);
    const api = await login(page, "admin", process.env.HQ_PASS);
    const [node] = await api("GET", "/nodes");
    const policy = await api("POST", policies, {
      name,
      tool_rules: { allow: ["*"], deny: ["write"], deny_delegation: true },
      path_rules: { allow_paths: ["/workspace/docs/**"] },
      network_rules: { deny_all: true, allow_domains: [".example.org"], deny_domains: ["mail.example.org"] },
      approval_rules: { auto_approve_threshold: "low", require_approval_for: ["bash:publish *"] },
    });
    const path = `${policies}/${policy.id}`;
    const agent = await api("POST", "/agents", { name: `Agente ${tag}`, node_id: node.id, permission_policy_ids: [policy.id] });
    const target = `/agents/${agent.id}`;
    const username = `user${tag}`;
    const password = `Test1!${randomBytes(14).toString("hex")}`;
    await api("POST", "/users", { username, password, display_name: username, assigned_agent_ids: [agent.id] });
    const operator = await login(user, username, password);
    assert.deepEqual((await operator("GET", policies)).map(item => item.id), [policy.id]);
    await operator("PUT", target, { permission_policy_ids: [], runtime_type: "pi" }, 403);
    await operator("PUT", path, { name: updated }, 403);
    await operator("GET", `${path}/impact`, undefined, 403);
    await api("DELETE", path, undefined, 409);
    assert.deepEqual((await api("GET", target)).permission_policy_ids, [policy.id]);
    console.log("PASS operador asignado, visibilidad, bloqueo de cambios y de borrado en uso");

    await page.goto(`${base}/v2/settings?tab=permissionPolicies`);
    const button = pattern => page.getByRole("button", { name: pattern });
    await button(/^(Nueva política|New policy)$/i).click();
    const mode = page.getByRole("combobox", { name: /^(Modo|Mode)$/ });
    assert.equal(await mode.inputValue(), "installation");
    await mode.selectOption("open");
    await page.getByRole("alert").filter({ hasText: /public web|web pública/ }).waitFor();
    await button(/^(Cancelar|Cancel)$/).click();
    const edit = title => page.locator("section.v2-card", { hasText: title }).getByRole("button", { name: /^(Editar|Edit)$/ }).click();
    await edit(name);
    await page.getByText(new RegExp(`Agente ${tag}`, "i")).first().waitFor();
    assert.equal(await mode.inputValue(), "closed");
    await page.getByLabel(/^(Nombre|Name)$/).fill(updated);
    const [save] = await Promise.all([
      page.waitForResponse(r => r.url().endsWith(path) && r.request().method() === "PUT"),
      button(/^(Guardar|Save)$/).click(),
    ]);
    assert.equal(save.status(), 200);
    assert.deepEqual(save.request().postDataJSON(), { name: updated, expected_updated_at: policy.updated_at });
    const changed = await save.json();
    for (const k of Object.keys(policy).filter(k => k.endsWith("_rules"))) assert.deepEqual(changed[k], policy[k]);
    await edit(updated);
    await page.getByText(/Historial y reversión|History and rollback/).click();
    const [restore] = await Promise.all([
      page.waitForResponse(r => r.url().includes(`${path}/restore/`)),
      button(/Restaurar esta versión|Restore this version/).click(),
    ]);
    assert.equal(restore.status(), 200);
    assert.equal((await restore.json()).name, name);
    console.log("PASS herencia inicial, apertura explícita, impacto, renombrado sin pérdida y reversión");

    await user.goto(`${base}/v2${target}`);
    await user.getByRole("button", { name: /^(Permisos|Permissions)$/ }).first().click();
    const card = user.locator("section.v2-card", { hasText: /Probar permiso|Test permission/ });
    await card.getByRole("combobox").selectOption("network");
    for (const [host, allowed] of [["api.example.org", true], ["mail.example.org", false], ["example.net", false]]) {
      await card.getByRole("textbox").fill(host);
      const [test] = await Promise.all([
        user.waitForResponse(r => r.url().endsWith("/test-permission")),
        card.getByRole("button", { name: /^(Probar|Test)$/ }).click(),
      ]);
      assert.equal((await test.json()).allowed, allowed);
      await card.getByText(allowed ? /^(Permitido|Allowed)$/ : /^(Bloqueado|Blocked)$/).waitFor();
    }
    assert.equal(await user.locator('main a[href*="permissionPolicies"]').count(), 0);
    console.log("PASS simulación en V2 de red cerrada, subdominio permitido y exclusiones");
    const requests = [];
    page.on("request", r => requests.push(new URL(r.url()).pathname));
    await page.goto(`${base}/v2/settings?tab=egress`);
    await page.getByRole("alert").filter({ hasText: /No se ha confirmado|could not be confirmed/ }).waitFor();
    assert.ok(!requests.includes("/api/settings/public-chat-keys"));
    const [sync] = await Promise.all([
      page.waitForResponse(r => r.url().endsWith("/settings/egress/sync")),
      button(/^(Reintentar|Retry)$/).click(),
    ]);
    assert.equal(sync.status(), 200);
    assert.equal((await sync.json()).applied, false);
    console.log("PASS sin proxy: reintento sin falso positivo y carga de la sección solicitada");
  } finally {
    await browser.close();
  }
}

run().catch(error => {
  console.error(error.message.slice(0, 500));
  process.exitCode = 1;
});
