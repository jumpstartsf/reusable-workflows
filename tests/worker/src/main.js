export default {
  async fetch(request, env) {
    if (new URL(request.url).pathname === "/healthz") return new Response("ok");
    return Response.json((await env.DB.prepare("SELECT id FROM things LIMIT 10").all()).results);
  },
};
