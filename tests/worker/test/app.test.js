import assert from "node:assert/strict";
import { test } from "node:test";
import { createTestHarness } from "wrangler";

test("it answers on Cloudflare's runtime, with its database", async () => {
  const server = createTestHarness({ workers: [{ configPath: "./wrangler.jsonc" }] });
  await server.listen();
  await server.getWorker().applyD1Migrations("DB");
  assert.equal((await server.fetch("/healthz")).status, 200);
  assert.deepEqual(await (await server.fetch("/things")).json(), []);
  await server.close();
});
