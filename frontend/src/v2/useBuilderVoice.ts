import { useCallback, useEffect, useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { getVoiceConfig, synthesizeText, transcribeAudio } from "../api/voice";

export function useBuilderVoice(es: boolean, onText: (text: string) => void) {
  const { data: config } = useQuery({ queryKey: ["voice-config"], queryFn: () => getVoiceConfig() });
  const [status, setStatus] = useState<"idle" | "asking" | "recording" | "transcribing">("idle");
  const [error, setError] = useState("");
  const [readAloud, setReadAloud] = useState(false);
  const recorder = useRef<MediaRecorder | null>(null);
  const player = useRef<HTMLAudioElement | null>(null);
  const version = useRef(0);
  const supported = window.isSecureContext && !!navigator.mediaDevices?.getUserMedia && typeof MediaRecorder !== "undefined";

  const stopPlayback = useCallback(() => {
    const audio = player.current;
    if (!audio) return;
    audio.pause();
    URL.revokeObjectURL(audio.src);
    player.current = null;
  }, []);

  const release = useCallback(() => {
    version.current++;
    stopPlayback();
    const active = recorder.current;
    if (active) {
      active.onstop = null;
      if (active.state !== "inactive") active.stop();
      active.stream.getTracks().forEach(track => track.stop());
      recorder.current = null;
    }
  }, [stopPlayback]);

  useEffect(() => release, [release]);

  function reset() {
    release();
    setError("");
    setStatus("idle");
  }

  async function speak(text: string) {
    if (!readAloud || !config?.tts) return;
    stopPlayback();
    const id = ++version.current;
    try {
      const blob = await synthesizeText(text.slice(0, 2000), config.default_voice ?? undefined);
      if (version.current !== id) return;
      const audio = new Audio(URL.createObjectURL(blob));
      player.current = audio;
      audio.onended = () => { if (version.current === id) stopPlayback(); };
      await audio.play();
    } catch {
      if (version.current !== id) return;
      stopPlayback();
      setError(es ? "No se pudo reproducir la respuesta." : "Could not play the response.");
    }
  }

  async function record() {
    if (status === "recording") {
      setStatus("transcribing");
      recorder.current?.stop();
      return;
    }
    if (status !== "idle") return;
    reset();
    setStatus("asking");
    const id = version.current;
    let stream: MediaStream | undefined;
    try {
      stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      if (id !== version.current) {
        stream.getTracks().forEach(track => track.stop());
        return;
      }
      const mimeType = ["audio/webm;codecs=opus", "audio/webm", "audio/mp4"].find(type => MediaRecorder.isTypeSupported(type));
      const active = new MediaRecorder(stream, mimeType ? { mimeType } : undefined);
      recorder.current = active;
      const chunks: Blob[] = [];
      active.ondataavailable = event => chunks.push(event.data);
      active.onstop = async () => {
        active.stream.getTracks().forEach(track => track.stop());
        recorder.current = null;
        if (id !== version.current) return;
        setStatus("transcribing");
        try {
          const blob = new Blob(chunks, { type: active.mimeType || "audio/webm" });
          const { text } = await transcribeAudio(blob);
          if (id !== version.current) return;
          if (!text.trim()) setError(es ? "No se detectó voz." : "No speech detected.");
          else onText(text.trim());
        } catch {
          if (id === version.current) setError(es ? "Falló la transcripción. Puedes escribir el pedido." : "Transcription failed. You can type the request.");
        } finally {
          if (id === version.current) setStatus("idle");
        }
      };
      active.start();
      setStatus("recording");
    } catch {
      stream?.getTracks().forEach(track => track.stop());
      if (id !== version.current) return;
      setStatus("idle");
      setError(es ? "Comprueba el permiso del micrófono." : "Check microphone permission.");
    }
  }

  function togglePlayback() {
    reset();
    setReadAloud(!readAloud);
  }

  return { config, status, error, supported, readAloud, togglePlayback, record, reset, speak };
}
