import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";
import { Link } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { apiClient } from "../../api/client";
import { getVoiceConfig } from "../../api/voice";
import { MarkdownText } from "../../components/MarkdownText";
import { useI18n } from "../../lib/i18n";
import type { Agent, Task } from "../../types/api";
import { v2toast, extractErrorMessage } from "../toast";
import { FileCard, Gallery } from "./ChatFiles";
import { ReadAloud, Recorder } from "./ChatVoice";
import { accepted, extension, fileUrl, isAudio, maxFiles, MB, messageText, nameOf, taskFiles, upload,
  type Attachment, type Draft } from "./media";
import "./chat.css";

type Props = {
  agent: Agent;
  user: string;
  tasks: Task[];
  busy: boolean;
  retry?: () => void;
  start: () => Promise<unknown>;
  send: (prompt: string, attachments: Attachment[]) => Promise<unknown>;
};

export function HermesChat({ agent, user, tasks, busy, retry, start, send }: Props) {
  const { t, locale } = useI18n();
  const es = locale === "es";
  const name = agent.friendly_name || agent.name;
  const id = agent.id;
  const cache = useQueryClient();
  const voice = useQuery({ queryKey: ["voice-config", id, user], queryFn: () => getVoiceConfig(id), retry: false });
  const stt = !!voice.data?.stt;
  const [drafts, setDrafts] = useState<Draft[]>([]);
  const [prompt, setPrompt] = useState("");
  const [gallery, setGallery] = useState(false);
  const [dragging, setDragging] = useState(false);
  const [recording, setRecording] = useState(false);
  const [reading, setReading] = useState("");
  const [deleted, setDeleted] = useState(new Set<string>());
  const [sending, setSending] = useState(false);
  const [progress, setProgress] = useState("");
  const uploadController = useRef<AbortController | null>(null);
  const input = useRef<HTMLInputElement>(null);
  const text = useRef<HTMLTextAreaElement>(null);
  const feed = useRef<HTMLDivElement>(null);
  const bottom = useRef(true);
  const disabled = busy || sending || agent.is_archived;
  const closeVoice = useCallback(() => setReading(""), []);
  const last = tasks.at(-1);
  useEffect(() => {
    const node = feed.current;
    if (node && bottom.current) node.scrollTop = node.scrollHeight;
  }, [last?.id, last?.response, last?.status, tasks.length]);
  useEffect(() => () => uploadController.current?.abort(), []);

  function add(items: Draft[]) {
    if (disabled) return;
    const next = [...drafts];
    for (const file of items) {
      if (next.length >= maxFiles) {
        v2toast.error(es ? "Máximo 20 archivos por mensaje." : "Up to 20 files per message.");
        break;
      }
      if (file instanceof File) {
        if (!file.size || file.size > 100 * MB || !accepted.includes(extension(file.name))) {
          v2toast.error(`${file.name}: ${es ? "formato no admitido, archivo vacío o mayor a 100 MB." : "unsupported type, empty file or over 100 MB."}`);
          continue;
        }
        if (next.some(f => f instanceof File && f.name === file.name && f.lastModified === file.lastModified && f.size === file.size)) continue;
      } else if (next.some(f => !(f instanceof File) && f.file_id === file.file_id)) continue;
      next.push(file);
    }
    setDrafts(next);
  }

  async function remove(file: Attachment) {
    if (!window.confirm(es ? `¿Eliminar ${file.filename} de todos los mensajes que lo usan?` : `Delete ${file.filename} from all messages using it?`)) return;
    try {
      await apiClient.delete(fileUrl(id, file));
      setDeleted(prev => new Set(prev).add(file.file_id));
      setDrafts(prev => prev.filter(f => f instanceof File || f.file_id !== file.file_id));
      await cache.invalidateQueries({ queryKey: ["chat-gallery", id, user] });
    } catch (error) {
      v2toast.error(extractErrorMessage(error, t("v2.deleteFailed")));
    }
  }

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (disabled || recording || uploadController.current || (!prompt.trim() && !drafts.length)) return;
    const ctrl = new AbortController();
    uploadController.current = ctrl;
    setSending(true);
    const uploaded: Attachment[] = [];
    const attachments: Attachment[] = [];
    let creating = false;
    try {
      if (agent.status !== "running") await start();
      for (const [index, file] of drafts.entries()) {
        ctrl.signal.throwIfAborted();
        if (file instanceof File) {
          const data = await upload(id, file, ctrl.signal, percent =>
            setProgress(`${index + 1}/${drafts.length} · ${file.name} · ${percent}%`));
          uploaded.push(data);
          attachments.push(data);
        } else attachments.push(file);
      }
      ctrl.signal.throwIfAborted();
      const fallback = drafts.some(isAudio)
        ? (es ? "Escucha mi audio y responde teniendo en cuenta los adjuntos." : "Listen to my audio and respond using the attachments.")
        : (es ? "Analiza y resume los archivos adjuntos." : "Analyze and summarize the attached files.");
      setProgress("");
      creating = true;
      bottom.current = true;
      await send(prompt.trim() || fallback, attachments);
      setPrompt("");
      setDrafts([]);
      closeVoice();
    } catch (error) {
      const definiteFailure = !creating || (typeof error === "object" && error && "response" in error &&
        Number((error.response as { status?: number })?.status) < 500);
      if (definiteFailure) await Promise.allSettled(uploaded.map(f => apiClient.delete(fileUrl(id, f))));
      else setDrafts(attachments);
      if (!ctrl.signal.aborted) v2toast.error(extractErrorMessage(error, t("v2.sendFailed")));
    } finally {
      uploadController.current = null;
      setProgress("");
      setSending(false);
    }
  }

  function cards(files: Attachment[]) {
    if (!files.length) return null;
    return <div className="chat-files">{files.map(file => file.deleted || deleted.has(file.file_id)
      ? <small key={file.file_id}>{es ? "Archivo eliminado" : "Deleted file"} · {file.filename}</small>
      : <FileCard key={file.file_id} file={file} agent={id} stt={stt}>
        {!agent.is_archived && <button type="button" className="v2-btn v2-btn-ghost" disabled={disabled || recording}
          onClick={() => { add([file]); text.current?.focus(); }}>{es ? "Reutilizar" : "Reuse"}</button>}
      </FileCard>)}</div>;
  }

  return <section className="v2-card hermes-chat" data-dragging={dragging}
    onPlayCapture={event => {
      event.currentTarget.querySelectorAll("audio").forEach(player => {
        if (player !== event.target && !player.paused) player.pause();
      });
    }}
    onDragOver={e => { if (e.dataTransfer.types.includes("Files")) { e.preventDefault(); setDragging(!disabled && !recording); } }}
    onDragLeave={e => { if (!e.currentTarget.contains(e.relatedTarget as Node | null)) setDragging(false); }}
    onDrop={e => {
      e.preventDefault();
      setDragging(false);
      if (!recording) add(Array.from(e.dataTransfer.files));
    }}>
    <div className="v2-card-header">
      <h2 className="v2-card-title">{t("v2.conversation")}</h2>
      <button className="v2-btn v2-btn-secondary" onClick={() => setGallery(true)}>
        {es ? "Archivos compartidos" : "Shared files"}
      </button>
    </div>
    {gallery && <Gallery agent={id} user={user} stt={stt} close={() => setGallery(false)}
      reuse={disabled || recording ? undefined : f => { add([f]); setGallery(false); }}
      remove={disabled || recording ? undefined : remove} />}
    <div className="v2-chat" ref={feed} onScroll={e => {
      const node = e.currentTarget;
      bottom.current = node.scrollHeight - node.scrollTop - node.clientHeight < 80;
    }}>
      {retry && <button className="v2-btn" onClick={retry}>{t("v2.retry")}</button>}
      {!retry && !tasks.length && <div className="v2-empty">
        <p className="v2-empty-title">{t("v2.sendFirstMessage")} {name}</p>
        <p className="v2-empty-text">{es ? "Arrastra documentos, pega imágenes o graba una nota de voz." :
          "Drop documents, paste images or record a voice note."}</p>
      </div>}
      {tasks.flatMap(task => {
        const files = taskFiles(task, true);
        const generated = taskFiles(task, false);
        const body = messageText(task);
        const failed = task.status === "failed" || task.status === "cancelled";
        const label = task.metadata?.resultado_incompleto ? (es ? "Parcial" : "Partial") : task.status;
        const status = task.status === "running" ? t("v2.runningLoading") : task.status === "queued" ? t("v2.queued") : "";
        return [
          <div key={task.id + "-u"} className="v2-chat-msg" data-role="user">
            <div className="chat-request">{task.prompt}</div>{cards(files)}
            <div className="v2-chat-meta"><span>{new Date(task.queued_at).toLocaleString()}</span>
              <Link to={`/v2/tasks?task=${task.id}`}>{label} ↗</Link></div>
          </div>,
          (body || failed || status || generated.length > 0) && <div key={task.id + "-a"} className="v2-chat-msg" data-role={failed ? "system" : "assistant"}>
            {body && <MarkdownText>{body}</MarkdownText>}
            {task.error_message || (!body && status)}
            {cards(generated)}
            {failed && <button className="v2-btn v2-btn-ghost" disabled={disabled || recording} onClick={() => {
              setPrompt(task.prompt);
              setDrafts(files.filter(f => !f.deleted && !deleted.has(f.file_id)));
              text.current?.focus();
            }}>{t("v2.retry")} ↻</button>}
            {body && !failed && !status && voice.data?.tts && (reading === task.id ?
              <ReadAloud agent={id} text={body} close={closeVoice} /> :
              <button className="v2-btn v2-btn-ghost" onClick={() => setReading(task.id)}>
                {es ? "Escuchar respuesta" : "Listen to reply"}
              </button>)}
            {!failed && <div className="v2-chat-meta">
              <span>{task.completed_at && new Date(task.completed_at).toLocaleString()}</span><span>{label}</span>
            </div>}
          </div>,
        ];
      })}
    </div>
    <form onSubmit={submit} className="chat-editor" onPaste={e => {
      if (e.clipboardData.files.length) {
        e.preventDefault();
        if (!recording) add(Array.from(e.clipboardData.files));
      }
    }}>
      {drafts.length > 0 && <div className="chat-files chat-drafts">{drafts.map(file =>
        <FileCard key={file instanceof File ? `${file.name}-${file.size}-${file.lastModified}` : file.file_id}
          file={file} agent={id} stt={stt} insert={disabled ? undefined : value => setPrompt(p => [p, value].filter(Boolean).join("\n"))}>
          <button type="button" disabled={disabled || recording} className="v2-btn v2-btn-ghost"
            aria-label={`${es ? "Quitar" : "Remove"} ${nameOf(file)}`} onClick={() => setDrafts(drafts.filter(f => f !== file))}>
            {es ? "Quitar" : "Remove"}
          </button>
        </FileCard>)}</div>}
      {progress && <div className="chat-progress" role="status">{progress}
        <button type="button" className="v2-btn v2-btn-ghost" onClick={() => uploadController.current?.abort()}>{es ? "Cancelar" : "Cancel"}</button>
      </div>}
      {voice.data && !stt && drafts.some(isAudio) && <p className="chat-hint">
        {es ? "Para transcribir, activa la voz en las integraciones del agente." :
          "To transcribe, enable voice in the agent’s integrations."}
      </p>}
      <textarea ref={text} className="v2-input" rows={2} maxLength={64000} disabled={disabled}
        aria-label={t("v2.messageNamePlaceholder", { name })} placeholder={t("v2.messageNamePlaceholder", { name })}
        value={prompt} onChange={e => setPrompt(e.target.value)} onKeyDown={e => {
          if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing && !matchMedia("(pointer: coarse)").matches) {
            e.preventDefault();
            e.currentTarget.form?.requestSubmit();
          }
        }} />
      <div className="chat-tools">
        <input type="file" multiple accept={accepted.join(",")} hidden ref={input} onChange={e => {
          add(Array.from(e.target.files ?? []));
          e.target.value = "";
        }} />
        {!recording && <button className="v2-btn v2-btn-secondary" type="button" disabled={disabled}
          onClick={() => input.current?.click()}>{es ? "Adjuntar" : "Attach"}</button>}
        <Recorder disabled={disabled || drafts.length >= maxFiles} add={file => add([file])} busy={active => {
          if (active) {
            closeVoice();
            feed.current?.closest("section")?.querySelectorAll("audio").forEach(player => player.pause());
          }
          setRecording(active);
        }} />
        <button className="v2-btn v2-btn-primary" type="submit" disabled={disabled || recording || (!prompt.trim() && !drafts.length)}>
          {sending ? (es ? "Enviando…" : "Sending…") : agent.status === "running" ? t("v2.send") :
            (es ? "Iniciar y enviar" : "Start and send")}
        </button>
      </div>
    </form>
  </section>;
}
