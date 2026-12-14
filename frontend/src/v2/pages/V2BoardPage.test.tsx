import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { I18nProvider } from "../../lib/i18n";

const AGENTES = [
  { id: "a1", name: "Agente Uno", friendly_name: "Agente Uno", status: "running", is_archived: false },
  { id: "a2", name: "Agente Dos", friendly_name: "Agente Dos", status: "stopped", is_archived: false },
  { id: "a3", name: "Agente Tres", friendly_name: "Agente Tres", status: "running", is_archived: false },
];
const USUARIOS = [{ id: "u1", username: "mia", display_name: "Mia" }];
const CANAL = {
  id: "c1",
  slug: "operaciones",
  name: "Operaciones",
  description: null,
  agent_ids: ["a1", "a2"],
  user_ids: ["u1"],
  open_tasks: 3,
};
const FECHA = "2026-12-04T12:00:00Z";

function tarea(extra: Record<string, unknown>) {
  return {
    id: "t1",
    channel_id: "c1",
    number: 1,
    title: "Revisar disco",
    body: "Revisa el disco del servidor 2",
    status: "ready",
    priority: 5,
    labels: [],
    created_by_user_id: null,
    created_by_agent_id: null,
    assigned_agent_id: null,
    assigned_agent_name: null,
    attempt_count: 0,
    result: null,
    blocked_reason: null,
    depends_on: [],
    waiting_for: [],
    queued_at: FECHA,
    last_activity_at: FECHA,
    completed_at: null,
    created_at: FECHA,
    updated_at: FECHA,
    ...extra,
  };
}

const mutacion = () => ({ mutateAsync: vi.fn().mockResolvedValue({}), isPending: false });
const mundo: { canales: unknown[]; pagina: { items: unknown[]; total: number }; detalle: unknown; limites: number[] } = {
  canales: [],
  pagina: { items: [], total: 0 },
  detalle: null,
  limites: [],
};
const acciones = {
  crearCanal: mutacion(),
  borrarCanal: mutacion(),
  crearTarea: mutacion(),
  accion: mutacion(),
  comentario: mutacion(),
};

vi.mock("../../api/agents", () => ({ useAgents: () => ({ data: AGENTES }) }));
vi.mock("../../api/users", () => ({ useUsers: () => ({ data: USUARIOS }) }));
vi.mock("../../stores/sessionStore", () => ({
  useSessionStore: (selector: (s: object) => unknown) => selector({user: {id: "admin", role: "admin"}}),
}));
vi.mock("../../api/board", () => ({
  useBoardChannels: () => ({ data: mundo.canales, isLoading: false }),
  useBoardTasks: (_id: string | null, _estado?: string, limite = 50) => {
    mundo.limites.push(limite);
    return { data: mundo.pagina };
  },
  useBoardTaskDetail: (id: string | null) => ({ data: id ? mundo.detalle : undefined }),
  useCreateBoardChannel: () => acciones.crearCanal,
  useDeleteBoardChannel: () => acciones.borrarCanal,
  useCreateBoardTask: () => acciones.crearTarea,
  useBoardTaskAction: () => acciones.accion,
  useCreateBoardPost: () => acciones.comentario,
}));
vi.mock("../toast", () => ({
  v2toast: { success: vi.fn(), error: vi.fn() },
  extractErrorMessage: (_error: unknown, fallback: string) => fallback,
}));
vi.mock("../../stores/realtimeStore", () => ({
  useRealtimeStore: (selector: (state: { events: unknown[] }) => unknown) => selector({ events: [] }),
}));

const { V2BoardPage } = await import("./V2BoardPage");
const { v2toast } = await import("../toast");
const confirmar = window.confirm;

function pintar(url = "/v2/board") {
  const cliente = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={cliente}>
      <MemoryRouter initialEntries={[url]}>
        <I18nProvider locale="es">
          <V2BoardPage />
        </I18nProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  vi.clearAllMocks();
  mundo.canales = [CANAL];
  mundo.pagina = { items: [], total: 0 };
  mundo.detalle = null;
  mundo.limites = [];
  window.confirm = confirmar;
});

