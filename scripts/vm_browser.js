#!/usr/bin/env node
// Prueba de la V2 del tablero en un navegador real (Chrome), contra una instalación ya corrida
// por la batería (necesita al menos un agente en ejecución).
//
//   HQ_URL=http://localhost:3421 HQ_PASS=... HQ_AGENT="Bat A" HQ_SHOTS=./capturas \
//   node scripts/vm_browser.js
//
// HQ_URL: base de la instancia. HQ_PASS: clave del administrador. HQ_AGENT: parte del nombre de
// un agente en ejecución. HQ_SHOTS: carpeta de capturas y resultado.json. Requiere playwright-core
// y Google Chrome instalado (no descarga navegador):  npm i playwright-core
// Entra por el formulario de login, va a V2 PREVIEW > Board y ejercita la página sin recargarla.
// Sale con 1 si algún paso falla. Los avisos de consola previos al tablero se listan aparte.
const { chromium } = require("playwright-core");
const fs = require("fs");

const BASE = (process.env.HQ_URL || "").replace(/\/$/, "");
const USER = process.env.HQ_USER || "admin";
const PASS = process.env.HQ_PASS || "";
const AGENTE = process.env.HQ_AGENT || "";
const SHOTS = process.env.HQ_SHOTS || "";
const MARCA = Date.now().toString(36).slice(-5);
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
  if (r.status === 503) {
    await dormir(1300);
    return api(metodo, ruta, cuerpo);
  }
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
  await pagina.goto(`${BASE}/v2/board`, { waitUntil: "domcontentloaded" });
  const usuario = pagina.getByLabel(/Usuario|Username/i);
  try {
    await usuario.waitFor({ timeout: 20000 });
  } catch {
    return "ya tenía sesión";
  }
  await usuario.fill(USER);
  await pagina.getByLabel(/Contraseña|Password/i).fill(PASS);
  await pagina.locator("form button[type=submit]").first().click();
  await pagina.waitForURL((u) => u.pathname === "/v2/board", { timeout: 20000 });
  try {
    await pagina.getByRole("heading", { level: 1, name: /Tablero|Board/ }).waitFor({ timeout: 30000 });
  } catch (error) {
    await pagina.screenshot({ path: `${SHOTS}/depuracion-tras-login.png`, fullPage: true });
    const texto = (await pagina.locator("body").innerText()).replace(/\s+/g, " ").slice(0, 500);
    console.log("DEPURACION url:", pagina.url(), "| texto:", texto);
    throw error;
  }
  return "login por el formulario y vuelta al tablero";
}

async function esperar(fn, milis, descripcion) {
  const t0 = Date.now();
  while (Date.now() - t0 < milis) {
    if (await fn()) return Date.now() - t0;
    await dormir(500);
  }
  throw new Error(`tiempo de espera agotado: ${descripcion}`);
}

async function enColumna(pagina, etiqueta, titulo) {
  return pagina.evaluate(
    ([et, ti]) => {
      const cabeceras = [...document.querySelectorAll("div")].filter(
        (d) => d.children.length === 0 && new RegExp("^" + et + " \\(\\d+\\)$").test(d.textContent.trim()),
      );
      return cabeceras.some((c) => c.parentElement && c.parentElement.textContent.includes(ti));
    },
    [etiqueta, titulo],
  );
}

async function columnas(pagina) {
  return pagina.evaluate(() =>
    [...document.querySelectorAll("div")]
      .filter((d) => d.children.length === 0 && /^[^\n]+ \(\d+\)$/.test(d.textContent.trim()) && d.classList.contains("v2-agent-meta"))
      .map((d) => d.textContent.trim()),
  );
}

async function captura(pagina, nombre) {
  await pagina.screenshot({ path: `${SHOTS}/${nombre}.png`, fullPage: true });
}

