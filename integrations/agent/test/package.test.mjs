import test from "node:test";
import assert from "node:assert/strict";
import { fileURLToPath } from "node:url";
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StdioClientTransport } from "@modelcontextprotocol/sdk/client/stdio.js";

test("standalone connections expose only the selected tools", async () => {
  for (const scope of ["--clips", "--courses"]) {
    const transport = new StdioClientTransport({
      command: process.execPath,
      args: [fileURLToPath(new URL("../server.bundle.mjs", import.meta.url)), scope, process.execPath],
      stderr: "ignore",
    });
    const client = new Client({ name: "synthetic-standalone-test", version: "1" });
    try {
      await client.connect(transport);
      const names = (await client.listTools()).tools.map(tool => tool.name);
      assert.equal(client.getServerCapabilities().resources, undefined);
      if (scope === "--clips") {
        assert.deepEqual(names, ["read_clip"]);
        assert.equal((await client.callTool({ name: "list_videos", arguments: {} })).isError, true);
      } else {
        assert.ok(names.includes("read_transcript") && names.includes("start_batch_processing"));
        assert.ok(!names.includes("start_transcription") && !names.includes("start_processing_sequence"));
        assert.ok(names.includes("plan_setup") && names.includes("start_setup"));
        assert.ok(!names.includes("read_clip") && !names.includes("read_discussion_context"));
        assert.equal((await client.callTool({ name: "read_clip", arguments: {} })).isError, true);
      }
    } finally {
      await client.close();
    }
  }
});
