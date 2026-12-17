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
} from "@assistant-ui/react";
import { MarkdownTextPrimitive } from "@assistant-ui/react-markdown";
import { ArrowDownIcon, ArrowUpIcon, CheckIcon, CopyIcon, PlusIcon, TrashIcon } from "lucide-react";
import remarkGfm from "remark-gfm";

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
  return (
    <ComposerPrimitive.Root className="flex w-full items-end gap-2 rounded-3xl border border-border bg-background px-3 py-2 shadow-sm focus-within:ring-2 focus-within:ring-ring">
      <ComposerPrimitive.Input
        autoFocus
        rows={1}
        maxLength={4000}
        placeholder="Ask an IT or HR policy question…"
        className="max-h-40 flex-1 resize-none bg-transparent px-2 py-1.5 text-foreground outline-none placeholder:text-muted-foreground"
      />
      <ComposerPrimitive.Send
        aria-label="Send"
        className="grid size-9 place-items-center rounded-full bg-foreground text-background transition hover:opacity-80 disabled:opacity-30"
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
