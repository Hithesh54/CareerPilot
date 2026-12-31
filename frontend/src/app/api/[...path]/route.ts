import type { NextRequest } from "next/server";

/** Fixed on purpose: requests can never choose where they are sent. */
const API = "http://127.0.0.1:8000";
const ID = "[1-9]\\d{0,9}";
const MAX_BODY = 100_000;

const ALLOWED: Record<string, RegExp> = {
  GET: new RegExp(`^(health|metrics|jobs|discovered|jobs/${ID}|applications/${ID}|applications/${ID}/documents/(resume|cover_letter))$`),
  POST: new RegExp(`^(jobs/${ID}/generate|discovered/${ID}/(dismiss|restore|approve))$`),
  PATCH: new RegExp(`^applications/${ID}$`),
};

const refuse = (status: number, detail: string) => Response.json({ detail }, { status });

async function forward(request: NextRequest, context: RouteContext<"/api/[...path]">) {
  const { method } = request;
  const host = request.headers.get("host") ?? "";
  if (!/^(127\.0\.0\.1|localhost)(:\d+)?$/.test(host)) return refuse(400, "Unknown host");
  if (method !== "GET" && request.headers.get("origin") !== `http://${host}`) {
    return refuse(403, "Changes must come from the dashboard");
  }
  const path = (await context.params).path.join("/");
  if (!ALLOWED[method]?.test(path)) return refuse(404, "Not found");

  let body: string | undefined;
  if (method !== "GET") {
    body = await request.text();
    if (body.length > MAX_BODY) return refuse(413, "That is too long");
  }
  let reply: Response;
  try {
    reply = await fetch(`${API}/${path}${request.nextUrl.search}`, {
      method,
      body: body || undefined,
      headers: { "X-CareerPilot": "1", ...(body ? { "Content-Type": "application/json" } : {}) },
      cache: "no-store",
      redirect: "error",
    });
  } catch {
    return refuse(502, "The CareerPilot API isn’t running. Start it with scripts/dashboard.sh");
  }
  const headers = new Headers({ "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff" });
  for (const name of ["content-type", "content-disposition", "content-length"]) {
    const value = reply.headers.get(name);
    if (value) headers.set(name, value);
  }
  return new Response(reply.body, { status: reply.status, headers });
}

export { forward as GET, forward as PATCH, forward as POST };