describe("V2BoardPage: tablero de trabajo compartido", () => {
  it("abre desde el mapa el canal y el detalle aunque la tarjeta no esté en la primera página", () => {
    mundo.canales = [CANAL, { ...CANAL, id: "c2", name: "Taller" }];
    mundo.detalle = { ...tarea({ id: "t2", channel_id: "c2", title: "Decidir horario", status: "blocked" }), posts: [] };
    pintar("/v2/board?channel=c2&task=t2");
    expect(screen.getByRole("heading", { name: "Decidir horario" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /Abrir mapa/ })).toHaveAttribute("href", "/v2/map?view=dependencies&channel=c2");
    fireEvent.click(screen.getByRole("button", { name: /Operaciones/ }));
    expect(screen.queryByRole("heading", { name: "Decidir horario" })).toBeNull();
  });

  it("no mezcla una tarea de otro canal al abrir un enlace desactualizado", () => {
    mundo.detalle = { ...tarea({ id: "t2", channel_id: "c2", title: "Otro canal" }), posts: [] };
    pintar("/v2/board?channel=c1&task=t2");
    expect(screen.queryByText("Otro canal")).toBeNull();
    expect(screen.queryByRole("button", { name: "Cancelar" })).toBeNull();
  });

  it("sin canales permite crear el primero con una persona invitada", async () => {
    mundo.canales = [];
    pintar();
    expect(screen.getByText("Sin canales todavía")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Operaciones/ })).toBeNull();
    fireEvent.click(screen.getByRole("button", {name: "Nuevo canal"}));
    fireEvent.change(screen.getAllByRole("textbox")[0], {target: {value: "Primer equipo"}});
    fireEvent.click(screen.getByRole("checkbox", {name: /Mia/}));
    fireEvent.click(screen.getByRole("button", {name: "Crear canal"}));
    expect(acciones.crearCanal.mutateAsync).toHaveBeenCalledWith(expect.objectContaining({user_ids: ["u1"]}));
    await waitFor(()=>expect(screen.queryByRole("button",{name:"Crear canal"})).toBeNull());
  });

  it("muestra los canales con sus miembros y avisa cuáles están detenidos", () => {
    pintar();
    expect(screen.getByRole("button", { name: /Operaciones/ })).toBeInTheDocument();
    expect(screen.getByText("Agente Uno")).toBeInTheDocument();
    expect(screen.getByText("Mia")).toBeInTheDocument();
    expect(screen.getByText(/Agentes del canal detenidos \(no toman trabajo\): Agente Dos/)).toBeInTheDocument();
  });

  it("agrupa las tareas por estado y muestra la espera y el motivo de bloqueo", () => {
    mundo.pagina = {
      total: 2,
      items: [
        tarea({ id: "t2", number: 2, title: "Restaurar", waiting_for: [1] }),
        tarea({ id: "t3", number: 3, title: "Migrar", status: "blocked", blocked_reason: "Falta acceso" }),
      ],
    };
    pintar();
    expect(screen.getByText("Listo (1)")).toBeInTheDocument();
    expect(screen.getByText("Bloqueada (1)")).toBeInTheDocument();
    expect(screen.getByText(/espera #1/)).toBeInTheDocument();
    expect(screen.getAllByText(/Falta acceso/).length).toBeGreaterThan(0);
  });

  it("una tarea bloqueada ofrece desbloquear y cancelar, con aviso legible y hilo bien etiquetado", async () => {
    mundo.pagina = { total: 1, items: [tarea({ id: "t3", number: 3, title: "Migrar", status: "blocked" })] };
    mundo.detalle = {
      ...tarea({ id: "t3", number: 3, title: "Migrar", status: "blocked", blocked_reason: "Falta acceso al servidor" }),
      posts: [
        {
          id: "p1",
          author_name: "Agente Uno",
          author_type: "agent",
          kind: "update",
          body: "Mitad del análisis hecho",
          created_at: FECHA,
        },
        { id: "p2", author_name: null, author_type: "system", kind: "system", body: "Asignada a Agente Uno.", created_at: FECHA },
        { id: "p3", author_name: "Mia", author_type: "user", kind: "update", body: "Reviso el disco", created_at: FECHA },
      ],
    };
    pintar();
    fireEvent.click(screen.getByRole("button", { name: /Migrar/ }));
    expect(screen.getByText("Mitad del análisis hecho")).toBeInTheDocument();
    expect(screen.getByText(/Agente Uno · Avance ·/)).toBeInTheDocument();
    expect(screen.getByText(/Sistema ·/)).toBeInTheDocument();
    expect(screen.getByText(/Mia · Comentario ·/)).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Desbloquear" }));
    await waitFor(() => expect(acciones.accion.mutateAsync).toHaveBeenCalledWith({ taskId: "t3", action: "unblock" }));
    expect(v2toast.success).toHaveBeenCalledWith("Tarea desbloqueada: vuelve a la lista");

    fireEvent.click(screen.getByRole("button", { name: "Cancelar" }));
    await waitFor(() => expect(acciones.accion.mutateAsync).toHaveBeenCalledWith({ taskId: "t3", action: "cancel" }));
    expect(v2toast.success).toHaveBeenLastCalledWith("Tarea cancelada");
  });

  it("una tarea hecha muestra el resultado y no ofrece acciones ni comentario", () => {
    mundo.pagina = { total: 1, items: [tarea({ status: "done", result: "Resuelto: era el disco" })] };
    mundo.detalle = { ...tarea({ status: "done", result: "Resuelto: era el disco" }), posts: [] };
    pintar();
    fireEvent.click(screen.getByRole("button", { name: /Hecha/ }));
    expect(screen.getByText("Resuelto: era el disco")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Desbloquear" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Cancelar" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Volver a la lista" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Comentar" })).toBeNull();
  });

  it("una tarea fallida ofrece volver a la lista", async () => {
    mundo.pagina = { total: 1, items: [tarea({ status: "failed" })] };
    mundo.detalle = { ...tarea({ status: "failed" }), posts: [] };
    pintar();
    fireEvent.click(screen.getByRole("button", { name: /Revisar disco/ }));
    fireEvent.click(screen.getByRole("button", { name: "Volver a la lista" }));
    await waitFor(() => expect(acciones.accion.mutateAsync).toHaveBeenCalledWith({ taskId: "t1", action: "requeue" }));
    expect(v2toast.success).toHaveBeenCalledWith("Tarea devuelta a la lista");
  });

  it("una tarea viva acepta un comentario", async () => {
    mundo.pagina = { total: 1, items: [tarea({})] };
    mundo.detalle = { ...tarea({}), posts: [] };
    pintar();
    fireEvent.click(screen.getByRole("button", { name: /Revisar disco/ }));
    const comentario = screen.getByRole("button", { name: "Comentar" });
    expect(comentario).toBeDisabled();
    fireEvent.change(screen.getAllByRole("textbox").at(-1)!, { target: { value: "Ojo con el disco" } });
    fireEvent.click(screen.getByRole("button", { name: "Comentar" }));
    await waitFor(() => expect(acciones.comentario.mutateAsync).toHaveBeenCalledWith({ taskId: "t1", body: "Ojo con el disco" }));
  });

  it("crear una tarea envía las dependencias tal como se escribieron", async () => {
    pintar();
    const campos = screen.getAllByRole("textbox");
    fireEvent.change(campos[0], { target: { value: "Migrar" } });
    fireEvent.change(screen.getByPlaceholderText("1, 3"), { target: { value: "1, 3" } });
    fireEvent.click(screen.getByRole("button", { name: "Crear tarea" }));
    await waitFor(() =>
      expect(acciones.crearTarea.mutateAsync).toHaveBeenCalledWith({
        channelId: "c1",
        title: "Migrar",
        body: undefined,
        priority: 5,
        depends_on: ["1", "3"],
      }),
    );
    expect(v2toast.success).toHaveBeenCalledWith("Tarea creada");
  });

  it("borrar un canal pide confirmación y solo borra si se acepta", async () => {
    pintar();
    window.confirm = vi.fn(() => false);
    fireEvent.click(screen.getByRole("button", { name: "Borrar canal" }));
    expect(window.confirm).toHaveBeenCalledWith(
      "¿Borrar el canal «Operaciones»? Se pierden sus tareas terminadas y sus hilos.",
    );
    expect(acciones.borrarCanal.mutateAsync).not.toHaveBeenCalled();

    window.confirm = vi.fn(() => true);
    fireEvent.click(screen.getByRole("button", { name: "Borrar canal" }));
    await waitFor(() => expect(acciones.borrarCanal.mutateAsync).toHaveBeenCalledWith("c1"));
  });

  it("crea un canal con los agentes elegidos", async () => {
    pintar();
    fireEvent.click(screen.getByRole("button", { name: "Nuevo canal" }));
    const campos = screen.getAllByRole("textbox");
    fireEvent.change(campos[0], { target: { value: "Soporte" } });
    fireEvent.change(screen.getByRole("listbox"), { target: { value: ["a3"] } });
    fireEvent.click(screen.getByRole("button", { name: "Crear canal" }));
    await waitFor(() =>
      expect(acciones.crearCanal.mutateAsync).toHaveBeenCalledWith({ name: "Soporte", description: undefined, agent_ids: ["a3"] }),
    );
    expect(v2toast.success).toHaveBeenCalledWith("Canal creado");
  });

  it("al crear un canal ofrece todos los agentes, incluso los del canal que se está viendo", async () => {
    pintar();
    fireEvent.click(screen.getByRole("button", { name: "Nuevo canal" }));
    const opciones = within(screen.getByRole("listbox"))
      .getAllByRole("option")
      .map((o) => (o as HTMLOptionElement).value);
    expect(new Set(opciones)).toEqual(new Set(["a1", "a2", "a3"]));
    fireEvent.change(screen.getAllByRole("textbox")[0], { target: { value: "Soporte" } });
    const lista = screen.getByRole("listbox");
    for (const nombre of ["Agente Uno", "Agente Tres"]) {
      (within(lista).getByRole("option", { name: nombre }) as HTMLOptionElement).selected = true;
    }
    fireEvent.change(lista);
    fireEvent.click(screen.getByRole("button", { name: "Crear canal" }));
    await waitFor(() =>
      expect(acciones.crearCanal.mutateAsync).toHaveBeenCalledWith({ name: "Soporte", description: undefined, agent_ids: ["a1", "a3"] }),
    );
  });

  it("ofrece cargar más cuando hay más tareas de las mostradas", () => {
    mundo.pagina = {
      total: 120,
      items: Array.from({ length: 50 }, (_, i) => tarea({ id: `t${i}`, number: i + 1, title: `Tarea ${i + 1}` })),
    };
    pintar();
    fireEvent.click(screen.getByRole("button", { name: "Cargar más (50 de 120)" }));
    expect(mundo.limites[mundo.limites.length - 1]).toBe(100);
  });
});
