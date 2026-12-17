"use client";

import {
  AssistantRuntimeProvider,
  useExternalStoreRuntime,
  type AppendMessage,
  type ThreadMessageLike,
  type ThreadSuggestion,
} from "@assistant-ui/react";
import { useCallback, useMemo, useState, type ReactNode } from "react";

import { api } from "./api";
import { newId } from "./storage";
import { useThreadStore } from "./threads";
import type { ChatResponse, Citation, Turn } from "./types";

/**
 * assistant-ui ExternalStoreRuntime over the helpdesk backend.
 *
 * Every backend response becomes one plain assistant message (markdown text), so the
 * chat needs nothing beyond assistant-ui's own components: citations stay as [n]
 * markers with a numbered "Sources" list, PII alerts are a quote block, and a ticket
 * offer is answered by replying "yes" or "no" (or tapping the suggestion).
 */

const WELCOME_SUGGESTIONS: ThreadSuggestion[] = [
  { title: "Fix a VPN error", label: "How do I fix VPN error GP-1001?", prompt: "How do I fix VPN error GP-1001?" },
  {
    title: "Laptop limit & request",
    label: "My L3 laptop limit and how to request one",
    prompt: "What's my L3 laptop limit and how do I request a new laptop?",
  },
  { title: "Expense refunds", label: "Refund period for expense claims", prompt: "What is the refund period for expense claims?" },
  { title: "Password rules", label: "What are the password rules?", prompt: "What are the password rules?" },
];

const OFFER_SUGGESTIONS: ThreadSuggestion[] = [
  { title: "Yes, raise a ticket", prompt: "yes" },
  { title: "No thanks", prompt: "no" },
];

const NO_SUGGESTIONS: ThreadSuggestion[] = [];

const YES = /^(y|yes|yeah|yep|sure|ok|okay|please|raise( it| a ticket)?|yes,? raise a ticket)[.!]*$/i;
const NO = /^(n|no|nope|no thanks|no,? thanks|skip|don'?t)[.!]*$/i;

function sourceLine(c: Citation): string {
  if (c.type === "policy_table") {
    return `${c.ref}. Policy table: ${c.category} / ${c.attribute}${c.source ? ` (${c.source})` : ""}`;
  }
  const where = [c.section, c.page ? `page ${c.page}` : null].filter(Boolean).join(", ");
  return `${c.ref}. ${c.file_name}${where ? `: ${where}` : ""}`;
}

/** The whole backend response as one markdown message. */
function toMarkdown(r: ChatResponse): string {
  const blocks: string[] = [];
  for (const alert of r.alerts) blocks.push(`> **Sensitive information removed.** ${alert}`);

  if (r.status === "awaiting_ticket_decision" && r.interrupt) {
    if (r.answer) blocks.push(r.answer);
    blocks.push(`${r.interrupt.message}\n\nReply **yes** to raise a ticket or **no** to skip.`);
  } else {
    blocks.push(r.answer || r.reply || "No answer.");
  }

  if (r.citations.length) blocks.push(`**Sources**\n\n${r.citations.map(sourceLine).join("\n")}`);
  return blocks.join("\n\n");
}

function convertTurn(turn: Turn): ThreadMessageLike {
  if (turn.role === "user") {
    return { id: turn.id, role: "user", content: [{ type: "text", text: turn.text }], createdAt: new Date(turn.createdAt) };
  }
  const text = turn.response ? toMarkdown(turn.response) : `**Something went wrong.** ${turn.error ?? ""}`;
  return {
    id: turn.id,
    role: "assistant",
    content: [{ type: "text", text }],
    createdAt: new Date(turn.createdAt),
    status: { type: "complete", reason: "stop" },
  };
}

export function HelpdeskRuntimeProvider({ children }: { children: ReactNode }) {
  const store = useThreadStore();
  const { threads, active, activeId, setActiveId, createThread, appendTurn, retitle, deleteThread } = store;
  /** The message in flight. Only in memory: it may contain secrets until the server redacts it. */
  const [pending, setPending] = useState<{ threadId: string; text: string; createdAt: number } | null>(null);

  const lastResponse = useMemo(() => {
    const turns = active?.turns ?? [];
    for (let i = turns.length - 1; i >= 0; i--) {
      const t = turns[i];
      if (t.role === "assistant") return t.response;
    }
    return undefined;
  }, [active]);
  const offerPending = lastResponse?.status === "awaiting_ticket_decision";

  const send = useCallback(
    async (text: string) => {
      const threadId = activeId ?? createThread("New chat");
      const createdAt = Date.now();
      setPending({ threadId, text, createdAt });
      const decision = offerPending ? (YES.test(text) ? "yes" : NO.test(text) ? "no" : null) : null;
      try {
        const res = decision ? await api.resume(threadId, decision) : await api.chat(text, threadId);
        // Store only the server-redacted text (`message`); a yes/no reply has nothing to redact.
        const shown = decision ? text : (res.message ?? text);
        if (!threads.find((t) => t.id === threadId)?.turns.length) retitle(threadId, shown);
        appendTurn(threadId, { id: newId(), role: "user", text: shown, redacted: res.alerts.length > 0, createdAt });
        appendTurn(threadId, { id: newId(), role: "assistant", response: res, createdAt: Date.now() });
      } catch (err) {
        // The raw text is not stored: show a placeholder instead of what was typed.
        appendTurn(threadId, { id: newId(), role: "user", text: "(message not sent)", createdAt });
        appendTurn(threadId, { id: newId(), role: "assistant", error: (err as Error).message, createdAt: Date.now() });
      } finally {
        setPending(null);
      }
    },
    [activeId, createThread, offerPending, threads, retitle, appendTurn],
  );

  const onNew = useCallback(
    async (message: AppendMessage) => {
      const text = message.content
        .map((p) => (p.type === "text" ? p.text : ""))
        .join("\n")
        .trim();
      if (text) await send(text);
    },
    [send],
  );

  const messages = useMemo<Turn[]>(() => {
    const turns = active?.turns ?? [];
    if (pending && pending.threadId === activeId) {
      return [...turns, { id: `pending-${pending.createdAt}`, role: "user", text: pending.text, createdAt: pending.createdAt }];
    }
    return turns;
  }, [active, pending, activeId]);

  const threadData = useMemo(
    () => threads.filter((t) => t.turns.length > 0).map((t) => ({ id: t.id, status: "regular" as const, title: t.title })),
    [threads],
  );

  const suggestions = messages.length === 0 ? WELCOME_SUGGESTIONS : offerPending && !pending ? OFFER_SUGGESTIONS : NO_SUGGESTIONS;

  const runtime = useExternalStoreRuntime<Turn>({
    messages,
    isRunning: !!pending,
    convertMessage: convertTurn,
    onNew,
    suggestions,
    adapters: {
      threadList: {
        threadId: activeId ?? undefined,
        threads: threadData,
        onSwitchToThread: (id) => setActiveId(id),
        onSwitchToNewThread: () => setActiveId(null),
        onDelete: (id) => deleteThread(id),
      },
    },
  });

  return <AssistantRuntimeProvider runtime={runtime}>{children}</AssistantRuntimeProvider>;
}