(async () => {
  const navegador = await chromium.launch({ channel: "chrome", headless: true });
  const contexto = await navegador.newContext({ viewport: { width: 1440, height: 1000 }, locale: "es-CL" });
  const pagina = await contexto.newPage();
  const erroresConsola = [];
  const conocidos = [];
  const erroresPagina = [];
  const respuestasMalas = [];
  let sesionIniciada = false;
  const ajenoAlTablero = (texto, url) =>
    /Content Security Policy directive 'script-src 'self'/.test(texto) || /favicon\.ico$/.test(url);
  pagina.on("console", (m) => {
    if (m.type() !== "error") return;
    const url = (m.location() && m.location().url) || "";
    const texto = m.text();
    if (!sesionIniciada && /401/.test(texto)) return;
    if (/\/api\/auth\//.test(url)) return;
    (ajenoAlTablero(texto, url) ? conocidos : erroresConsola).push(`${texto.slice(0, 150)} ← ${url.replace(BASE, "")}`);
  });
  pagina.on("pageerror", (e) => erroresPagina.push(String(e).slice(0, 200)));
  const sockets = [];
  let eventosTablero = 0;
  pagina.on("websocket", (ws) => {
    const s = { url: ws.url().replace(BASE, ""), errores: 0, recibidos: 0 };
    sockets.push(s);
    ws.on("framereceived", ({payload}) => {
      s.recibidos++;
      if (new URL(pagina.url()).pathname === "/v2/board" && String(payload).includes("board.updated")) eventosTablero++;
    });
    ws.on("socketerror", () => s.errores++);
  });
  pagina.on("response", (r) => {
    if (r.status() >= 400 && r.url().includes("/api/board")) respuestasMalas.push(`${r.request().method()} ${new URL(r.url()).pathname} → ${r.status()}`);
  });

  const login = await api("POST", "/auth/login", { username: USER, password: PASS });
  token = login.datos && (login.datos.access_token || login.datos.token);
  if (!token) throw new Error(`login por API → ${login.estado} ${JSON.stringify(login.datos).slice(0, 120)}`);
  const agentes = (await api("GET", "/agents")).datos || [];
  const agente = agentes.find((a) => a.status === "running" && !a.is_archived && (!AGENTE || a.name.includes(AGENTE)));
  if (!agente) throw new Error("no hay agentes en ejecución en la instancia");

  const comoEntró = await entrar(pagina);
  sesionIniciada = true;
  paso("login", true, comoEntró);
  await pagina.getByRole("heading", { level: 1 }).first().waitFor({ timeout: 20000 });
  const titulo = (await pagina.getByRole("heading", { level: 1 }).first().textContent()).trim();
  const es = /^Tablero/.test(titulo);
  const T = es
    ? {
        nuevoCanal: "Nuevo canal", crearCanal: "Crear canal", canalCreado: "Canal creado", canalBorrado: "Canal borrado",
        borrarCanal: "Borrar canal", crearTarea: "Crear tarea", tareaCreada: "Tarea creada", hecha: "Hecha",
        listo: "Listo", cancelada: "Cancelada", cancelar: "Cancelar", tareaCancelada: "Tarea cancelada",
        comentar: "Comentar", dependeDe: "Depende de #1", hilo: ["Sistema", "Avance", "Resultado", "Pedido"],
        cargarMas: /Cargar más \((\d+) de (\d+)\)/,
      }
    : {
        nuevoCanal: "New channel", crearCanal: "Create channel", canalCreado: "Channel created", canalBorrado: "Channel deleted",
        borrarCanal: "Delete channel", crearTarea: "Create task", tareaCreada: "Task created", hecha: "Done",
        listo: "Ready", cancelada: "Cancelled", cancelar: "Cancel", tareaCancelada: "Task cancelled",
        comentar: "Comment", dependeDe: "Depends on #1", hilo: ["System", "Progress", "Result", "Request"],
        cargarMas: /Load more \((\d+) of (\d+)\)/,
      };
  paso("la página del tablero abre en la V2", /Tablero|Board/.test(titulo), `${titulo} · agente ${agente.name} · idioma ${es ? "es" : "en"}`);
  const canalesAntes = ((await api("GET", "/board/channels")).datos || []).length;
  await captura(pagina, "01-tablero");

  const nombreCanal = `Navegador ${MARCA}`;
  await pagina.getByRole("button", { name: T.nuevoCanal, exact: true }).click();
  await pagina.getByRole("textbox").nth(0).fill(nombreCanal);
  await pagina.getByRole("listbox").selectOption(agente.id);
  await captura(pagina, "02-canal-nuevo");
  await pagina.getByRole("button", { name: T.crearCanal, exact: true }).click();
  await pagina.getByText(T.canalCreado, { exact: true }).waitFor({ timeout: 15000 });
  const canal = ((await api("GET", "/board/channels")).datos || []).find((c) => c.name === nombreCanal);
  paso("crear un canal desde la UI", Boolean(canal) && canal.agent_ids.join() === agente.id, canal ? `slug ${canal.slug}, miembros ${canal.agent_ids.length}` : "no apareció en la API");
  await pagina.getByRole("button", { name: new RegExp(nombreCanal) }).click();
  const tareas = async () => (await api("GET", `/board/channels/${canal.id}/tasks?limit=200`)).datos.items || [];

  const textos = pagina.getByRole("textbox");
  await textos.nth(0).fill("Tarea navegador 1");
  await textos.nth(1).fill("Responde solo: NAVER1");
  await pagina.getByRole("button", { name: T.crearTarea, exact: true }).click();
  await esperar(async () => (await tareas()).length === 1, 15000, "tarea 1 en la API");
  await textos.nth(0).fill("Tarea navegador 2");
  await textos.nth(1).fill("Responde solo: NAVER2");
  await textos.nth(2).fill("1");
  await pagina.getByRole("button", { name: T.crearTarea, exact: true }).click();
  await esperar(async () => (await tareas()).length === 2, 15000, "tarea 2 en la API");
  const lista = await tareas();
  const dos = lista.find((t) => t.title === "Tarea navegador 2");
  paso("crear dos tareas desde la UI, la segunda dependiendo de la #1", dos && dos.depends_on.join() === "1", `estados: ${lista.map((t) => `#${t.number} ${t.status}`).join(", ")}`);
  await captura(pagina, "03-tareas-creadas");

  const ms = await esperar(() => enColumna(pagina, T.hecha, "Tarea navegador 2"), 240000, "la #2 pasa a Hecha en la pantalla");
  const finales = await tareas();
  paso("las tareas avanzan a Hecha en pantalla sin recargar", finales.every((t) => t.status === "done") && (await enColumna(pagina, T.hecha, "Tarea navegador 1")), `${Math.round(ms / 1000)} s; resultados: ${finales.map((t) => (t.result || "").slice(0, 20)).join(" | ")}`);
  await captura(pagina, "04-tareas-hechas");

  await pagina.getByRole("button", { name: /Tarea navegador 2/ }).first().click();
  await pagina.getByText(T.dependeDe, { exact: false }).first().waitFor({ timeout: 10000 });
  const detalle = await pagina.locator("section", { hasText: /Tarea navegador 2/ }).last().innerText();
  const etiquetas = T.hilo.filter((e) => detalle.includes(e));
  paso("el detalle muestra pedido, dependencia, hilo con tipos traducidos y resultado", ["Pedido", "Request"].some((p) => detalle.includes(p)) && etiquetas.length >= 3 && /NAVER2/.test(detalle), `etiquetas visibles: ${etiquetas.join(", ")}`);
  await captura(pagina, "05-detalle");

  await textos.nth(0).fill("Tarea navegador 3");
  await textos.nth(1).fill("Escribe un ensayo largo sobre redes (2500 palabras), sin usar herramientas.");
  await pagina.getByRole("button", { name: T.crearTarea, exact: true }).click();
  await esperar(async () => (await tareas()).length === 3, 15000, "tarea 3 en la API");
  await esperar(() => enColumna(pagina, es ? "En curso" : "In progress", "Tarea navegador 3"), 120000, "la #3 entra en curso");
  await pagina.getByRole("button", { name: /Tarea navegador 3/ }).first().click();
  const botonComentar = pagina.getByRole("button", { name: T.comentar, exact: true });
  await botonComentar.waitFor({ timeout: 15000 });
  await pagina.waitForLoadState("networkidle").catch(() => {});
  await pagina.locator("form").filter({ has: botonComentar }).locator("textarea").fill("Ojo con el disco del servidor 2");
  await botonComentar.click();
  await pagina.locator("p", { hasText: "Ojo con el disco del servidor 2" }).first().waitFor({ timeout: 15000 });
  const tarea3 = (await tareas()).find((t) => t.title === "Tarea navegador 3");
  let conComentario = [];
  await esperar(async () => {
    conComentario = tarea3 ? ((await api("GET", `/board/tasks/${tarea3.id}`)).datos.posts || []) : [];
    return conComentario.some((p) => p.body === "Ojo con el disco del servidor 2");
  }, 15000, "el comentario en el API");
  paso("comentar en una tarea en curso", conComentario.some((p) => p.body === "Ojo con el disco del servidor 2" && p.author_type === "user"), `${conComentario.length} entradas en el hilo`);
  await captura(pagina, "06-comentario");

  await pagina.getByRole("button", { name: T.cancelar, exact: true }).click();
  await pagina.getByText(T.tareaCancelada, { exact: true }).waitFor({ timeout: 15000 });
  const cancelada = (await tareas()).find((t) => t.title === "Tarea navegador 3");
  paso("cancelar muestra un aviso legible y deja la tarea Cancelada", cancelada.status === "cancelled" && !T.tareaCancelada.startsWith("v2."), `aviso: «${T.tareaCancelada}», estado ${cancelada.status}`);
  await esperar(() => enColumna(pagina, T.cancelada, "Tarea navegador 3"), 15000, "la #3 pasa a Cancelada en pantalla");
  await captura(pagina, "07-cancelada");

  await pagina.getByRole("combobox").first().selectOption({ label: T.hecha });
  await esperar(async () => (await enColumna(pagina, T.hecha, "Tarea navegador 1")) && !(await enColumna(pagina, T.cancelada, "Tarea navegador 3")), 15000, "el filtro muestra solo las hechas");
  const visibles = await columnas(pagina);
  paso("filtrar por estado", visibles.length === 1 && visibles[0].startsWith(T.hecha), `columnas visibles: ${visibles.join(", ") || "ninguna"}`);
  await pagina.getByRole("combobox").first().selectOption({ index: 0 });

  const masiva = (await api("POST", "/board/channels", { name: `Navegador masiva ${MARCA}`, agent_ids: [agente.id] })).datos;
  const tope = (await api("POST", `/board/channels/${masiva.id}/tasks`, { title: "Tarea tope", body: "x" })).datos;
  for (let i = 0; i < 52; i++) {
    const r = await api("POST", `/board/channels/${masiva.id}/tasks`, { title: `Masiva ${i + 1}`, depends_on: ["#1"] });
    if (r.estado !== 201) throw new Error(`tarea masiva ${i + 1} → ${r.estado}`);
    await dormir(260);
  }
  await api("POST", `/board/tasks/${tope.id}/cancel`);
  await pagina.getByRole("button", { name: new RegExp(`Navegador masiva ${MARCA}`) }).click();
  const botonMas = pagina.getByRole("button", { name: T.cargarMas });
  await botonMas.waitFor({ timeout: 20000 });
  const textoBoton = (await botonMas.innerText()).replace(/\s+/g, " ").trim();
  const tarjetaTope = () => pagina.getByRole("button", { name: /^#1\s+Tarea tope\b/ });
  const antesTope = await tarjetaTope().count();
  await botonMas.click();
  await esperar(async () => (await tarjetaTope().count()) > 0, 15000, "la tarjeta de «Tarea tope» tras cargar más");
  const despuesTope = await tarjetaTope().count();
  const total = ((await api("GET", `/board/channels/${masiva.id}/tasks?limit=1`)).datos || {}).total;
  paso("cargar más cuando el canal supera las 50 tareas", antesTope === 0 && despuesTope === 1 && total === 53, `botón «${textoBoton}», total ${total}; tarjeta de «Tarea tope» ${antesTope} → ${despuesTope}`);
  await captura(pagina, "08-paginacion");

  await pagina.getByRole("button", { name: new RegExp(nombreCanal) }).click();
  let aceptar = false;
  let mensajeDialogo = null;
  pagina.on("dialog", async (d) => {
    mensajeDialogo = d.message();
    if (aceptar) await d.accept();
    else await d.dismiss();
  });
  const botonCanal = pagina.getByRole("button", { name: new RegExp(nombreCanal) });
  await pagina.getByRole("button", { name: T.borrarCanal, exact: true }).click();
  await esperar(() => mensajeDialogo !== null, 10000, "el diálogo de confirmación");
  const sigueTrasRechazar = await botonCanal.count();
  aceptar = true;
  mensajeDialogo = null;
  await pagina.getByRole("button", { name: T.borrarCanal, exact: true }).click();
  await pagina.getByText(T.canalBorrado, { exact: true }).waitFor({ timeout: 15000 });
  await esperar(async () => (await botonCanal.count()) === 0, 15000, "el canal desaparece de la lista");
  const borradoDeVerdad = !((await api("GET", "/board/channels")).datos || []).some((c) => c.id === canal.id);
  paso("borrar el canal pide confirmación y solo borra si se acepta", sigueTrasRechazar === 1 && borradoDeVerdad && mensajeDialogo.includes(nombreCanal), `diálogo: «${mensajeDialogo}»`);
  await captura(pagina, "09-canal-borrado");

  paso(
    "el canal en tiempo real conecta por WebSocket",
    eventosTablero > 0 && sockets.every((s) => s.errores === 0),
    sockets.map((s) => `${s.url} (${s.recibidos} tramas recibidas${s.errores ? `, ${s.errores} errores` : ""})`).join(" | ") || "ninguno",
  );
  paso("sin errores en la consola del navegador", erroresConsola.length === 0, erroresConsola.slice(0, 4).join(" | "));
  console.log(`AVISOS (previos al tablero, no cuentan como fallo): ${conocidos.length} → ${[...new Set(conocidos.map((c) => c.split(" ← ")[0].slice(0, 90)))].join(" | ") || "ninguno"}`);
  paso("sin errores de página", erroresPagina.length === 0, erroresPagina.slice(0, 3).join(" | "));
  paso("sin respuestas 4xx/5xx del API del tablero", respuestasMalas.length === 0, respuestasMalas.slice(0, 5).join(" | "));

  fs.writeFileSync(`${SHOTS}/resultado.json`, JSON.stringify({ base: BASE, idioma: es ? "es" : "en", resultados }, null, 1));
  await navegador.close();
  const fallidos = resultados.filter((r) => !r.ok);
  console.log(`\n==== NAVEGADOR: ${resultados.length - fallidos.length} passed / ${fallidos.length} failed de ${resultados.length} ====`);
  process.exit(fallidos.length ? 1 : 0);
})().catch((e) => {
  console.error("FALLO:", e.message.split("\n").slice(0, 4).join(" "));
  process.exit(1);
});
