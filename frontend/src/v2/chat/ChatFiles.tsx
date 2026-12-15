import { useEffect, useRef, useState, type ReactNode } from "react";
import { useInfiniteQuery } from "@tanstack/react-query";
import { apiClient } from "../../api/client";
import { useI18n } from "../../lib/i18n";
import { v2toast } from "../toast";
import { Transcription } from "./ChatVoice";
import { download, extension, filesUrl, fileUrl, isAudio, isImage, loadMedia, nameOf, sizeOf,
  type Attachment, type Draft, type SharedFile } from "./media";

function Popup({ title, close, children }: { title: string; close: () => void; children: ReactNode }) {
  const es = useI18n().locale === "es";
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const node = ref.current!;
    node.showModal();
    return () => node.close();
  }, []);
  return <dialog ref={ref} className="chat-popup" aria-label={title}
    onClick={e => { if (e.target === e.currentTarget) close(); }}
    onCancel={e => { e.preventDefault(); e.stopPropagation(); close(); }}>
    <div>
      <div className="v2-card-header">
        <h3 className="v2-card-title">{title}</h3>
        <button type="button" className="v2-btn v2-btn-secondary" onClick={close}>{es ? "Cerrar" : "Close"}</button>
      </div>
      {children}
    </div>
  </dialog>;
}

function Media({ agent, file, mode }: { agent: string; file: Draft; mode: "thumbnail" | "image" | "audio" | "pdf" }) {
  const es = useI18n().locale === "es";
  const [url, setUrl] = useState("");
  const [failed, setFailed] = useState(false);
  const ref = useRef<HTMLSpanElement>(null);
  const local = file instanceof File;
  const id = local ? file : file.file_id;
  useEffect(() => {
    const ctrl = new AbortController();
    let src = "";
    let observer: IntersectionObserver | undefined;
    function load() {
      observer?.disconnect();
      loadMedia(agent, id, ctrl.signal, mode === "thumbnail" || mode === "pdf").then(blob => {
        if (ctrl.signal.aborted) return;
        src = URL.createObjectURL(blob);
        setUrl(src);
      }).catch(() => { if (!ctrl.signal.aborted) setFailed(true); });
    }
    if (!local && mode === "thumbnail" && typeof IntersectionObserver !== "undefined") {
      observer = new IntersectionObserver(items => { if (items.some(item => item.isIntersecting)) load(); });
      observer.observe(ref.current!);
    } else load();
    return () => {
      ctrl.abort();
      observer?.disconnect();
      if (src) URL.revokeObjectURL(src);
    };
  }, [agent, id, local, mode]);
  return <span ref={ref} className={`chat-${mode}`}>
    {failed ? (es ? "Vista no disponible" : "Preview unavailable") :
      !url ? "…" : mode === "audio" ?
        <audio controls autoPlay={!local} preload="metadata" aria-label={nameOf(file)} src={url} onError={() => setFailed(true)} /> :
        <img src={url} alt={mode === "thumbnail" ? "" : nameOf(file)} onError={() => setFailed(true)} />}
  </span>;
}

function DocumentText({ agent, file }: { agent: string; file: Attachment }) {
  const es = useI18n().locale === "es";
  const [value, setValue] = useState<string>();
  const url = fileUrl(agent, file);
  useEffect(() => {
    const ctrl = new AbortController();
    apiClient.get<string>(url + "/preview", { responseType: "text", signal: ctrl.signal })
      .then(({ data }) => setValue(data)).catch(() => { if (!ctrl.signal.aborted) setValue(""); });
    return () => ctrl.abort();
  }, [url]);
  return <div className="chat-text">
    {value == null ? "…" : value ? <>
      <small>{es ? "Vista previa de texto · Puede ser parcial" : "Text preview · May be partial"}</small>
      <pre>{value}</pre>
    </> : (es ? "No hay vista de texto disponible." : "No text preview available.")}
  </div>;
}

type CardProps = {
  agent: string;
  file: Draft;
  stt: boolean;
  insert?: (text: string) => void;
  children?: ReactNode;
};

