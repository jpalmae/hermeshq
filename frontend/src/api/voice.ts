import { apiClient } from "./client";

export interface VoiceConfig {
  engine: string | null;
  stt: boolean;
  tts: boolean;
  voices: string[];
  default_voice: string | null;
}

export async function getVoiceConfig(agentId?: string): Promise<VoiceConfig> {
  const { data } = await apiClient.get("/voice/config", { params: { agent_id: agentId } });
  return data;
}

export async function transcribeAudio(blob: Blob, agentId?: string): Promise<{ text: string; language: string }> {
  const formData = new FormData();
  formData.append("file", blob, blob.type.startsWith("audio/mp4") ? "audio.mp4" : "audio.webm");
  const { data } = await apiClient.post("/voice/stt", formData, {
    params: { agent_id: agentId },
    headers: { "Content-Type": "multipart/form-data" },
    timeout: 120_000, // 2 min — first request loads Whisper model
  });
  return data;
}

export async function synthesizeText(text: string, voice?: string, agentId?: string, signal?: AbortSignal): Promise<Blob> {
  const { data } = await apiClient.post(
    "/voice/tts",
    { text, voice },
    { responseType: "blob", params: { agent_id: agentId }, timeout: 90_000, signal },
  );
  return data;
}
