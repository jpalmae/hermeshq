#!/usr/bin/env node
// Prueba en navegador real (Chrome) de la gestión de red: la pestaña de permisos del agente, el
// editor de políticas y la pestaña "Salida de red" de Ajustes. Corre contra una instalación ya
// pasada por la batería (necesita los agentes "Bat A" y "Bat N" y la política "Bat Abierta").
//
//   HQ_URL=http://localhost:3421 HQ_PASS=... HQ_SHOTS=./capturas \
//   node scripts/vm_browser_red.js
//
// HQ_URL: base de la instancia. HQ_PASS: clave del administrador. HQ_SHOTS: carpeta de capturas.
// HQ_AGENT_T y HQ_AGENT_N: inicio del nombre de un agente técnico sin política y de uno con la
// política abierta. Requiere playwright-core y Google Chrome (no descarga navegador).
// Sale con 1 si algún paso falla.
const { chromium } = require("playwright-core");
const fs = require("fs");

const BASE = (process.env.HQ_URL || "").replace(/\/$/, "");
const USER = process.env.HQ_USER || "admin";
const PASS = process.env.HQ_PASS || "";
const AGENTE_T = process.env.HQ_AGENT_T || "Bat A";
const AGENTE_N = process.env.HQ_AGENT_N || "Bat N";
const POLITICA = process.env.HQ_POLICY || "Bat Abierta";
const SHOTS = process.env.HQ_SHOTS || "";
if (!BASE || !PASS || !SHOTS) {
  console.error("faltan HQ_URL, HQ_PASS u HQ_SHOTS");
  process.exit(2);
}
fs.mkdirSync(SHOTS, { recursive: true });

const resultados = [];
function paso(nombre, ok, detalle = "") {
  resultados.push({ nombre, ok, detalle });
  console.log(`${ok ? "PASS" : "FAIL"} ${nombre}${detalle ? " :: " + detalle : ""}`);
}
const dormir = (ms) => new Promise((r) => setTimeout(r, ms));

let token = null;
async function api(metodo, ruta, cuerpo) {
  const r = await fetch(`${BASE}/api${ruta}`, {
    method: metodo,
    headers: { "Content-Type": "application/json", "User-Agent": "hq-navegador/1.0", ...(token ? { Authorization: `Bearer ${token}` } : {}) },
    body: cuerpo === undefined ? undefined : JSON.stringify(cuerpo),
  });
  const texto = await r.text();
  let datos = null;
  try {
    datos = texto ? JSON.parse(texto) : null;
  } catch {
    datos = texto;
  }
  return { estado: r.status, datos };
}

async function entrar(pagina) {
  await pagina.goto(`${BASE}/v2/agents`, { waitUntil: "domcontentloaded" });
  const usuario = pagina.getByLabel(/Usuario|Username/i);
  try {
    await usuario.waitFor({ timeout: 20000 });
  } catch {
    return;
  }
  await usuario.fill(USER);
  await pagina.getByLabel(/Contraseña|Password/i).fill(PASS);
  await pagina.locator("form button[type=submit]").first().click();
  await pagina.waitForURL((u) => u.pathname === "/v2/agents", { timeout: 20000 });
}

function texto(es, en) {
  const escapar = (valor) => valor.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  return new RegExp(`^(?:${escapar(es)}|${escapar(en)})$`);
}

async function visible(pagina, texto, milis = 30000) {
  const localizador = pagina.getByText(texto, { exact: false }).first();
  await localizador.waitFor({ timeout: milis });
  return localizador.isVisible();
}

async function permisosDe(pagina, agentId) {
  await pagina.goto(`${BASE}/v2/agents/${agentId}`, { waitUntil: "domcontentloaded" });
  await pagina.getByRole("button", { name: texto("Permisos", "Permissions") }).first().click();
  await visible(pagina, texto("Red de este agente", "This agent's network"));
}

