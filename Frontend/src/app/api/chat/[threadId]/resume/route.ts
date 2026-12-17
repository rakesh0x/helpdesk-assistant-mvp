import { forward } from "@/lib/backend";

export async function POST(request: Request, ctx: RouteContext<"/api/chat/[threadId]/resume">) {
  const { threadId } = await ctx.params;
  console.log(threadId);
  const { decision } = await request.json();
  console.log(decision);
  return forward(`/chat/${encodeURIComponent(threadId)}/resume`, { decision });
}
