const assert = require("node:assert/strict");
const { randomBytes } = require("node:crypto");
const { chromium } = require("playwright-core");

const base = process.env.HQ_URL;
const pass = process.env.HQ_PASS;
const tag = randomBytes(4).toString("hex");
const operator = `operadora${tag}`;
const operatorPass = `Prueba1!${randomBytes(14).toString("hex")}`;
const agentName = `Prueba ${tag}`;
const channelName = `Sala ${tag}`;

async function login(page, username, password, start, destination) {
  await page.goto(`${base}${start}`);
  await page.locator("main.v2-auth .v2-brand").waitFor();
  await page.locator("main.v2-auth form").waitFor();
  await checkWidth(page, "Login");
  if (start !== "/login") {
    await page.locator('a[href="/forgot-password"]').click();
    await page.locator('main.v2-auth input[type="email"]').waitFor();
    await checkWidth(page, "Recuperación");
    await page.locator('a[href="/login"]').click();
  }
  await page.getByLabel(/Username|Usuario/i).fill(username);
  await page.getByLabel(/Password|Contraseña/i).fill(password);
  await page.locator("form button[type=submit]").click();
  await page.waitForURL(`${base}${destination}`);
  await page.locator("main h1").waitFor();
}

async function visit(p, section) {
  await p.locator(`header nav a[href="/v2${section}"]`).click();
  await p.waitForURL((u) => u.pathname === `/v2${section}`);
}

async function submitted(p, path, button, method = "POST") {
  const [response] = await Promise.all([
    p.waitForResponse((r) => new URL(r.url()).pathname === `/api${path}` && r.request().method() === method),
    button.click(),
  ]);
  assert.ok(response.ok(), `${method} ${path}: ${response.status()}`);
  return response.json();
}

async function checkWidth(p, page) {
  for (const width of [390, 768, 1440]) {
    await p.setViewportSize({ width, height: 900 });
    const scroll = await p.evaluate(() => document.documentElement.scrollWidth);
    assert.ok(scroll <= width, `${page}: ${scroll}px / ${width}px`);
  }
}