async function probar(pagina, herramienta, entrada) {
  const tarjeta = pagina.locator("section.v2-card", { hasText: /Probar permiso|Test permission/ });
  await tarjeta.locator("select").selectOption(herramienta);
  await tarjeta.locator("input").first().fill(entrada);
  await tarjeta.getByRole("button", { name: texto("Probar", "Test") }).click();
  await visible(pagina, texto("Permitido", "Allowed"), 30000);
}

(async () => {
  const navegador = await chromium.launch({ channel: "chrome", headless: true });
  const pagina = await navegador.newPage({ viewport: { width: 1400, height: 1000 } });
  let siguiente = 0;
  await pagina.route("**/api/**", async (route) => {
    const inicio = Math.max(siguiente, Date.now());
    siguiente = inicio + 230;
    await dormir(inicio - Date.now());
    await route.continue();
  });
  try {
    await entrar(pagina);
    const sesion = await api("POST", "/auth/login", { username: USER, password: PASS });
    token = sesion.datos?.access_token || null;
    paso("login", Boolean(token), token ? "sesión iniciada y token emitido" : `HTTP ${sesion.estado}`);

    const agentes = (await api("GET", "/agents")).datos || [];
    const idT = (agentes.find((a) => (a.friendly_name || a.name || "").startsWith(AGENTE_T)) || {}).id;
    const idN = (agentes.find((a) => (a.friendly_name || a.name || "").startsWith(AGENTE_N)) || {}).id;
    paso("agentes de la batería", Boolean(idT && idN), `${AGENTE_T}=${Boolean(idT)} ${AGENTE_N}=${Boolean(idN)}`);

    await permisosDe(pagina, idT);
    const lista = await visible(pagina, texto("Lista de la instalación", "Installation list"));
    const comoAbrir = await pagina.getByRole("link", { name: texto("Abrir o cerrar con una política", "Open or close with a policy") }).first().isVisible();
    const aviso = await visible(pagina, /Simulación: no ejecuta nada|Simulation: nothing is executed/);
    await pagina.screenshot({ path: `${SHOTS}/01-permisos-agente-sin-politica.png`, fullPage: true });
    paso("un agente sin política ve que usa la lista de la instalación y cómo abrir la red", lista && comoAbrir && aviso, `lista de la instalación=${lista} cómo abrirla=${comoAbrir} aviso de simulación=${aviso}`);

    await probar(pagina, "terminal", "ls -la");
    const cargada = await visible(pagina, texto("Herramienta configurada. Carga y ejecución sin comprobar.", "Tool configured. Loading and execution unverified."));
    const sinAlerta = (await pagina.locator('[role="alert"]').count()) === 0;
    paso("Probar permiso confirma cuando el agente tiene la herramienta", cargada && sinAlerta, `confirmación=${cargada} sin alerta=${sinAlerta}`);

    await permisosDe(pagina, idN);
    const porPolitica = await visible(pagina, texto("Red abierta", "Open network"));
    const nombrePolitica = await visible(pagina, POLITICA);
    const denegado = await visible(pagina, ".example.com");
    await pagina.screenshot({ path: `${SHOTS}/02-permisos-agente-con-politica.png`, fullPage: true });
    paso("un agente con política abierta ve la política y sus dominios denegados", porPolitica && nombrePolitica && denegado, `red abierta=${porPolitica} política=${nombrePolitica} .example.com=${denegado}`);

    await probar(pagina, "terminal", "ls -la");
    const alerta = pagina.locator('[role="alert"]').filter({ hasText: /no incluye la herramienta|configuration excludes the tool/ });
    await alerta.waitFor({ timeout: 30000 });
    await pagina.screenshot({ path: `${SHOTS}/03-probar-permiso-sin-herramienta.png`, fullPage: true });
    paso("Probar permiso avisa de que la política lo permite pero la herramienta no está cargada", await alerta.isVisible(), (await alerta.innerText()).slice(0, 140));

    await pagina.goto(`${BASE}/v2/settings?tab=permissionPolicies`, { waitUntil: "domcontentloaded" });
    await visible(pagina, /Red abierta: 1 denegados|Open network: 1 denied/);
    const tarjeta = pagina.locator("section.v2-card", { hasText: POLITICA }).first();
    await tarjeta.getByRole("button", { name: texto("Editar", "Edit") }).click();
    await visible(pagina, texto("Dominios denegados", "Denied domains"));
    const chipDenegado = await visible(pagina, ".example.com");
    await pagina.screenshot({ path: `${SHOTS}/04-editor-politica-abierta.png`, fullPage: true });
    paso("el editor de políticas muestra el modo abierto y su lista de denegados", chipDenegado, `modo abierto con .example.com=${chipDenegado}`);

    await pagina.getByRole("combobox", { name: texto("Modo", "Mode") }).selectOption("closed");
    await visible(pagina, texto("Dominios permitidos", "Allowed domains"));
    await pagina.getByLabel(texto("Dominios permitidos", "Allowed domains")).fill(".prueba.com");
    await pagina.getByLabel(texto("Dominios permitidos", "Allowed domains")).press("Enter");
    const anadido = await visible(pagina, ".prueba.com");
    await pagina.screenshot({ path: `${SHOTS}/05-editor-politica-cerrada.png`, fullPage: true });
    paso("el editor pasa a modo cerrado y añade un dominio permitido", anadido, `.prueba.com en permitidos=${anadido}`);
    await pagina.getByRole("button", { name: texto("Cancelar", "Cancel") }).click();

    const antes = (await api("GET", "/settings/egress")).datos?.extras || [];
    await pagina.goto(`${BASE}/v2/settings?tab=egress`, { waitUntil: "domcontentloaded" });
    const despliegue = await visible(pagina, texto("Del despliegue", "From the deployment"));
    await pagina.getByLabel(texto("Añadidos desde la interfaz", "Added from the interface")).fill(".example.org");
    await pagina.getByRole("button", { name: texto("Añadir", "Add") }).click();
    const guardado = pagina.waitForResponse(r=>r.url().endsWith("/settings/egress/extras") && r.request().method()==="PUT");
    await pagina.getByRole("button", { name: texto("Guardar lista", "Save list") }).click();
    if (!(await guardado).ok()) throw new Error(`Guardar lista: HTTP ${(await guardado).status()}`);
    let con = null;
    for (let i = 0; i < 20 && !con?.includes(".example.org"); i += 1) {
      await dormir(500);
      con = (await api("GET", "/settings/egress")).datos?.extras || null;
    }
    await pagina.screenshot({ path: `${SHOTS}/06-salida-de-red.png`, fullPage: true });
    paso("la lista de la instalación se edita desde Ajustes", despliegue && Boolean(con?.includes(".example.org")), `del despliegue=${despliegue} añadido=${JSON.stringify(con)}`);

    await pagina.getByRole("button", { name: texto("Quitar .example.org", "Remove .example.org") }).click();
    await pagina.getByRole("button", { name: texto("Guardar lista", "Save list") }).click();
    let sin = con;
    for (let i = 0; i < 20 && JSON.stringify(sin) !== JSON.stringify(antes); i += 1) {
      await dormir(500);
      sin = (await api("GET", "/settings/egress")).datos?.extras || null;
    }
    paso("y se puede dejar como estaba", JSON.stringify(sin) === JSON.stringify(antes), `extras=${JSON.stringify(sin)}`);
  } catch (error) {
    try {
      await pagina.screenshot({ path: `${SHOTS}/depuracion-error.png`, fullPage: true });
      const texto = (await pagina.locator("body").innerText()).replace(/\s+/g, " ").slice(0, 400);
      paso("ejecución interrumpida", false, `${error.message.slice(0, 160)} | página: ${texto}`);
    } catch {
      paso("ejecución interrumpida", false, error.message.slice(0, 200));
    }
  } finally {
    await navegador.close();
  }
  fs.writeFileSync(`${SHOTS}/resultado-red.json`, JSON.stringify(resultados, null, 1));
  const fallidos = resultados.filter((r) => !r.ok);
  console.log(`\n==== NAVEGADOR (red): ${resultados.length - fallidos.length} passed / ${fallidos.length} failed ====`);
  process.exit(fallidos.length ? 1 : 0);
})();
