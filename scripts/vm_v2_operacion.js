const assert = require("node:assert/strict");
const { randomBytes } = require("node:crypto");
const { readFile } = require("node:fs/promises");
const { chromium } = require("playwright-core");

const base = process.env.HQ_URL;
const pw = process.env.HQ_PASS;
const user = process.env.HQ_USER || "admin";
const tag = "V2QA" + randomBytes(4).toString("hex");
const created = [];
let bearer;
let policy;
let template;
let schedule;

async function api(path, method = "GET", body) {
  const res = await fetch(`${base}/api${path}`, {
    method,
    headers: {
      "Content-Type": "application/json",
      "User-Agent": "hq-v2-qa/1.0",
      ...(bearer ? { Authorization: `Bearer ${bearer}` } : {}),
    },
    body: body && JSON.stringify(body),
  });
  assert.ok(res.ok, `${method} ${path} ${res.status}`);
  return res.status === 204 ? null : res.json();
}

async function submit(page, path, button, method = "POST") {
  const [res] = await Promise.all([
    page.waitForResponse((r) => new URL(r.url()).pathname === `/api${path}` && r.request().method() === method, {
      timeout: 175000,
    }),
    button.click(),
  ]);
  assert.ok(res.ok(), `${method} ${path} ${res.status()}`);
  return res.json();
}

