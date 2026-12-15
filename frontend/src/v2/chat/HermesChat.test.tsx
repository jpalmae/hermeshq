import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { I18nProvider } from "../../lib/i18n";
import type { Agent, Task } from "../../types/api";
import { HermesChat } from "./HermesChat";

const api = vi.hoisted(() => ({ post: vi.fn(), delete: vi.fn(), get: vi.fn() }));
vi.mock("../../api/client", () => ({ apiClient: api }));
vi.mock("../../api/voice", () => ({ getVoiceConfig: async () => ({ stt: false, tts: false }) }));

const id = "501dcd6f-f941-44c1-b8fa-18388d94300a";
const file = { file_id: id, path: `uploads/${id}.csv`, media_type: "text/csv", filename: "datos.csv", size: 18 };
const task = { id: "job", status: "completed", prompt: "Genera", response: `Listo\nMEDIA: ${file.path}`,
  metadata: { response_attachments: [file] } } as unknown as Task;

function mount(tasks: Task[] = [], status = "running") {
  const send = vi.fn().mockResolvedValue({});
  const start = vi.fn().mockResolvedValue({});
  const agent = { id: "a1", name: "Mesa", status, runtime_type: "hermes" } as Agent;
  const view = render(<QueryClientProvider client={new QueryClient()}>
    <MemoryRouter><I18nProvider locale="es">
      <HermesChat agent={agent} user="u1" tasks={tasks} start={start} send={send} busy={false} />
    </I18nProvider></MemoryRouter>
  </QueryClientProvider>);
  return {
    send, start,
    input: view.container.querySelector("input[type=file]")!,
    form: within(view.container.querySelector("form")!),
    submit: () => fireEvent.submit(view.container.querySelector("form")!),
  };
}

describe("Conversación multimedia de Hermes", () => {
  beforeEach(() => vi.resetAllMocks());

  it("permite adjuntos sin texto y evita reenviar dos veces durante la carga", async () => {
    const { send, start, input, submit } = mount([], "stopped");
    api.post.mockResolvedValueOnce({ data: file });
    fireEvent.change(input, { target: { files: [new File(["dato"], "datos.csv")] } });
    submit();
    submit();
    await waitFor(() => expect(send).toHaveBeenCalledWith(expect.stringContaining("resume"), [file]));
    expect(api.post).toHaveBeenCalledTimes(1);
    expect(start).toHaveBeenCalledOnce();
    expect(send).toHaveBeenCalledOnce();
    expect(screen.queryByText("datos.csv")).toBeNull();
  });

  it("descarta una carga parcial, conserva el borrador y permite quitar solo el archivo fallido", async () => {
    const { input, form, send, submit } = mount();
    api.post.mockResolvedValueOnce({ data: file }).mockRejectedValueOnce(new Error("Network"));
    api.delete.mockResolvedValue({});
    fireEvent.change(input, { target: { files: [new File(["uno"], "datos.csv"), new File(["dos"], "dos.txt")] } });
    fireEvent.change(form.getByRole("textbox"), { target: { value: "Compara" } });
    submit();
    await waitFor(() => expect(api.delete).toHaveBeenCalledWith(`/agents/a1/attachments/${id}`));
    expect(send).not.toHaveBeenCalled();
    expect(form.getByRole("textbox")).toHaveValue("Compara");
    fireEvent.click(form.getByLabelText("Quitar dos.txt"));
    expect(form.queryByText("dos.txt")).toBeNull();
    expect(form.getByText("datos.csv")).toBeTruthy();
  });

  it("reutiliza un resultado sin subirlo de nuevo y oculta el marcador interno", async () => {
    const { submit, send } = mount([task]);
    expect(screen.getByText("Listo")).toBeTruthy();
    expect(screen.queryByText(/MEDIA:/)).toBeNull();
    fireEvent.click(screen.getByText("Reutilizar"));
    submit();
    await waitFor(() => expect(send).toHaveBeenCalledWith(expect.any(String), [file]));
    expect(api.post).not.toHaveBeenCalled();
  });

  it("recupera adjuntos al reintentar sin incluir archivos eliminados", async () => {
    const removed = { ...file, deleted: true, file_id: "101dcd6f-f941-44c1-b8fa-18388d94300a", filename: "otro.csv" };
    const { form, send, submit } = mount([{ ...task, status: "failed", response: "", metadata: { attachments: [file, removed] } }]);
    fireEvent.click(screen.getByText(/Reintentar/));
    expect(form.getByText("datos.csv")).toBeTruthy();
    expect(form.queryByText("otro.csv")).toBeNull();
    submit();
    await waitFor(() => expect(send).toHaveBeenCalledWith("Genera", [file]));
  });
});
