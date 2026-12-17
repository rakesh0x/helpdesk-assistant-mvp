"use client";

import { useCallback, useEffect, useState } from "react";

import { newId, readJSON, writeJSON } from "./storage";
import type { Thread, Turn } from "./types";

const STORAGE_KEY = "helpdesk.threads";
const MAX_THREADS = 50;

function titleFrom(text: string): string {
  const clean = text.replace(/\[REDACTED_[A-Z_]+\]/g, "…").replace(/\s+/g, " ").trim();
  return clean.length > 60 ? `${clean.slice(0, 57)}…` : clean || "New chat";
}

/** Conversations kept in this browser (the backend keeps its own state per thread id). */
export function useThreadStore() {
  const [threads, setThreads] = useState<Thread[]>([]);
  const [activeId, setActiveId] = useState<string | null>(null);

  useEffect(() => {
    // Browser storage can only be read after hydration.
    // eslint-disable-next-line react-hooks/set-state-in-effect
    setThreads(readJSON<Thread[]>(STORAGE_KEY, []).filter((t) => t.turns.length > 0));
  }, []);

  const update = useCallback((fn: (prev: Thread[]) => Thread[]) => {
    setThreads((prev) => {
      const next = fn(prev);
      writeJSON(
        STORAGE_KEY,
        next.filter((t) => t.turns.length > 0).slice(0, MAX_THREADS),
      );
      return next;
    });
  }, []);

  const createThread = useCallback(
    (title: string): string => {
      const id = newId();
      const now = Date.now();
      update((prev) => [{ id, title, turns: [], createdAt: now, updatedAt: now }, ...prev]);
      setActiveId(id);
      return id;
    },
    [update],
  );

  const appendTurn = useCallback(
    (threadId: string, turn: Turn) => {
      update((prev) =>
        prev
          .map((t) => (t.id === threadId ? { ...t, turns: [...t.turns, turn], updatedAt: Date.now() } : t))
          .sort((a, b) => b.updatedAt - a.updatedAt),
      );
    },
    [update],
  );

  const retitle = useCallback(
    (threadId: string, text: string) => {
      update((prev) => prev.map((t) => (t.id === threadId ? { ...t, title: titleFrom(text) } : t)));
    },
    [update],
  );

  const deleteThread = useCallback(
    (threadId: string) => {
      update((prev) => prev.filter((t) => t.id !== threadId));
      setActiveId((cur) => (cur === threadId ? null : cur));
    },
    [update],
  );

  const active = threads.find((t) => t.id === activeId) ?? null;
  return { threads, active, activeId, setActiveId, createThread, appendTurn, retitle, deleteThread };
}
