# Helpdesk chat (assistant-ui)

A single chat screen for the FastAPI helpdesk in `../Backend`, built only from
[assistant-ui](https://github.com/assistant-ui/assistant-ui) components. There's no sign-in and no other pages.

## Run

```bash
# backend (from ../Backend)
.venv/bin/uvicorn main:app --port 8000 --reload

# frontend
npm install
cp .env.example .env.local   # set HELPDESK_API_KEY to a key from the backend's USER_API_KEYS
npm run dev                  # http://localhost:3000
```

## How it fits together

- `src/app/page.tsx`: the conversation list and the thread.
- `src/components/assistant-ui/thread.tsx`: assistant-ui primitives (`ThreadPrimitive`, `MessagePrimitive`,
  `ComposerPrimitive`, `ActionBarPrimitive`, `SuggestionPrimitive`, `ThreadListPrimitive`), plus `MarkdownTextPrimitive`.
- `src/lib/helpdesk-runtime.tsx`: an assistant-ui `ExternalStoreRuntime`. Each backend response becomes one markdown
  message: the answer with `[n]` citations, a numbered **Sources** list, and PII alerts as a quote block.
  A ticket offer is answered by replying **yes** or **no**, or by tapping the suggestion.
- `src/app/api/chat/*`: server routes that add `HELPDESK_API_KEY` and forward to the backend, so the browser
  never sees a key.
- Chats are kept in this browser's localStorage, holding only the server-redacted text.
