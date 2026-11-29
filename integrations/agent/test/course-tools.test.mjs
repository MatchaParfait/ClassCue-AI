import test from "node:test";
import assert from "node:assert/strict";
import { courseTools, legacyCourseTools, callCourseTool } from "../course-tools.mjs";

test("course tools are independent from bound discussion metadata", () => {
  assert.deepEqual(courseTools.map(t => t.name), ["list_courses", "list_videos", "search_library",
    "get_semantic_status", "start_semantic_prepare", "start_semantic_setup", "start_semantic_index",
    "read_transcript", "open_video", "plan_setup", "start_setup", "start_transcription", "start_processing_sequence", "preview_batch",
    "start_batch_processing", "retry_batch", "resume_batch", "get_job", "cancel_job",
    "list_slides", "read_slide", "read_video_frame", "read_analysis", "list_jobs", "get_processing_status"]);
  for (const tool of courseTools) {
    assert.equal(tool.inputSchema.additionalProperties, false);
    assert.equal(tool.annotations.openWorldHint,
      ["start_batch_processing", "retry_batch", "resume_batch",
        "start_semantic_prepare", "start_semantic_setup", "start_setup"].includes(tool.name));
    if (["read_slide", "read_video_frame"].includes(tool.name))
      assert.equal(tool.outputSchema, undefined);
    else assert.equal(tool.outputSchema.type, "object");
  }
  assert.equal(courseTools.find(t => t.name === "start_transcription").annotations.readOnlyHint, false);
  assert.equal(courseTools.find(t => t.name === "plan_setup").annotations.readOnlyHint, true);
  const setup = courseTools.find(t => t.name === "start_setup");
  assert.equal(setup.annotations.idempotentHint, true);
  assert.deepEqual(setup.inputSchema.required, ["plan_id", "request_id"]);
  for (const name of ["start_semantic_prepare", "start_semantic_setup"]) {
    const semantic = courseTools.find(t => t.name === name);
    assert.equal(semantic.annotations.readOnlyHint, false);
    assert.equal(semantic.annotations.idempotentHint, true);
    assert.deepEqual(semantic.inputSchema.required, ["request_id"]);
    assert.deepEqual(semantic.inputSchema.properties.device.enum, ["cpu", "cuda"]);
    assert.equal(semantic.inputSchema.properties.device.default, undefined);
  }
  assert.deepEqual(courseTools.find(t => t.name === "start_semantic_setup").inputSchema.anyOf,
    [{ required: ["course_id"] }, { required: ["video_id"] }]);
  const unified = courseTools.find(t => t.name === "search_library");
  assert.equal(unified.annotations.readOnlyHint, true);
  assert.deepEqual(unified.outputSchema.properties.match_type.enum,
    ["literal_passage", "phonetic_passage", "semantic_passage", "hybrid_passage"]);
  assert.deepEqual(unified.inputSchema.properties.phonetic_mode.enum, ["auto", "off", "always"]);
  assert.equal(unified.inputSchema.properties.phonetic_mode.default, "auto");
  assert.ok(unified.outputSchema.required.includes("phonetic_index_pending"));
  const searchEvidence = unified.outputSchema.properties.items.items.properties.evidence.items;
  assert.equal(searchEvidence.properties.phonetic_matches.maxItems, 8);
  assert.equal(searchEvidence.properties.phonetic_matches.items.properties.requires_verification.const, true);
  assert.deepEqual(unified.inputSchema.properties.sources.default,
    ["catalog", "bookmarks", "subtitles", "analysis"]);
  assert.equal(unified.outputSchema.properties.items.items.properties.evidence.maxItems, 6);
  assert.deepEqual(legacyCourseTools.map(tool => tool.name), ["search_bookmarks", "search_subtitles"]);
  const bookmarks = legacyCourseTools.find(t => t.name === "search_bookmarks");
  assert.equal(bookmarks.annotations.readOnlyHint, true);
  assert.deepEqual(bookmarks.inputSchema.required, []);
  assert.equal(bookmarks.outputSchema.properties.evidence_type.const, "user_bookmark");
  assert.deepEqual(bookmarks.outputSchema.properties.items.items.properties.position_seconds.type,
    ["number", "null"]);
});

test("misconfigured local application is rejected before launch", async () => {
  await assert.rejects(callCourseTool("list_courses", {}), /本机连接路径无效/);
  await assert.rejects(callCourseTool("list_courses", {}, { project_root: "relative", python: process.execPath }),
    /本机连接路径无效/);
});

test("bulk reads advertise full transcript and multi-video analysis with matching output capacity", () => {
  const transcript = courseTools.find(t => t.name === "read_transcript");
  assert.deepEqual(transcript.inputSchema.required, ["video_id"]);
  assert.equal(transcript.inputSchema.properties.limit.default, 10000);
  assert.equal(transcript.outputSchema.properties.items.maxItems, 10000);
  assert.equal(transcript.inputSchema.properties.format.default, "compact");
  assert.equal(transcript.inputSchema.properties.max_chars.default, 32000);
  assert.equal(transcript.outputSchema.oneOf[0].properties.items.items.maxItems, 3);
  const analysis = courseTools.find(t => t.name === "read_analysis");
  assert.deepEqual(analysis.inputSchema.oneOf,
    ["video_id", "video_ids", "course_id"].map(name => ({ required: [name] })));
  assert.equal(analysis.inputSchema.properties.limit.default, 1000);
  assert.equal(analysis.outputSchema.properties.items.maxItems, 1000);
  assert.deepEqual(analysis.outputSchema.properties.video_id.type, ["integer", "null"]);
  assert.ok(analysis.outputSchema.properties.items.items.required.includes("video_id"));
});