export function FileCard({ agent, file, stt, insert, children }: CardProps) {
  const es = useI18n().locale === "es";
  const [open, setOpen] = useState(false);
  const [audio, setAudio] = useState(file instanceof File);
  const name = nameOf(file);
  const image = isImage(file);
  const ext = extension(name);
  const local = file instanceof File;
  const document = !local && /\.(pdf|docx|xlsx|pptx|txt|log|csv|json|md|xml|eml)$/i.test(name);
  const save = !local && <button type="button" className="v2-btn v2-btn-ghost" onClick={() =>
    download(agent, file).catch(() => v2toast.error(es ? "Archivo no disponible." : "File unavailable."))}>
    {es ? "Descargar" : "Download"}
  </button>;
  return <div className="chat-file">
    {image && <button type="button" className="chat-picture" aria-label={`${es ? "Ampliar" : "Enlarge"} ${name}`}
      onClick={() => setOpen(true)}><Media agent={agent} file={file} mode="thumbnail" /></button>}
    <div className="chat-filename"><strong>{name}</strong><small>{sizeOf(file)}</small></div>
    {isAudio(file) && audio && <Media agent={agent} file={file} mode="audio" />}
    <div className="chat-file-actions">
      {isAudio(file) && !audio && <button className="v2-btn v2-btn-secondary" type="button"
        onClick={() => setAudio(true)}>{es ? "Reproducir" : "Play audio"}</button>}
      {stt && <Transcription agent={agent} file={file} insert={insert} />}
      {document && <button type="button" className="v2-btn v2-btn-secondary"
        onClick={() => setOpen(true)}>{es ? "Vista previa" : "Preview"}</button>}
      {save}
      {children}
    </div>
    {open && <Popup title={name} close={() => setOpen(false)}>
      {image && <Media agent={agent} file={file} mode="image" />}
      {document && ext === ".pdf" && <Media agent={agent} file={file} mode="pdf" />}
      {document && <DocumentText agent={agent} file={file} />}
      {save}
    </Popup>}
  </div>;
}

export function Gallery({ agent, user, stt, reuse, remove, close }: {
  agent: string; user: string; stt: boolean;
  reuse?: (file: Attachment) => void;
  remove?: (file: Attachment) => Promise<void>;
  close: () => void;
}) {
  const es = useI18n().locale === "es";
  const [search, setSearch] = useState("");
  const query = useInfiniteQuery({
    queryKey: ["chat-gallery", agent, user],
    initialPageParam: 0,
    queryFn: async ({ pageParam, signal }) => (await apiClient.get<{ files: SharedFile[]; next: number | null }>(
      filesUrl(agent), { params: { offset: pageParam }, signal }
    )).data,
    getNextPageParam: page => page.next,
    gcTime: 0,
    retry: false,
  });
  const seen = new Set<string>();
  const files = (query.data?.pages.flatMap(page => page.files) ?? []).filter(file =>
    !seen.has(file.file_id) && seen.add(file.file_id) && file.filename.toLowerCase().includes(search.trim().toLowerCase()));
  return <Popup title={es ? "Archivos de la conversación" : "Conversation files"} close={close}>
    <div className="chat-gallery">
      <input type="search" className="v2-input" value={search} onChange={e => setSearch(e.target.value)}
        aria-label={es ? "Buscar archivos" : "Search files"} placeholder={es ? "Buscar por nombre…" : "Search by name…"} />
      {query.isPending ? "…" : query.isError ?
        <button className="v2-btn" onClick={() => void query.refetch()}>{es ? "Reintentar" : "Retry"}</button> :
        !files.length && <p>{es ? "Sin archivos en esta selección." : "No matching files."}</p>}
      <div className="chat-files">
        {files.map(file => <article key={file.file_id}>
          <small>{file.sent ? (es ? "Enviado" : "Sent") : (es ? "Recibido" : "Received")} · {new Date(file.date).toLocaleString()}</small>
          <FileCard file={file} agent={agent} stt={stt}>
            {reuse && <button className="v2-btn v2-btn-secondary" onClick={() => reuse(file)}>{es ? "Reutilizar" : "Reuse"}</button>}
            {remove && <button className="v2-btn v2-btn-ghost" onClick={() => void remove(file)}>{es ? "Eliminar" : "Delete"}</button>}
          </FileCard>
        </article>)}
      </div>
      {query.hasNextPage && <button className="v2-btn v2-btn-secondary" disabled={query.isFetchingNextPage}
        onClick={() => void query.fetchNextPage()}>{es ? "Cargar anteriores" : "Load older files"}</button>}
    </div>
  </Popup>;
}
