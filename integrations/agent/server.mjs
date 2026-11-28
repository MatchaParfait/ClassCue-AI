import { Server } from "@modelcontextprotocol/sdk/server/index.js";
import { StdioServerTransport } from "@modelcontextprotocol/sdk/server/stdio.js";
import { CallToolRequestSchema, ListToolsRequestSchema } from "@modelcontextprotocol/sdk/types.js";
import { isAbsolute } from "node:path";
import { fileURLToPath } from "node:url";
import { courseTools, legacyCourseTools, callCourseTool } from "./course-tools.mjs";

const [mode, python] = process.argv.slice(2);
if (!['--clips', '--courses'].includes(mode) || !python || !isAbsolute(python)) {
  throw new Error("请传入 --clips 或 --courses，并提供 ClassCue 的 Python 完整路径。");
}
const application = { python, project_root: fileURLToPath(new URL("../../", import.meta.url)) };
const server = new Server({ name: mode === "--clips" ? "classcue-clips" : "classcue", version: "0.14.0" },
  { capabilities: { tools: {} } });
const clipTool = {
  name: "read_clip",
  description: "按 ClassCue 剪贴指令的 clip_id 读取片段。首次只传 ID，先返回已选 PPT 与出现时间，再返回教师字幕。next_cursor 不为空时原样传回续读。缺少前提时，使用 start_ms 和 end_ms 在授权范围内补读字幕；续读补读须保留相同范围。",
  inputSchema: {
    type: "object", required: ["clip_id"], additionalProperties: false,
    properties: {
      clip_id: { type: "string", pattern: "^clip_[a-f0-9]{32}$" },
      start_ms: { type: "integer", minimum: 0, maximum: Number.MAX_SAFE_INTEGER },
      end_ms: { type: "integer", minimum: 1, maximum: Number.MAX_SAFE_INTEGER },
      cursor: { type: "string", maxLength: 95 },
    },
  },
  annotations: { readOnlyHint: true, destructiveHint: false, openWorldHint: false },
};
server.setRequestHandler(ListToolsRequestSchema, async () => ({
  tools: mode === "--clips" ? [clipTool] : courseTools,
}));
server.setRequestHandler(CallToolRequestSchema, async request => {
  try {
    const { name, arguments: args = {} } = request.params;
    if (mode === "--clips") {
      if (name !== clipTool.name) throw new Error("此连接只读取 ClassCue 已分享的片段。");
      const result = await callCourseTool(name, args, application);
      // Keep image blocks in content. Some hosts prefer structuredContent and drop images.
      return { content: [{ type: "text", text: JSON.stringify(result.header) }, ...result.content] };
    }
    if (![...courseTools, ...legacyCourseTools].some(tool => tool.name === name)) {
      throw new Error("此连接没有请求的课程工具。");
    }
    const result = await callCourseTool(name, args, application);
    if (["read_slide", "read_video_frame"].includes(name)) {
      const { data, ...image } = result.image;
      return { content: [{ type: "text", text: JSON.stringify({ ...result, image }) },
        { type: "image", mimeType: image.mime_type, data }] };
    }
    return { content: [{ type: "text", text: JSON.stringify(result) }], structuredContent: result };
  } catch (error) {
    return { content: [{ type: "text", text: error.message }], isError: true };
  }
});
await server.connect(new StdioServerTransport());
