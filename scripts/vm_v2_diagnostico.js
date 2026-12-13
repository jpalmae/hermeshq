const assert = require("node:assert/strict");
const { chromium } = require("playwright-core");

const base = process.env.HQ_URL;
const delay = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
let bearer;
let next = 0;

async function pace() {
  const at = Math.max(Date.now(), next);
  next = at + 235;
  await delay(at - Date.now());
}

async function api(path, method = "GET", data, headers) {
  await pace();
  const response = await fetch(`${base}/api${path}`, {
    method,
    headers: {
      "Content-Type": "application/json",
      ...(headers || (bearer ? { Authorization: `Bearer ${bearer}` } : {})),
    },
    body: data && JSON.stringify(data),
  });
  assert.ok(response.ok, `${method} ${path} HTTP ${response.status}`);
  return response.status === 204 ? null : response.json();
}

async function main() {
  const password = process.env.HQ_PASS;
  const key = process.env.PUGET_KEY;
  assert.ok(process.env.HQ_EMPTY === "1" && password && key && base, "Requiere una VM vacía y credenciales de ensayo");
  bearer = (await api("/auth/login", "POST", { username: "admin", password })).access_token;
  assert.equal((await api("/agents?include_archived=true")).length, 0);
  const user = await api("/auth/me");
  const node = (await api("/nodes"))[0];
  const agent = await api("/agents", "POST", {
    node_id: node.id,
    name: "Diagnóstico Pi",
    runtime_type: "pi",
    runtime_profile: "standard",
    pi_config: { tools: ["read", "bash"], thinking_level: "off" },
    model: "qwen3.8-27b",
    provider: "openai-codex",
    base_url: "https://puget.sixmanager.io/v1",
    use_provider_default: false,
  });
  const path = `/agents/${agent.id}`;
  const browser = await chromium.launch({ channel: "chrome", headless: true });
  const page = await browser.newPage({ viewport: { width: 1440, height: 940 } });
  const errors = [];
  page.on("pageerror", (e) => errors.push(e.name));
  page.on("response", (response) => {
    const url = new URL(response.url());
    if (url.pathname.startsWith("/api/") && response.status() >= 400 && url.pathname !== "/api/auth/refresh")
      errors.push(`${url.pathname} ${response.status()}`);
  });
  await page.route("**/api/**", async (route) => {
    await pace();
    await route.continue();
  });
  page.setDefaultTimeout(18000);
  const button = (name) => page.getByRole("button", { name });
  const fit = async () => {
    for (const width of [390, 768, 1440]) {
      await page.setViewportSize({ width, height: 900 });
      assert.ok(
        await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth),
        `Desbordamiento a ${width}px`,
      );
    }
  };
  let schedule;
  try {
    await page.goto(`${base}/v2${path}?tab=diagnostics`);
    await page.getByLabel(/Usuario|Username/i).fill("admin");
    await page.getByLabel(/Contraseña|Password/i).fill(password);
    await page.locator("form button[type=submit]").click();
    await page.getByText(/Asigna una credencial|Assign an existing credential/).waitFor();
    await page
      .getByText(/read, bash/)
      .first()
      .waitFor();
    await fit();
    console.log("PASS Pi sin credencial, herramientas configuradas y diagnóstico adaptable");
    await api("/secrets", "POST", { name: "vm-qa", value: key });
    await api(path, "PUT", { api_key_ref: "vm-qa" });
    await page.reload();
    await page.getByText(/Clave asignada y presente|Key assigned and present/).waitFor();
    page.once("dialog", (dialog) => dialog.accept());
    const [response] = await Promise.all([
      page.waitForResponse((r) => r.url().endsWith("/api/tasks") && r.request().method() === "POST"),
      button(/^Test model$|^Probar modelo$/).click(),
    ]);
    assert.ok(response.ok());
    const probe = await response.json();
    await page
      .getByText(/MODEL_OK/)
      .first()
      .waitFor({ timeout: 90000 });
    const result = await api(`/tasks/${probe.id}`);
    assert.equal(result.status, "completed");
    assert.equal(result.response.trim(), "MODEL_OK");
    await page.reload();
    await page
      .getByText(/MODEL_OK/)
      .first()
      .waitFor();
    console.log("PASS modelo real, ejecución enlazada y diagnóstico tras recarga");
    await api(`/users/${user.id}`, "PUT", { assigned_agent_ids: [agent.id] });
    const chat = await api("/settings/public-chat-keys", "POST", {
      label: "Prueba entregas",
      agent_id: agent.id,
      bound_user_id: user.id,
      allowed_domains: ["battery.example"],
    });
    const bridge = { "X-Api-Key": chat.raw_key, Origin: "https://battery.example" };
    schedule = await api("/scheduled-tasks", "POST", {
      name: "Aviso QA",
      agent_id: agent.id,
      prompt: "Responde solo con AVISO_OK.",
      cron_expression: "* * * * *",
      timezone: "UTC",
      notify_public_chat: true,
    });
    const deadline = Date.now() + 130000;
    let notice;
    while (!notice && Date.now() < deadline) {
      const items = await api("/public/chat/notifications", "GET", undefined, bridge);
      notice = items.find((n) => n.schedule_id === schedule.id);
      if (!notice) await delay(2500);
    }
    assert.ok(notice?.task_id, "Falta el aviso automático");
    await api(`/scheduled-tasks/${schedule.id}`, "PUT", { enabled: false });
    assert.equal((await api(`/tasks/${notice.task_id}`)).status, "completed");
    await button(/^Entregas$|^Deliveries$/).click();
    const card = page.locator(".v2-delivery").filter({ hasText: "Prueba entregas" }).first();
    await card
      .locator(".v2-pill")
      .filter({ hasText: /Pending|Awaiting pickup|Pendiente/ })
      .waitFor();
    await fit();
    console.log("PASS programación automática, destino, ejecución y espera sin acuse");
    const route = `/public/chat/notifications/${notice.id}`;
    for (const [stage, label] of [
      ["ack", /Recogido por el conector|Picked up by connector/],
      ["sent", /Enviado|Sent/],
      ["received", /Recepción confirmada|Receipt confirmed/],
      ["read", /Lectura confirmada|Read confirmed/],
    ]) {
      await api(
        `${route}/${stage === "ack" ? "ack" : "receipts"}`,
        "POST",
        stage === "ack" ? undefined : { stage },
        bridge,
      );
      await button(/^Actualizar$|^Refresh$/)
        .first()
        .click();
      await card.locator(".v2-pill").filter({ hasText: label }).waitFor();
    }
    await card.locator("summary").click();
    assert.equal(await card.locator("li").count(), 5);
    await card.locator(`a[href="/v2/tasks?task=${notice.task_id}"]`).click();
    await page
      .locator(".v2-delivery .v2-pill")
      .filter({ hasText: /Lectura confirmada|Read confirmed/ })
      .first()
      .waitFor();
    await page.goto(`${base}/v2/schedules?schedule=${schedule.id}`);
    await page
      .getByText(/Destino e historial|Destination and history/)
      .first()
      .click();
    await page
      .locator(".v2-delivery .v2-pill")
      .filter({ hasText: /Lectura confirmada|Read confirmed/ })
      .first()
      .waitFor();
    console.log("PASS recibos del conector de ensayo en agente, ejecución y programación");
    await api(path, "PUT", { model: "otro-modelo-qa" });
    await page.goto(`${base}/v2${path}?tab=diagnostics`);
    await page
      .getByText(/Configuration changed|La configuración cambió/)
      .first()
      .waitFor();
    assert.deepEqual(errors, []);
    console.log("PASS prueba desactualizada al cambiar el modelo y cero errores de página");
  } finally {
    if (schedule) await api(`/scheduled-tasks/${schedule.id}`, "DELETE").catch(() => {});
    await browser.close();
  }
}
main().catch((error) => {
  console.error(error.stack.slice(0, 750));
  process.exitCode = 1;
});
