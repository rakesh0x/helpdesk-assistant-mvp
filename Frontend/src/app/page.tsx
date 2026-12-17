import { Thread, ThreadList } from "@/components/assistant-ui/thread";
import { HelpdeskRuntimeProvider } from "@/lib/helpdesk-runtime";

export default function Home() {
  return (
    <HelpdeskRuntimeProvider>
      <main className="flex h-dvh">
        <aside className="hidden w-64 shrink-0 overflow-y-auto border-r border-border p-3 md:block">
          <ThreadList />
        </aside>
        <Thread />
      </main>
    </HelpdeskRuntimeProvider>
  );
}
