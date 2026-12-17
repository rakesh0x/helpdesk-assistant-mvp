/**
 * Server-side calls to the FastAPI backend. The API key lives only on the Next.js server
 * (HELPDESK_API_KEY), so the browser needs no sign-in and never sees the key.
 */
const BACKEND_URL = process.env.BACKEND_URL ?? "http://localhost:8000";

export async function forward(path: string, body: unknown): Promise<Response> {
  const key = process.env.HELPDESK_API_KEY;
  console.log(key);
  if (!key) {
    return Response.json(
      { detail: "The assistant isn't configured: set HELPDESK_API_KEY in Frontend/.env.local." },
      { status: 500 },
    );
  }
  try {
    const res = await fetch(`${BACKEND_URL}${path}`, {
      method: "POST",
      headers: { "Content-Type": "application/json", Authorization: `Bearer ${key}` },
      body: JSON.stringify(body),
      cache: "no-store",
    });
    const text = await res.text();
    return new Response(text, { status: res.status, headers: { "Content-Type": "application/json" } });
  } catch {
    return Response.json({ detail: "Can't reach the helpdesk backend. Is it running?" }, { status: 502 });
  }
}
