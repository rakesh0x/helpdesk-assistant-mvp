import type { ChatResponse } from "./types";

/** Browser → Next.js route handlers (src/app/api), which add the API key and call the backend. */
async function post<T>(path: string, body: unknown): Promise<T> {
  let res: Response;
  try {
    res = await fetch(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  } catch {
    throw new Error("Can't reach the assistant. Check your connection.");
  }
  if (!res.ok) {
    let detail: unknown;
    try {
      detail = (await res.json()).detail;
    } catch {
      /* non-JSON error */
    }
    if (typeof detail === "string") throw new Error(detail);
    if (Array.isArray(detail) && detail[0]?.msg) throw new Error(detail[0].msg);
    if (res.status === 401) throw new Error("The backend rejected HELPDESK_API_KEY.");
    if (res.status === 503) throw new Error("The assistant is temporarily unavailable.");
    throw new Error(`Request failed (${res.status}).`);
  }
  return (await res.json()) as T;
}

export const api = {
  chat: (message: string, threadId: string) => post<ChatResponse>("/api/chat", { message, thread_id: threadId }),
  resume: (threadId: string, decision: "yes" | "no") =>
    post<ChatResponse>(`/api/chat/${encodeURIComponent(threadId)}/resume`, { decision }),
};
