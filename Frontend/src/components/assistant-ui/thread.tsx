"use client";

import {
  ActionBarPrimitive,
  AuiIf,
  ComposerPrimitive,
  MessagePrimitive,
  SuggestionPrimitive,
  ThreadListItemPrimitive,
  ThreadListPrimitive,
  ThreadPrimitive,
  useAui,
  useAuiState,
} from "@assistant-ui/react";
import { MarkdownTextPrimitive } from "@assistant-ui/react-markdown";
import { ArrowDownIcon, ArrowUpIcon, CheckIcon, CopyIcon, MicIcon, PlusIcon, TrashIcon, XIcon } from "lucide-react";
import { Orb } from "orb-ui";
import { useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import remarkGfm from "remark-gfm";
import type { VoiceAdapter } from "@/lib/types";
import { isSpeechSupported, speak, speechtrans, stopSpeaking, toSpeakable } from "@/lib/voice";

// Everything on screen is an assistant-ui primitive; this file only arranges and styles them.

function MarkdownText() {
  return <MarkdownTextPrimitive remarkPlugins={[remarkGfm]} smooth={false} className="aui-md" />;
}

function UserMessage() {
  return (
    <MessagePrimitive.Root className="flex justify-end">
      <div className="max-w-[80%] whitespace-pre-wrap rounded-3xl bg-muted px-5 py-2.5 text-foreground">
        <MessagePrimitive.Parts />
      </div>
    </MessagePrimitive.Root>
  );
}

function AssistantMessage() {
  return (
    <MessagePrimitive.Root className="group">
      <div className="text-foreground">
        <MessagePrimitive.Parts components={{ Text: MarkdownText }} />
      </div>
      <ActionBarPrimitive.Root
        hideWhenRunning
        autohide="not-last"
        className="mt-2 flex gap-1 text-muted-foreground"
      >
        <ActionBarPrimitive.Copy className="rounded-md p-1.5 hover:bg-muted hover:text-foreground" aria-label="Copy">
          <AuiIf condition={(s) => s.message.isCopied}>
            <CheckIcon className="size-4" />
          </AuiIf>
          <AuiIf condition={(s) => !s.message.isCopied}>
            <CopyIcon className="size-4" />
          </AuiIf>
        </ActionBarPrimitive.Copy>
      </ActionBarPrimitive.Root>
    </MessagePrimitive.Root>
  );
}

function Thinking() {
  return (
    <div className="flex items-center gap-1.5 py-2" aria-label="Thinking">
      {[0, 1, 2].map((i) => (
        <span key={i} className="size-2 animate-pulse rounded-full bg-muted-foreground" style={{ animationDelay: `${i * 0.2}s` }} />
      ))}
    </div>
  );
}

function Suggestions({ wide }: { wide?: boolean }) {
  return (
    <div className={wide ? "grid w-full gap-2 sm:grid-cols-2" : "flex flex-wrap gap-2"}>
      <ThreadPrimitive.Suggestions>
        {() => (
          <SuggestionPrimitive.Trigger
            send
            className="flex flex-col items-start rounded-2xl border border-border px-4 py-3 text-left text-sm transition hover:bg-muted"
          >
            <span className="font-medium text-foreground">
              <SuggestionPrimitive.Title />
            </span>
            {wide && (
              <span className="text-muted-foreground">
                <SuggestionPrimitive.Description />
              </span>
            )}
          </SuggestionPrimitive.Trigger>
        )}
      </ThreadPrimitive.Suggestions>
    </div>
  );
}

function Composer() {
  const [voiceOn, setVoiceOn] = useState(false);
  return (
    <ComposerPrimitive.Root className="flex w-full items-end gap-2 rounded-3xl border border-border bg-background px-3 py-2 shadow-sm focus-within:ring-2 focus-within:ring-ring">
      <ComposerPrimitive.Input
        autoFocus
        rows={1}
        maxLength={4000}
        placeholder="Ask an IT or HR policy question…"
        className="max-h-40 flex-1 resize-none bg-transparent px-2 py-1.5 text-foreground outline-none placeholder:text-muted-foreground"
      />
      <button
        type="button"
        aria-label={voiceOn ? "Stop voice" : "Start voice"}
        aria-pressed={voiceOn}
        onClick={() => setVoiceOn((on) => !on)}
        className="grid size-9 shrink-0 place-items-center overflow-hidden rounded-full text-muted-foreground transition hover:bg-muted hover:text-foreground"
      >
        <MicIcon className="size-4" />
      </button>
      {voiceOn && <VoiceOverlay onClose={() => setVoiceOn(false)} />}
      <ComposerPrimitive.Send
        aria-label="Send"
        className="grid size-9 shrink-0 place-items-center rounded-full bg-foreground text-background transition hover:opacity-80 disabled:opacity-30"
      >
        <ArrowUpIcon className="size-4" />
      </ComposerPrimitive.Send>
    </ComposerPrimitive.Root>
  );
}

export function Thread() {
  return (
    <ThreadPrimitive.Root className="flex h-full min-w-0 flex-1 flex-col bg-background">
      <ThreadPrimitive.Viewport className="flex flex-1 flex-col overflow-y-auto px-4">
        <div className="mx-auto flex w-full max-w-2xl flex-1 flex-col">
          <AuiIf condition={(s) => s.thread.isEmpty}>
            <div className="flex flex-1 flex-col items-center justify-center gap-6 py-12 text-center">
              <div>
                <h1 className="text-2xl font-semibold text-foreground">IT &amp; HR Helpdesk</h1>
                <p className="mt-1 text-muted-foreground">Answers come from company policy, with sources.</p>
              </div>
              <Suggestions wide />
            </div>
          </AuiIf>

          <div className="flex flex-col gap-6 pt-8">
            <ThreadPrimitive.Messages>
              {({ message }) =>
                message.role === "user" ? (
                  <UserMessage />
                ) : message.status?.type === "running" ? (
                  <Thinking />
                ) : (
                  <AssistantMessage />
                )
              }
            </ThreadPrimitive.Messages>
          </div>

          <ThreadPrimitive.ViewportFooter className="sticky bottom-0 mt-auto flex flex-col items-center gap-3 bg-background pb-4 pt-4">
            <ThreadPrimitive.ScrollToBottom className="rounded-full border border-border bg-background p-2 text-muted-foreground shadow-sm hover:text-foreground disabled:invisible">
              <ArrowDownIcon className="size-4" />
            </ThreadPrimitive.ScrollToBottom>
            <AuiIf condition={(s) => !s.thread.isEmpty}>
              <Suggestions />
            </AuiIf>
            <Composer />
          </ThreadPrimitive.ViewportFooter>
        </div>
      </ThreadPrimitive.Viewport>
    </ThreadPrimitive.Root>
  );
}

function ThreadListItem() {
  return (
    <ThreadListItemPrimitive.Root className="group flex items-center rounded-lg hover:bg-muted data-[active]:bg-muted">
      <ThreadListItemPrimitive.Trigger className="min-w-0 flex-1 truncate px-3 py-2 text-left text-sm text-foreground">
        <ThreadListItemPrimitive.Title fallback="New chat" />
      </ThreadListItemPrimitive.Trigger>
      <ThreadListItemPrimitive.Delete
        aria-label="Delete chat"
        className="mr-1 rounded-md p-1.5 text-muted-foreground opacity-0 hover:text-foreground group-hover:opacity-100"
      >
        <TrashIcon className="size-3.5" />
      </ThreadListItemPrimitive.Delete>
    </ThreadListItemPrimitive.Root>
  );
}

export function ThreadList() {
  return (
    <ThreadListPrimitive.Root className="flex flex-col gap-1">
      <ThreadListPrimitive.New className="mb-2 flex items-center gap-2 rounded-lg border border-border px-3 py-2 text-sm font-medium text-foreground hover:bg-muted">
        <PlusIcon className="size-4" /> New chat
      </ThreadListPrimitive.New>
      <ThreadListPrimitive.Items>{() => <ThreadListItem />}</ThreadListPrimitive.Items>
    </ThreadListPrimitive.Root>
  );
}

function VoiceAgentStatus({ state, inputVolume, outputVolume }: VoiceAdapter) {
  return <Orb signal={{ state, inputVolume, outputVolume }} theme="circle" size={220} />;
}

type VoicePhase = VoiceAdapter["state"];

const PHASE_LABEL: Record<VoicePhase, string> = {
  idle: "",
  connecting: "Connecting…",
  listening: "Listening…",
  thinking: "Thinking…",
  speaking: "",
  error: "",
};

// Full-screen voice mode: frosted glass over the chat, orb in the centre, close at the bottom.
// Loop: listen → send the transcript as a chat message → wait for the reply → read it aloud → listen again.
// Messages go through the normal thread, so the proxy, guardrails, redaction and tickets all apply.
function VoiceOverlay({ onClose }: { onClose: () => void }) {
  const aui = useAui();
  const isRunning = useAuiState((s) => s.thread.isRunning);
  const lastMessage = useAuiState((s) => s.thread.messages.at(-1));

  const [phase, setPhaseState] = useState<VoicePhase>("connecting");
  const [caption, setCaption] = useState("");
  const [error, setError] = useState("");
  /** False while the reply's audio is still being prepared. */

  // Speech callbacks fire outside React's render cycle, so they read the phase from a ref.
  const phaseRef = useRef<VoicePhase>("connecting");
  const closedRef = useRef(false);
  const sawRunningRef = useRef(false);
  const recognitionRef = useRef<SpeechRecognition | null>(null);
  const listenRef = useRef<() => void>(() => {});
  // useAui() can return a new object on re-render; keep the latest without restarting the mic.
  const auiRef = useRef(aui);
  useEffect(() => {
    auiRef.current = aui;
  }, [aui]);

  useEffect(() => {
    const fail = (message: string) => {
      phaseRef.current = "error";
      setPhaseState("error");
      setError(message);
    };

    listenRef.current = () => {
      if (closedRef.current) return;
      if (!isSpeechSupported()) return fail("Voice isn't supported in this browser. Try Chrome, Edge or Safari.");
      phaseRef.current = "listening";
      setPhaseState("listening");
      setCaption("");
      // Events from an older recogniser (aborted on close or a dev remount) are ignored.
      const isCurrent = () => !closedRef.current && recognitionRef.current === rec;
      const rec = speechtrans({
        onInterim: (text) => {
          if (isCurrent()) setCaption(text);
        },
        onFinal: (text) => {
          if (!isCurrent()) return;
          setCaption(text);
          phaseRef.current = "thinking";
          setPhaseState("thinking");
          sawRunningRef.current = false;
          auiRef.current.thread().append(text);
        },
        onError: (code) => {
          if (!isCurrent()) return;
          if (code === "not-allowed" || code === "service-not-allowed") {
            fail("Microphone access is blocked. Allow it in your browser settings, then try again.");
          } else if (code === "audio-capture") {
            fail("No microphone was found.");
          } else if (code === "network") {
            fail("Speech recognition needs an internet connection.");
          }
        },
        // Silence ends recognition without a transcript: keep listening.
        onEnd: () => {
          if (isCurrent() && phaseRef.current === "listening") listenRef.current();
        },
      });
      recognitionRef.current = rec;
    };

    closedRef.current = false;
    // Start downloading the voice model while the user is still talking.
    listenRef.current();

    return () => {
      closedRef.current = true;
      recognitionRef.current?.abort();
      recognitionRef.current = null;
      stopSpeaking();
    };
  }, []);

  // When the reply arrives, read it aloud, then listen again.
  useEffect(() => {
    if (phaseRef.current !== "thinking") return;
    if (isRunning) {
      sawRunningRef.current = true;
      return;
    }
    if (!sawRunningRef.current || lastMessage?.role !== "assistant") return;

    const reply = toSpeakable(lastMessage.content.map((part) => (part.type === "text" ? part.text : "")).join(""));
    phaseRef.current = "speaking";
    setPhaseState("speaking");
    setCaption(reply);
    void speak(reply).then(() => {
      if (phaseRef.current === "speaking") listenRef.current();
    });
  }, [isRunning, lastMessage]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  // Tap the orb while it's talking to cut it off and speak instead.
  const interrupt = () => {
    if (phaseRef.current !== "speaking") return;
    stopSpeaking();
  };

  const status = phase === "error" ? error : PHASE_LABEL[phase];

  return createPortal(
    <div
      role="dialog"
      aria-modal="true"
      aria-label="Voice mode"
      className="voice-overlay fixed inset-0 z-50 flex flex-col items-center justify-center gap-10 bg-background/40 px-6 backdrop-blur-2xl backdrop-saturate-150"
    >
      <div className="relative grid place-items-center">
        <div className="absolute size-72 rounded-full bg-foreground/5 blur-3xl" aria-hidden />
        <button
          type="button"
          onClick={interrupt}
          aria-label={phase === "speaking" ? "Stop talking" : "Voice status"}
          className="relative grid size-64 place-items-center rounded-full border border-white/20 bg-white/10 shadow-2xl ring-1 ring-black/5 backdrop-blur-md dark:border-white/10 dark:bg-white/5"
        >
          <VoiceAgentStatus
            state={phase}
            inputVolume={phase === "listening" ? 0.5 : 0}
            outputVolume={phase === "speaking" ? 0.7 : 0}
          />
        </button>
      </div>

      <div className="flex min-h-16 max-w-xl flex-col items-center gap-2 text-center" aria-live="polite">
        {caption && phase !== "error" && (
          <p className="line-clamp-3 text-lg text-foreground">{caption}</p>
        )}
        {status && (
          <p className={phase === "error" ? "text-sm text-red-500" : "text-sm text-muted-foreground"}>{status}</p>
        )}
        {phase === "error" && (
          <button
            type="button"
            onClick={() => {
              setError("");
              listenRef.current();
            }}
            className="mt-1 rounded-full border border-white/20 bg-white/10 px-4 py-1.5 text-sm text-foreground backdrop-blur-md hover:bg-white/20"
          >
            Try again
          </button>
        )}
      </div>

      <button
        type="button"
        onClick={onClose}
        aria-label="End voice"
        className="absolute bottom-10 grid size-14 place-items-center rounded-full border border-white/20 bg-white/10 text-foreground shadow-lg backdrop-blur-md transition hover:bg-white/20 dark:border-white/10"
      >
        <XIcon className="size-5" />
      </button>
    </div>,
    document.body,
  );
}
