import { useEffect, useRef, useState } from "react";
import { synthesizeText, transcribeAudio } from "../../api/voice";
import { useI18n } from "../../lib/i18n";
import { v2toast } from "../toast";
import { isAudio, loadBlob, MB, type Draft } from "./media";

export function Recorder({ disabled, add, busy }: {
  disabled: boolean;
  add: (file: File) => void;
  busy: (value: boolean) => void;
}) {
  const es = useI18n().locale === "es";
  const [elapsed, setElapsed] = useState<number>();
  const recording = useRef<MediaRecorder | null>(null);
  const generation = useRef(0);
  const supported = window.isSecureContext && !!navigator.mediaDevices?.getUserMedia && typeof MediaRecorder !== "undefined";

  function release() {
    generation.current++;
    const active = recording.current;
    recording.current = null;
    if (active) {
      active.onstop = null;
      if (active.state !== "inactive") active.stop();
      active.stream.getTracks().forEach(t => t.stop());
    }
  }
  useEffect(() => release, []);
  const capturing = elapsed !== undefined && elapsed >= 0;
  useEffect(() => {
    if (!capturing) return;
    const timer = setInterval(() => setElapsed(n => n == null ? n : n + 1), 1000);
    return () => clearInterval(timer);
  }, [capturing]);
  function finish() {
    release();
    busy(false);
    setElapsed(undefined);
  }
  async function start() {
    const id = ++generation.current;
    setElapsed(-1);
    busy(true);
    let stream: MediaStream | undefined;
    try {
      stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      if (generation.current !== id) {
        stream.getTracks().forEach(t => t.stop());
        return;
      }
      const type = ["audio/webm;codecs=opus", "audio/mp4", "audio/ogg;codecs=opus"].find(t => MediaRecorder.isTypeSupported(t));
      const active = new MediaRecorder(stream, type ? { mimeType: type } : undefined);
      recording.current = active;
      const parts: Blob[] = [];
      let bytes = 0;
      active.ondataavailable = event => {
        parts.push(event.data);
        bytes += event.data.size;
        if (bytes >= 24 * MB && active.state === "recording") active.stop();
      };
      active.onerror = () => {
        finish();
        v2toast.error(es ? "Error de grabación." : "Recording failed.");
      };
      active.onstop = () => {
        if (generation.current !== id) return;
        const mime = active.mimeType || type || "audio/webm";
        const ext = mime.includes("mp4") ? "m4a" : mime.includes("ogg") ? "ogg" : "webm";
        finish();
        if (bytes < 100) v2toast.error(es ? "Grabación vacía." : "Empty recording.");
        else add(new File(parts, `${es ? "Nota" : "Voice"}-${Date.now()}.${ext}`, { type: mime }));
      };
      active.start(1000);
      setElapsed(0);
    } catch {
      stream?.getTracks().forEach(t => t.stop());
      if (generation.current !== id) return;
      finish();
      v2toast.error(es ? "Comprueba el permiso del micrófono." : "Check microphone permission.");
    }
  }
  if (!supported) return null;
  if (elapsed == null) return <button type="button" className="v2-btn v2-btn-ghost" disabled={disabled}
    onClick={start}>{es ? "Grabar audio" : "Record audio"}</button>;
  return <>
    {capturing ? <button type="button" className="v2-btn v2-btn-secondary" onClick={() => recording.current?.stop()}>
      <span className="chat-rec" />{es ? "Detener" : "Stop"} · {Math.floor(elapsed / 60)}:{String(elapsed % 60).padStart(2, "0")}
    </button> : <span role="status">{es ? "Solicitando micrófono…" : "Requesting microphone…"}</span>}
    <button type="button" className="v2-btn v2-btn-ghost" onClick={finish}>{es ? "Descartar" : "Discard"}</button>
  </>;
}

export function Transcription({ file, agent, insert }: { file: Draft; agent: string; insert?: (text: string) => void }) {
  const es = useI18n().locale === "es";
  const [loading, setLoading] = useState(false);
  const [text, setText] = useState("");
  if (!isAudio(file)) return null;
  async function transcribe() {
    setLoading(true);
    try {
      const blob = await loadBlob(agent, file);
      const result = await transcribeAudio(blob, agent);
      if (result.text.trim()) setText(result.text.trim());
      else v2toast.info(es ? "No se detectó voz." : "No speech detected.");
    } catch {
      v2toast.error(es ? "No se pudo transcribir el audio." : "Could not transcribe the audio.");
    } finally {
      setLoading(false);
    }
  }
  if ((file.size ?? 0) > 25 * MB) return <small>{es ? "Transcripción: máximo 25 MB" : "Transcription: 25 MB limit"}</small>;
  return text ? <details open>
    <summary>{es ? "Transcripción" : "Transcript"}</summary>
    <p>{text}</p>
    {insert && <button type="button" className="v2-btn v2-btn-secondary" onClick={() => insert(text)}>
      {es ? "Insertar en el mensaje" : "Insert in message"}
    </button>}
  </details> : <button type="button" className="v2-btn v2-btn-ghost" onClick={transcribe} disabled={loading}>
    {loading ? (es ? "Transcribiendo…" : "Transcribing…") : (es ? "Transcribir" : "Transcribe")}
  </button>;
}

export function ReadAloud({ agent, text, close }: { agent: string; text: string; close: () => void }) {
  const es = useI18n().locale === "es";
  const [part, setPart] = useState(0);
  const [url, setUrl] = useState("");
  const parts = text.replace(/!\[.*?\]\(.*?\)/g, "").replace(/\[(.*?)\]\(.*?\)/g, "$1")
    .replace(/[*`#]/g, "").match(/[\s\S]{1,1850}(?:\s|$)|[\s\S]{1,1850}/gu) ?? [];
  const segment = parts[part];
  useEffect(() => {
    const ctrl = new AbortController();
    let src = "";
    setUrl("");
    synthesizeText(segment, undefined, agent, ctrl.signal).then(blob => {
      if (!ctrl.signal.aborted) {
        src = URL.createObjectURL(blob);
        setUrl(src);
      }
    }).catch(() => {
      if (!ctrl.signal.aborted) {
        v2toast.error(es ? "No se pudo generar la voz." : "Could not generate speech.");
        close();
      }
    });
    return () => {
      ctrl.abort();
      if (src) URL.revokeObjectURL(src);
    };
  }, [agent, segment, part, es, close]);
  return <div className="chat-voice">
    {url ? <audio autoPlay controls src={url} onEnded={() => {
      if (part + 1 < parts.length) setPart(part + 1);
    }} /> : <span role="status">{es ? "Generando voz…" : "Generating speech…"}</span>}
    {parts.length > 1 && <small>{part + 1}/{parts.length}</small>}
    <button type="button" className="v2-btn v2-btn-ghost" onClick={close}>{es ? "Cerrar" : "Close"}</button>
  </div>;
}
