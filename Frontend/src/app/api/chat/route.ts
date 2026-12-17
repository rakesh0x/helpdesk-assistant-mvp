import { forward } from "@/lib/backend";

export async function POST(request: Request) {
  const { message, thread_id } = await request.json();
  console.log(message, thread_id);
  return forward("/chat", { message, thread_id });
}
