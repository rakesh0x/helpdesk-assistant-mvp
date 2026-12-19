import { forward } from "@/lib/backend";

export async function POST(request: Request, ctx: RouteContext<"/api/chat/[threadId]/resume">) {
  const { threadId } = await ctx.params;
  const { decision } = await request.json();
  return forward(`/chat/${encodeURIComponent(threadId)}/resume`, { decision });
}