async function main() {
  assert.ok(base && pass && process.env.HQ_EMPTY === "1", "Indica HQ_URL, HQ_PASS y HQ_EMPTY=1 para la instancia desechable");
  const b = await chromium.launch({ channel: "chrome", headless: true });
  const admin = await b.newPage();
  const user = await b.newPage();
  let socket;
  let nextRequest = 0;
  admin.on("websocket", (ws) => {
    socket = ws;
  });
  const errors = [];
  for (const p of [admin, user]) {
    p.setDefaultTimeout(30000);
    await p.route("**/api/**", async (route) => {
      const start = Math.max(Date.now(), nextRequest);
      nextRequest = start + 215;
      await new Promise((resolve) => setTimeout(resolve, start - Date.now()));
      await route.continue();
    });
    p.on("pageerror", (error) => errors.push(error.message));
    p.on("response", (r) => {
      if (r.status() >= 400 && r.url().includes("/api/") && !/\/auth\/refresh/.test(r.url())) {
        errors.push(`${r.status()} ${new URL(r.url()).pathname}`);
      }
    });
  }
  try {
    await login(admin, process.env.HQ_USER || "admin", pass, "/login", "/v2");
    await admin.goto(`${base}/`);
    await admin.waitForURL(`${base}/v2`);
    await admin.locator('footer a[href="/v1"]').click();
    await admin.waitForURL(`${base}/v1`);
    await admin.locator("main.app-shell-main").waitFor();
    await admin.locator('a[href="/v2"]').first().click();
    await admin.waitForURL(`${base}/v2`);
    await admin.locator("main.v2-page h1").first().waitFor();
    await visit(admin, "/board");
    await admin
      .getByText(/No channels yet|No hay canales|Aún no hay canales/i)
      .first()
      .waitFor();
    assert.equal(await admin.locator("main select").count(), 0);
    await visit(admin, "/agents");
    await admin.getByRole("button", { name: /^(New agent|Nuevo agente)$/i }).click();
    const form = admin.locator("main form").first();
    await form.locator("select:has(option[value='standard'])").waitFor();
    await form
      .locator("option")
      .filter({ hasText: /online/i })
      .first()
      .waitFor({ state: "attached" });
    await form.locator("#agent-name").fill(agentName);
    const agent = await submitted(admin, "/agents", form.locator('[type="submit"]'));
    assert.equal(agent.runtime_profile, "standard");
    assert.equal(agent.permission_policy_id, null);
    await admin.waitForURL((u) => u.pathname === `/v2/agents/${agent.id}`);
    await admin.locator(".v2-chat").waitFor();
    await checkWidth(admin, "Agente");
    console.log("PASS login en V2, ida y vuelta a V1, alta standard y detalle adaptable");
    await visit(admin, "/users");
    await admin.locator("#user-login").fill(operator);
    await admin.locator("#user-password").fill(operatorPass);
    const create = admin.locator("main form").first();
    await create.locator("summary").click();
    await create.getByLabel(agentName).check();
    const account = await submitted(admin, "/users", create.locator('[type="submit"]'));
    assert.deepEqual(account.assigned_agent_ids, [agent.id]);
    await admin.reload();
    await admin.getByText(`@${operator}`, { exact: false }).first().waitFor();
    await checkWidth(admin, "Usuarios");
    const deepLink = "/v2/board?origen=qa#canales";
    await login(user, operator, operatorPass, deepLink, deepLink);
    await user
      .getByText(/Ask an administrator|Pide al administrador/i)
      .first()
      .waitFor();
    assert.equal(await user.locator('nav [href="/v2/users"],nav [href="/v2/settings"],nav [href="/v2/builder"]').count(), 0);
    await visit(user, "/agents");
    await user.locator(`main a[href="/v2/agents/${agent.id}"]`).waitFor();
    await visit(user, "/board");
    console.log("PASS enlace profundo con parámetros, asignación persistida y visibilidad del rol normal");
    await visit(admin, "/board");
    await admin.getByRole("button", { name: /^(New channel|Nuevo canal)$/i }).click();
    const channelForm = admin.locator("main form").first();
    await channelForm.locator('input[type="text"],input:not([type])').first().fill(channelName);
    await channelForm.locator("select[multiple]").selectOption(agent.id);
    await channelForm.getByLabel(new RegExp(operator)).check();
    const channel = await submitted(
      admin,
      "/board/channels",
      channelForm.getByRole("button", { name: /Create channel|Crear canal/i }),
    );
    assert.deepEqual(channel.user_ids, [account.id]);
    assert.deepEqual(channel.agent_ids, [agent.id]);
    await admin.getByRole("button", { name: /Manage members|Gestionar miembros/i }).waitFor();
    await user.reload();
    await user.getByRole("button", { name: new RegExp(channelName) }).waitFor();
    await checkWidth(user, "Tablero");
    const taskForm = admin.locator("main form").first();
    const title = `Coordinar ${tag}`;
    await taskForm.locator("input").first().fill(title);
    await taskForm.locator("textarea").first().fill("Preparar una nota");
    const task = await submitted(
      admin,
      `/board/channels/${channel.id}/tasks`,
      taskForm.getByRole("button", { name: /Create task|Crear tarea/i }),
    );
    await user.getByRole("button", { name: new RegExp(title) }).click();
    const comment = `Recibido ${tag}`;
    const reply = user.locator("main form").filter({ has: user.getByRole("button", { name: /^(Comment|Comentar)$/i }) });
    await reply.locator("textarea").fill(comment);
    await admin.getByRole("button", { name: new RegExp(title) }).click();
    assert.ok(socket && !socket.isClosed());
    await Promise.all([
      socket.waitForEvent("framereceived", {
        predicate: (e) => String(e.payload).includes("board.updated") && String(e.payload).includes(channel.id),
      }),
      submitted(user, `/board/tasks/${task.id}/posts`, reply.locator("button")),
    ]);
    await admin.getByText(comment, { exact: true }).waitFor();
    await user.reload();
    await user.getByRole("button", { name: new RegExp(title) }).click();
    await user.getByText(comment, { exact: true }).waitFor();
    console.log("PASS primer canal, invitación, tarea y comentario entre dos sesiones con evento real");
    await user.locator('header a[href="/v2/account"]').click();
    await user.locator("#profile-theme").selectOption("light");
    await user.locator("#profile-locale").selectOption("es");
    await submitted(
      user,
      "/auth/me/preferences",
      user
        .locator("form")
        .filter({ has: user.locator("#profile-theme") })
        .locator('button[type="submit"]'),
      "PUT",
    );
    await user.reload();
    await user.locator('.v2-root[data-v2theme="paper"]').waitFor();
    await user.getByRole("heading", { name: "Mi cuenta" }).waitFor();
    await checkWidth(user, "Mi cuenta");
    for (const section of ["", "/agents", "/schedules", "/tasks", "/comms", "/approvals", "/audit", "/settings"]) {
      await visit(admin, section);
      await admin.locator("main h1").first().waitFor();
      await admin.waitForLoadState("networkidle");
      await checkWidth(admin, section || "Inicio");
    }
    console.log("PASS idioma y tema después de recarga, 12 vistas a 390, 768 y 1440 px");
    await user.close();
    const phrase = randomBytes(16).toString("hex");
    await admin.locator('main input[type="password"]').first().fill(phrase);
    for (const box of await admin.locator('.backup-option input[type="checkbox"]').all()) await box.check();
    const [zip] = await Promise.all([
      admin.waitForEvent("download", { timeout: 90000 }),
      admin.getByRole("button", { name: /^(Create backup|Crear copia)$/i }).click(),
    ]);
    assert.ok(zip.suggestedFilename().endsWith(".zip"));
    await visit(admin, "/board");
    await admin.getByRole("button", { name: /^(New channel|Nuevo canal)$/i }).click();
    const extra = `Temporal ${tag}`;
    await admin.locator("main form").first().locator("input").first().fill(extra);
    await submitted(admin, "/board/channels", admin.getByRole("button", { name: /^(Create channel|Crear canal)$/i }));
    await admin.getByRole("button", { name: new RegExp(extra) }).waitFor();
    await visit(admin, "/settings");
    await admin.locator('main input[type="file"][accept*=".zip"]').setInputFiles(await zip.path());
    await admin.locator('main input[type="password"]').last().fill(phrase);
    const check = await submitted(
      admin,
      "/backup/validate",
      admin.getByRole("button", { name: /^(Validate backup|Validar copia)$/i }),
    );
    assert.ok(check.valid, check.errors.join(", "));
    assert.equal(check.summary.counts.board_channels, 1);
    assert.equal(check.summary.counts.board_channel_users, 1);
    assert.ok(check.summary.counts.board_posts >= 1);
    await admin.locator('select:has(option[value="replace"])').selectOption("replace");
    admin.once("dialog", (d) => d.accept());
    let lastStep;
    const [job, finish] = await Promise.all([
      submitted(admin, "/backup/restore", admin.getByRole("button", { name: /^(Restore backup|Restaurar copia)$/i })),
      admin.waitForResponse(
        async (r) => {
          if (!r.url().includes("/backup/restore-jobs/")) return false;
          const state = await r.json();
          if (state.current_step !== lastStep) console.log(state.status, state.current_step);
          lastStep = state.current_step;
          return ["failed", "succeeded"].includes(state.status);
        },
        { timeout: 150000 },
      ),
    ]);
    const result = await finish.json();
    assert.equal(result.id, job.id);
    assert.equal(result.status, "succeeded", result.error);
    await admin.reload();
    await visit(admin, "/board");
    await admin.getByRole("button", { name: new RegExp(title) }).click();
    assert.equal(await admin.getByRole("button", { name: new RegExp(extra) }).count(), 0);
    await admin.getByText(comment, { exact: true }).waitFor();
    console.log("PASS ZIP creado, validado y restaurado desde Ajustes V2, con relectura del hilo tras reemplazo");
    assert.deepEqual(errors, []);
    const health="**/api/dashboard/health";
    await admin.route(health,route=>route.fulfill({status:503,contentType:"application/json",body:"{}"}));
    await admin.locator(".v2-health[data-tone=error]").filter({hasText:/Data unavailable|Datos sin actualizar/}).waitFor({timeout:40000});
    await admin.getByText(comment,{exact:true}).waitFor();
    await admin.unroute(health);
    const retry=admin.getByRole("alert").getByRole("button",{name:/Retry|Reintentar/i}).first();
    await retry.click();
    await admin.locator(".v2-health").filter({hasText:/No recent errors|Sin errores recientes|recent errors|errores recientes/}).waitFor();
    assert.ok(errors.length && errors.every(s=>s==="503 /api/dashboard/health"));
    console.log("PASS 503 simulado: estado degradado, datos conservados y recuperación manual");
  } catch (error) {
    console.error("Rutas", new URL(admin.url()).pathname, new URL(user.url()).pathname, errors);
    throw error;
  } finally {
    await b.close();
  }
}
main().catch((e) => {
  console.error(e.stack.slice(0, 680));
  process.exitCode = 1;
});