async function main() {
  assert.ok(base && pw && process.env.HQ_BATTERY === "1", "Requiere VM de batería, HQ_BATTERY=1, HQ_URL y HQ_PASS");
  bearer = (await api("/auth/login", "POST", { username: user, password: pw })).access_token;
  const seed = (await api("/agents")).find((a) => a.friendly_name?.startsWith("Bat A "));
  assert.ok(seed?.api_key_ref && seed.base_url && seed.model);
  const providers = (await api("/providers")).filter((pr) => pr.enabled && pr.runtime_provider === seed.provider);
  assert.ok(providers.length >= 6);
  const b = await chromium.launch({ channel: "chrome", headless: true });
  const p = await b.newPage({ timezoneId: "America/Santiago", viewport: { width: 1440, height: 940 } });
  p.setDefaultTimeout(22000);
  const errors = [];
  p.on("pageerror", (e) => errors.push(e.message));
  p.on("response", (r) => {
    if (r.status() >= 400 && r.url().includes("/api/") && !r.url().includes("/auth/refresh"))
      errors.push(`${r.status()} ${new URL(r.url()).pathname}`);
  });
  let next = 0;
  await p.route("**/api/**", async (route) => {
    const start = Math.max(next, Date.now());
    next = start + 235;
    await new Promise((resolve) => setTimeout(resolve, start - Date.now()));
    await route.continue();
  });
  const go = async (path) => {
    await p.goto(`${base}/v2${path}`);
    await p.locator("main h1").first().waitFor();
    assert.equal(new URL(p.url()).pathname, "/v2" + path.split("?")[0]);
  };
  const button = (root, name) => root.getByRole("button", { name });
  const watch = async (id, expected) => {
    await p.waitForURL((u) => u.searchParams.get("task") === id);
    const result = p.locator("main section.v2-section").first();
    await result
      .getByText(/completed|failed|cancelled/)
      .first()
      .waitFor({ timeout: 150000 });
    const task = await api(`/tasks/${id}`);
    assert.equal(task.status, "completed");
    assert.ok(!task.metadata.resultado_incompleto && task.response?.includes(expected), `Resultado incompleto: ${expected}`);
    assert.ok((await result.innerText()).includes(expected));
  };
  try {
    await p.goto(base + "/v2/agents?new=1");
    await p.getByLabel(/Usuario|Username/i).fill(user);
    await p.getByLabel(/Contraseña|Password/i).fill(pw);
    await p.locator("form button[type=submit]").click();
    await p.locator("#agent-name").fill(tag);
    for (const pr of providers) {
      await p.locator("#agent-provider").selectOption(pr.slug);
      assert.equal(await p.locator("#agent-url").inputValue(), pr.base_url || "");
      assert.equal(await p.locator("#agent-key").inputValue(), "");
      assert.equal(await p.locator("#agent-provider").inputValue(), pr.slug);
    }
    await p.locator("#agent-provider").selectOption("puget");
    await p.locator("#agent-model").selectOption(seed.model);
    await p.locator("#agent-key").selectOption(seed.api_key_ref);
    const src = await submit(p, "/agents", p.locator("main form [type=submit]"));
    created.push(src);
    assert.equal(src.runtime_profile, "standard");
    assert.equal(src.base_url, seed.base_url);
    await p.waitForURL((u) => u.pathname === `/v2/agents/${src.id}`);
    await button(p, /^Config(uración)?$/i).click();
    await p.reload();
    await p.locator('main select:has(option[value="puget"])').first().waitFor();
    assert.equal(await p.locator('main select:has(option[value="puget"])').first().inputValue(), "puget");
    console.log("PASS 6 proveedores diferenciados; Puget guardado y recuperado");

    const dst = await api("/agents", "POST", {
      node_id: seed.node_id,
      name: tag + "Pi",
      runtime_type: "pi",
      pi_config: { tools: ["read", "bash"], thinking_level: "off" },
      provider: seed.provider,
      base_url: seed.base_url,
      model: seed.model,
      api_key_ref: seed.api_key_ref,
      use_provider_default: false,
    });
    created.push(dst);
    assert.deepEqual((await api(`/agents/${dst.id}/effective-permissions`)).toolsets, ["read", "bash"]);
    const path = "/workspace/ejemplo.txt";
    policy = await api("/permission-policies", "POST", {
      name: tag,
      network_rules: { deny_all: false, deny_domains: [".example.com"] },
      path_rules: { deny_paths: [path] },
    });
    await button(p, /^Permissions$|^Permisos$/i).click();
    await p.locator(`main select:has(option[value="${policy.id}"])`).first().selectOption(policy.id);
    await p.getByText(/^(Open network|Red abierta)$/).waitFor();
    const panel = p
      .locator("section.v2-card")
      .filter({ hasText: /Test permission|Probar permiso/i })
      .first();
    await panel.locator("select").selectOption("read");
    await panel.locator("input").fill(path);
    const probe = await submit(p, `/agents/${src.id}/test-permission`, button(panel, /^(Test|Probar)$/i));
    assert.equal(probe.allowed, false);
    await panel.getByText(`read · ${path}`, { exact: true }).waitFor();
    await panel.locator("input").fill("/workspace/otro.txt");
    assert.equal(await panel.locator("code").count(), 0);
    console.log("PASS Pi, cambio de red en caliente y simulación de lectura con la ruta correcta");
    await go("/settings?tab=templates");
    const preset = p.locator("main form").filter({ has: p.locator(`option[value="${src.id}"]`) });
    await preset.locator("input").first().fill(tag);
    await preset.locator("select").first().selectOption(src.id);
    template = await submit(p, "/templates", button(preset, /Save template|Guardar plantilla/i));
    assert.equal(template.config.node_id, seed.node_id);
    p.once("dialog", (dialog) => dialog.accept(tag + "Copia"));
    const clone = await submit(
      p,
      `/agents/from-template/${template.id}`,
      button(p.locator("article").filter({ hasText: tag }), /Create from template|Crear desde plantilla/i),
    );
    created.push(clone);
    assert.equal(clone.permission_policy_id, policy.id);
    assert.equal(clone.runtime_profile, "standard");
    await p.waitForURL((u) => u.pathname === `/v2/agents/${clone.id}`);
    p.once("dialog", (dialog) => dialog.accept());
    await button(p, /^(Archive|Archivar)$/i).click();
    await p.waitForURL((u) => u.pathname === "/v2/agents");
    await p.getByLabel(/Include archived|Incluir archivados/i).check();
    const row = p.locator(".v2-agent-row").filter({ hasText: tag + "Copia" });
    await button(row, /^Restore$|^Restaurar$/i).click();
    await button(row, /^Start$|^Iniciar$/i).waitFor();
    assert.equal((await api(`/agents/${clone.id}`)).is_archived, false);
    console.log("PASS guardar y utilizar plantilla con nodo real; archivar y recuperar");
    await go(`/tasks?agent=${src.id}`);
    const form = p.locator("main form");
    await form.locator("select").selectOption(src.id);
    const prompt = "Responde solo con el resultado de 23 por 17.";
    await form.locator("input.v2-input").fill(prompt);
    const queued = await submit(p, "/tasks", button(form, /Queue only|Dejar en cola/i));
    assert.equal(queued.status, "queued");
    const card = p.locator(".v2-board-card").filter({ has: p.locator(`a[href*="${queued.id}"]`) });
    await card.locator("select").selectOption("planned");
    await card.locator("option[value='planned']:checked").waitFor({ state: "attached" });
    await submit(p, `/tasks/${queued.id}/cancel`, button(card, /^Cancel(ar)?$/i));
    await card.getByText("cancelled", { exact: true }).waitFor();
    await go(`/agents/${src.id}`);
    const chat = p.locator("main form").first();
    await chat
      .locator("input[type=file]")
      .setInputFiles({ name: "entrada.txt", mimeType: "text/plain", buffer: Buffer.from("23 x 17") });
    await chat.locator("input.v2-input").fill(prompt);
    const run = await submit(p, "/tasks", chat.locator("button[type=submit]"));
    await p.locator(".v2-chat-msg[data-role=assistant]").filter({ hasText: "391" }).waitFor({ timeout: 150000 });
    await p.reload();
    await p.locator(".v2-chat-msg[data-role=assistant]").filter({ hasText: "391" }).waitFor();
    assert.equal(await p.locator(".v2-chat-msg[data-role=user]").count(), 1);
    const [input] = await Promise.all([
      p.waitForEvent("download"),
      button(p, /entrada\.txt/)
        .first()
        .click(),
    ]);
    assert.equal(await readFile(await input.path(), "utf8"), "23 x 17");
    const list = await api(`/tasks?agent_id=${src.id}`);
    assert.equal(list.length, 2);
    assert.ok(
      list.some((t) => t.id === queued.id && t.status === "cancelled") &&
        list.some((t) => t.id === run.id && t.status === "completed"),
    );
    console.log("PASS dos pedidos idénticos: una cancelación, un resultado Hermes, sin duplicados");
    const attached = (await api(`/tasks?agent_id=${seed.id}`)).find((t) =>
      t.metadata.response_attachments?.some((f) => f.filename === "nota.txt"),
    );
    assert.ok(attached);
    await go(`/tasks?task=${attached.id}`);
    await p.reload();
    const [download] = await Promise.all([
      p.waitForEvent("download"),
      button(p, /nota\.txt/i)
        .first()
        .click(),
    ]);
    assert.equal((await readFile(await download.path(), "utf8")).trim(), "HOLA-BATERIA");
    console.log("PASS descarga desde el historial recargado, 12 bytes verificados");

    await go("/comms");
    const dispatch = p.locator("main form");
    await dispatch.locator("select").nth(0).selectOption(src.id);
    await dispatch.locator("select").nth(1).selectOption(dst.id);
    await dispatch.locator("textarea").fill("Aviso para el equipo");
    const direct = await submit(p, "/comms/send", dispatch.locator("button[type=submit]"));
    assert.equal(direct.status, "recorded");
    assert.equal(direct.task_id, null);
    assert.equal((await api(`/agents/${dst.id}`)).status, "stopped");
    await p.waitForFunction(() => document.querySelector("main form textarea")?.value === "");
    await button(dispatch, /^Delegate$|^Delegar$/i).click();
    await dispatch.locator("textarea").fill("Responde solo el resultado de 8 más 7.");
    const delegated = await submit(p, "/comms/send", dispatch.locator("button[type=submit]"));
    assert.equal(delegated.status, "delegated");
    await p.locator(`a[href="/v2/tasks?task=${delegated.task_id}"]`).first().click();
    await watch(delegated.task_id, "15");
    console.log("PASS aviso sin arranque y delegación con arranque real de Pi");
    await go(`/schedules?agentId=${dst.id}`);
    const cron = p.locator("main form");
    await cron.locator("select").selectOption(dst.id);
    await cron.locator("input").nth(0).fill(tag);
    await cron.locator("input").nth(1).fill("0 9 1 1 *");
    await cron.locator("input").nth(2).fill("Europe/Madrid");
    await button(cron, /Next three runs|Próximas tres ejecuciones/i).click();
    await cron
      .getByText(/· Europe\/Madrid/)
      .nth(2)
      .waitFor();
    await cron.locator("textarea").first().fill("Suma 22 y 12");
    await cron.locator("textarea").last().fill("Solo el número.");
    schedule = await submit(p, "/scheduled-tasks", cron.locator("button[type=submit]"));
    await p.reload();
    await p.locator("main pre").filter({ hasText: "Solo el número." }).waitFor();
    await p.getByText("Europe/Madrid", { exact: true }).first().waitFor();
    const triggered = await submit(p, `/scheduled-tasks/${schedule.id}/run`, button(p, /^Run now$|^Ejecutar ahora$/i).first());
    await watch(triggered.execution_task_id, "34");
    await go(`/schedules?agentId=${dst.id}`);
    await p.locator("main summary").first().click();
    await p.locator(`a[href*="${triggered.execution_task_id}"]`).waitFor();
    console.log("PASS Madrid, formato, tres próximas ejecuciones e historial enlazado al resultado real");
    await go(`/agents/${clone.id}?tab=integrations`);
    const voice = p
      .locator("section.v2-card")
      .filter({ hasText: /Voice \(Local\)/i })
      .first();
    const voiceField = voice.locator("#voice-local-tts_voice");
    await voiceField.fill("qa_no_existe_987");
    await submit(p, `/agents/${clone.id}`, button(voice, /^(Enable|Habilitar|Activar|Save|Guardar)$/i), "PUT");
    const check = button(voice, /Check installation|Comprobar instalación/i);
    const invalid = await submit(p, `/agents/${clone.id}/integrations/voice-local/test`, check);
    assert.equal(invalid.success, false);
    await voiceField.fill("es_MX-ald-medium");
    assert.ok(await check.isDisabled());
    await submit(p, `/agents/${clone.id}`, button(voice, /^Save$|^Guardar$/i), "PUT");
    await button(voice, /Install voice|Instalar voz/i).click();
    const audio = voice.locator("audio");
    await audio.waitFor({ timeout: 170000 });
    const duration = await audio.evaluate(async (a) => {
      await a.play();
      return a.duration;
    });
    assert.ok(duration > 1 && duration < 12);
    await voice
      .getByText(/es_MX-ald-medium/)
      .first()
      .waitFor();
    await button(voice, /^Disable$|^Desactivar$|^Deshabilitar$/i).click();
    await audio.waitFor({ state: "detached" });
    console.log("PASS voz inexistente rechazada, muestra real reproducida en Chrome y desactivada", duration);
    assert.deepEqual(errors, []);
  } catch (e) {
    console.error(new URL(p.url()).pathname, errors);
    throw e;
  } finally {
    await b.close();
    if (schedule) await api(`/scheduled-tasks/${schedule.id}`, "DELETE");
    if (template) await api(`/templates/${template.id}`, "DELETE");
    const agents = await api("/agents?include_archived=true");
    for (const agent of created.reverse()) {
      const match = agents.find((a) => a.id === agent.id && a.friendly_name?.startsWith(tag));
      if (!match) continue;
      if (!match.is_archived) await api(`/agents/${match.id}`, "DELETE");
      await api(`/agents/${match.id}`, "DELETE");
    }
    if (policy) await api(`/permission-policies/${policy.id}`, "DELETE");
    assert.ok(!(await api("/agents?include_archived=true")).some((a) => a.friendly_name?.startsWith(tag)));
  }
}
main().catch((e) => {
  console.error(e.stack.slice(0, 710));
  process.exitCode = 1;
});
