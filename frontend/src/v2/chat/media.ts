import { apiClient } from "../../api/client";
import type { Task } from "../../types/api";

export type Attachment = {
  file_id: string;
  filename: string;
  media_type: string;
  path: string;
  size?: number;
  deleted?: boolean;
};
export type SharedFile = Attachment & { sent: boolean; date: string; task_id: string };
export type Draft = File | Attachment;
export const accepted = "jpg jpeg png gif webp bmp svg mp3 aac ogg wav m4a flac opus mp4 webm mov avi mkv pdf doc docx xls xlsx ppt pptx txt log csv json md xml html zip eml".split(" ").map(ext => `.${ext}`);
export const MB = 1024 ** 2;
export const maxFiles = 20;
export const nameOf = (file: Draft) => file instanceof File ? file.name : file.filename;
export const extension = (name: string) => name.slice(name.lastIndexOf(".")).toLowerCase();
export const isImage = (file: Draft) => /\.(png|jpe?g|gif|bmp|webp)$/i.test(nameOf(file));
export const isAudio = (file: Draft) => (file instanceof File ? file.type : file.media_type)?.startsWith("audio/") ||
  /\.(mp3|aac|ogg|wav|m4a|flac|opus)$/i.test(nameOf(file));

export function sizeOf(file: Draft) {
  if (file.size == null) return "";
  return file.size >= MB ? `${(file.size / MB).toFixed(1)} MB` : `${Math.ceil(file.size / 1024)} KB`;
}

export function taskFiles(task: Task, sent: boolean): Attachment[] {
  const raw = sent ? task.metadata?.attachments : task.metadata?.response_attachments;
  if (!Array.isArray(raw)) return [];
  return raw.flatMap(file => {
    const id = file?.file_id || /^uploads\/([a-f0-9-]{36})\./i.exec(file?.path ?? "")?.[1];
    if (!id || !/^[a-f0-9-]{36}$/i.test(id)) return [];
    const filename = String(file.filename || file.path?.split("/").pop() || id);
    return [{ ...file, filename, file_id: id, path: file.path || `uploads/${id}${extension(filename)}` }];
  });
}

export function messageText(task: Task) {
  const ids = new Set(taskFiles(task, false).map(f => f.file_id));
  return (task.response || "").replace(/^[ \t]*MEDIA:[ \t]*uploads\/([\da-f-]{36})\.\w+[ \t]*$/gim,
    (line, id) => ids.has(id) ? "" : line).trim();
}

export const filesUrl = (agent: string) => `/agents/${agent}/attachments`;
export const fileUrl = (agent: string, file: Attachment) => `${filesUrl(agent)}/${encodeURIComponent(file.file_id)}`;

export async function loadMedia(agent: string, id: string | File, signal?: AbortSignal, thumbnail = false): Promise<Blob> {
  if (id instanceof File) return id;
  const { data } = await apiClient.get<Blob>(`${filesUrl(agent)}/${encodeURIComponent(id)}` + (thumbnail ? "/preview?thumbnail=true" : ""), {
    responseType: "blob", signal, timeout: 120000,
  });
  return data;
}

export function loadBlob(agent: string, file: Draft) {
  return loadMedia(agent, file instanceof File ? file : file.file_id);
}

export async function download(agent: string, file: Attachment) {
  const blob = await loadBlob(agent, file);
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = file.filename;
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 30000);
}

export async function upload(agent: string, file: File, signal: AbortSignal, progress: (percent: number) => void) {
  const body = new FormData();
  body.append("file", file);
  const { data } = await apiClient.post<Attachment>(filesUrl(agent), body, {
    signal, timeout: 300000,
    onUploadProgress: ({ loaded, total }) => progress(Math.floor(loaded / (total || file.size) * 100)),
  });
  return data;
}
