import { isAbsolute, join } from "node:path";
import { spawn } from "node:child_process";

const string = { type: "string", maxLength: 120 };
const id = { type: "integer", minimum: 1, maximum: Number.MAX_SAFE_INTEGER };
const seconds = { type: "number", minimum: 0 };
const pagination = { limit: { type: "integer", minimum: 1, maximum: 50, default: 20 },
  offset: { type: "integer", minimum: 0, default: 0 } };
const librarySearchPageSize = 60;
const course = { course_id: { type: "string", maxLength: 100,
  description: "list_courses 返回的课程 ID；省略则为全库。" } };
const resultSchema = { type: "object", properties: { library_id: { type: "string" } },
  required: ["library_id"], additionalProperties: true };
const playbackOutput = { play_url_scope: { enum: ["preferred", "temporary"],
  description: "preferred 使用本机 8765 回放入口，适合长期笔记。temporary 是当前服务的临时地址。" } };
const playbackTools = new Set(["list_videos", "search_library", "search_bookmarks", "search_subtitles",
  "read_analysis", "read_transcript", "open_video"]);
const coverage = { type: "object", properties: {
  video_count: { type: "integer", minimum: 0 }, with_subtitles: { type: "integer", minimum: 0 }, missing_subtitles: { type: "integer", minimum: 0 },
}, required: ["video_count", "with_subtitles", "missing_subtitles"] };
const nullableOffset = { type: ["integer", "null"], minimum: 0 };
function pageSchema(properties, required, extra = {}, extraRequired = [], maxItems = 50) {
  return { ...resultSchema, properties: { ...resultSchema.properties,
    total: { type: "integer", minimum: 0 }, items: { type: "array", maxItems,
      items: { type: "object", properties, required } },
    has_more: { type: "boolean" }, next_offset: nullableOffset, ...extra,
  }, required: ["library_id", "total", "items", "has_more", "next_offset", ...extraRequired] };
}
const timeRange = { type: "object", properties: { start_seconds: seconds, end_seconds: seconds },
  required: ["start_seconds", "end_seconds"] };
const transcriptItem = { segment_id: id, start_seconds: seconds, end_seconds: seconds, text: { type: "string" } };
const searchSources = ["catalog", "bookmarks", "subtitles", "analysis"];
const searchTerm = { type: "string", minLength: 1, maxLength: 120 };
const nullableSeconds = { type: ["number", "null"], minimum: 0 };
const searchMatchType = { enum: ["literal", "phonetic", "mixed", "semantic"] };
const phoneticModes = ["auto", "off", "always"];
const phoneticMatch = { type: "object", properties: {
  query_term: searchTerm, source_text: { type: "string" },
  start_char: { type: "integer", minimum: 0 }, end_char: { type: "integer", minimum: 1 },
  syllables: { type: "string" }, requires_verification: { const: true },
}, required: ["query_term", "source_text", "start_char", "end_char", "syllables", "requires_verification"] };
const searchEvidence = { type: "object", properties: {
  source: { enum: searchSources },
  evidence_type: { enum: ["video_metadata", "user_bookmark", "asr_transcript", "manual_marker", "saved_analysis"] },
  record_id: id, text: { type: "string" }, text_truncated: { type: "boolean" },
  matched_terms: { type: "array", items: { type: "string" } },
  literal_matched_terms: { type: "array", items: { type: "string" } },
  match_type: searchMatchType,
  phonetic_matches: { type: "array", maxItems: 8, items: phoneticMatch },
  phonetic_matches_truncated: { type: "boolean" },
  start_seconds: nullableSeconds, end_seconds: nullableSeconds,
  analysis_mode: { type: "string" }, review_status: { type: "string" }, jump_seconds: seconds,
}, required: ["source", "evidence_type", "record_id", "text", "text_truncated", "matched_terms",
  "literal_matched_terms", "match_type", "phonetic_matches", "phonetic_matches_truncated",
  "start_seconds", "end_seconds"] };
const retrievalSchemas = {
  search_library: pageSchema({
    result_id: { type: "string" }, video_id: id, video_name: { type: "string" },
    folder_id: { type: ["integer", "null"], minimum: 1 }, folder_path: { type: "string" },
    sources: { type: "array", items: { enum: searchSources } }, score: { type: "number" },
    matched_terms: { type: "array", items: { type: "string" } },
    match_type: searchMatchType,
    position_seconds: nullableSeconds, start_seconds: nullableSeconds, end_seconds: nullableSeconds,
    context_range: { anyOf: [timeRange, { type: "null" }] }, has_subtitles: { type: "boolean" },
    evidence: { type: "array", maxItems: 6, items: searchEvidence },
    evidence_count: { type: "integer", minimum: 1 }, evidence_truncated: { type: "boolean" },
    play_url: { type: "string" },
  }, ["result_id", "video_id", "video_name", "folder_id", "folder_path", "sources", "score",
    "matched_terms", "match_type", "position_seconds", "start_seconds", "end_seconds", "context_range", "has_subtitles",
    "evidence", "evidence_count", "evidence_truncated", "play_url"],
  { coverage, total_videos: { type: "integer", minimum: 0 },
    snapshot_id: { type: "string", pattern: "^[a-f0-9]{64}$" },
    searched_sources: { type: "array", items: { enum: searchSources } },
    source_counts: { type: "object", additionalProperties: { type: "integer", minimum: 0 } },
    match_type: { enum: ["literal_passage", "phonetic_passage", "semantic_passage", "hybrid_passage"] },
    phonetic_mode: { enum: phoneticModes }, phonetic_search_used: { type: "boolean" },
    phonetic_index_pending: { type: "integer", minimum: 0 },
    phonetic_terms: { type: "array", items: searchTerm, maxItems: 32 },
    term_groups: { type: "array", items: { type: "array", items: { type: "string" } } },
    exclude_terms: { type: "array", items: { type: "string" } },
    window_seconds: { type: "integer", minimum: 1, maximum: 120 },
    search_complete: { type: "boolean" }, total_is_exact: { type: "boolean" },
    candidate_truncated_sources: { type: "array", items: { enum: searchSources } },
    candidate_limit_per_source: { type: "integer", minimum: 1 },
    empty_reason: { enum: [null, "no_videos", "no_subtitles", "no_matching_content", "incomplete_search"] },
  }, ["coverage", "total_videos", "snapshot_id", "searched_sources", "source_counts", "match_type",
    "phonetic_mode", "phonetic_search_used", "phonetic_index_pending", "phonetic_terms",
    "term_groups", "exclude_terms", "window_seconds", "search_complete", "total_is_exact",
    "candidate_truncated_sources", "candidate_limit_per_source", "empty_reason"], librarySearchPageSize),
  list_courses: pageSchema({ course_id: { type: "string" }, name: { type: "string" }, path: { type: "string" },
    ...coverage.properties }, ["course_id", "name", "path", ...coverage.required]),
  list_videos: pageSchema({ video_id: id, name: { type: "string" }, duration_seconds: seconds,
    has_subtitles: { type: "boolean" }, slide_count: { type: "integer", minimum: 0 },
    play_url: { type: "string" } }, ["video_id", "name", "has_subtitles", "slide_count", "play_url"],
  { coverage }, ["coverage"]),
  search_bookmarks: pageSchema({
    bookmark_id: id, video_id: id, video_name: { type: "string" }, note: { type: "string" },
    position_seconds: { type: ["number", "null"], minimum: 0 },
    folder_id: { type: ["integer", "null"], minimum: 1 }, folder_path: { type: "string" },
    has_subtitles: { type: "boolean" }, context_range: { anyOf: [timeRange, { type: "null" }] },
    play_url: { type: "string" }, created_at: { type: "string" }, updated_at: { type: "string" },
  }, ["bookmark_id", "video_id", "video_name", "note", "position_seconds", "folder_id", "folder_path",
    "has_subtitles", "context_range", "play_url", "created_at", "updated_at"],
  { total_videos: { type: "integer", minimum: 0 }, searched_bookmarks: { type: "integer", minimum: 0 },
    queries: { type: "array", items: { type: "string" } }, match_type: { const: "literal" },
    match_mode: { enum: ["any", "all"] }, evidence_type: { const: "user_bookmark" },
    empty_reason: { enum: [null, "no_bookmarks", "no_literal_match"] } },
  ["total_videos", "searched_bookmarks", "queries", "match_type", "match_mode", "evidence_type", "empty_reason"]),
  search_subtitles: pageSchema({ video_id: id, video_name: { type: "string" }, ...transcriptItem,
    play_url: { type: "string" }, match_count: { type: "integer", minimum: 1 },
    context_range: timeRange, context: { type: "array", maxItems: 5, items: {
      type: "object", properties: transcriptItem, required: Object.keys(transcriptItem) } },
    context_truncated: { type: "boolean" } },
  ["video_id", "video_name", ...Object.keys(transcriptItem), "play_url", "match_count", "context_range",
    "context", "context_truncated"],
  { coverage, total_videos: { type: "integer", minimum: 0 }, total_matches: { type: "integer", minimum: 0 },
    queries: { type: "array", items: { type: "string" } }, match_type: { const: "literal" },
    match_mode: { enum: ["any", "all"] }, empty_reason: { type: ["string", "null"] } },
  ["coverage", "total_videos", "total_matches", "queries", "match_type", "match_mode", "empty_reason"]),
  read_transcript: { ...resultSchema, properties: { ...resultSchema.properties,
    video_id: id, video_name: { type: "string" }, has_subtitles: { type: "boolean" },
    transcript_version: { type: "string" }, total: { type: "integer", minimum: 0 },
    returned_count: { type: "integer", minimum: 0, maximum: 10000 },
    format: { enum: ["compact", "detailed"] },
    columns: { const: ["start_seconds", "end_seconds", "text"] },
    items: { type: "array", maxItems: 10000 },
    has_more: { type: "boolean" }, next_offset: nullableOffset, play_url: { type: "string" } },
  required: ["library_id", "video_id", "video_name", "has_subtitles", "transcript_version", "format",
    "total", "returned_count", "items", "has_more", "next_offset", "play_url"],
  oneOf: [
    { properties: { format: { const: "compact" }, items: { items: {
      type: "array", minItems: 3, maxItems: 3, additionalItems: false,
      items: [{ type: "integer", minimum: 0 }, { type: "integer", minimum: 0 }, { type: "string" }],
    } } }, required: ["columns"] },
    { properties: { format: { const: "detailed" }, items: { items: {
      type: "object", properties: transcriptItem, required: Object.keys(transcriptItem),
    } } } },
  ] },
  list_slides: pageSchema({ slide_id: id, start_seconds: seconds, end_seconds: seconds,
    visible_from_seconds: seconds, visible_until_seconds: seconds, representative_seconds: seconds,
    is_preferred: { type: "boolean" }, image_hash: { type: "string" } },
  ["slide_id", "start_seconds", "end_seconds", "visible_from_seconds", "visible_until_seconds",
    "representative_seconds", "is_preferred", "image_hash"],
  { video_id: id, extracted_slide_count: { type: "integer", minimum: 0 } }, ["video_id", "extracted_slide_count"]),
  read_analysis: pageSchema({ video_id: id, video_name: { type: "string" },
    marker_id: id, analysis_mode: { type: "string" }, start_seconds: seconds,
    end_seconds: seconds, title: { type: "string" }, note: { type: "string" }, source_quote: { type: "string" },
    source: { enum: ["manual", "analysis"] }, text_truncated: { type: "boolean" }, jump_seconds: seconds,
    importance: { enum: ["standard", "important", "critical"] },
    review_status: { type: "string" }, play_url: { type: "string" } },
  ["video_id", "video_name", "marker_id", "analysis_mode", "start_seconds", "end_seconds", "title", "note", "source_quote", "source",
    "text_truncated", "jump_seconds", "importance", "review_status", "play_url"],
  { video_id: { type: ["integer", "null"], minimum: 1 },
    videos: { type: "array", maxItems: 500, items: { type: "object", properties: {
      video_id: id, video_name: { type: "string" }, total: { type: "integer", minimum: 0 },
    }, required: ["video_id", "video_name", "total"] } },
    analysis_runs: { type: "array", items: { type: "object", properties: {
    video_id: id,
    analysis_mode: { type: "string" }, status: { type: "string" }, candidate_count: { type: "integer", minimum: 0 },
    updated_at: { type: "string" },
  }, required: ["analysis_mode", "status", "candidate_count", "updated_at"] } },
    evidence_type: { const: "saved_analysis" } }, ["video_id", "videos", "analysis_runs", "evidence_type"], 1000),
  list_jobs: pageSchema({ job_id: { type: "string" }, job_type: { type: "string" }, status: { type: "string" },
    progress: { type: "number" }, message: { type: "string" }, created_at: { type: "string" } },
  ["job_id", "job_type", "status", "progress", "message", "created_at"],
  { scope: { const: "course_and_batch_jobs" } }, ["scope"]),
  get_processing_status: { ...resultSchema, properties: { ...resultSchema.properties,
    service_status: { const: "running" }, asr_selection: { type: "object" }, asr_observation: { type: "object" },
    recall_selection: { type: "object" }, ai_connection: { type: "object" } },
  required: ["library_id", "service_status", "asr_selection", "asr_observation", "recall_selection", "ai_connection"] },
};
const batchJobSchema = { ...resultSchema, properties: {
  ...resultSchema.properties, job_id: { type: "string" }, job_type: { type: "string" },
  status: { type: "string" }, summary: { type: "object",
    properties: { elapsed_seconds: { type: "number", minimum: 0 } },
    additionalProperties: { type: "integer", minimum: 0 } },
  entries: { type: "array", maxItems: 50, items: { type: "object" } },
  reused: { type: "boolean" }, next_offset: { type: ["integer", "null"], minimum: 0 },
  has_more: { type: "boolean" },
}, required: ["library_id", "job_id", "job_type", "status", "summary"] };
const batchPreviewSchema = { ...resultSchema, properties: {
  ...resultSchema.properties, valid: { type: "boolean" }, total: { type: "integer", minimum: 0 },
  groups: { type: "array", items: { type: "object" } },
  work_counts: { type: "object", additionalProperties: { type: "integer", minimum: 0 } },
  missing_subtitles: { type: "array", items: { type: "object" } },
  options: { type: "object" }, effects: { type: "object", properties: {
    calls_ai_service: { type: "boolean" }, moves_imported_sources: { type: "boolean" },
    replaces_existing_transcripts: { type: "boolean" }, may_prepare_asr: { type: "boolean" },
  }, required: ["calls_ai_service", "moves_imported_sources", "replaces_existing_transcripts", "may_prepare_asr"] },
}, required: ["library_id", "valid", "total", "groups", "work_counts", "options", "effects"] };
const requestId = { type: "string", minLength: 8, maxLength: 100, pattern: "^[a-zA-Z0-9_-]+$",
  description: "本次动作的唯一请求标识。超时重试使用相同标识和参数；新操作使用新标识。" };
const setupPlanId = { type: "string", pattern: "^[a-f0-9]{32}$" };
const setupActivation = { enum: ["set_default", "prepare_only"] };
const setupPlanSchema = { ...resultSchema, properties: {
  ...resultSchema.properties, state: { enum: ["ready", "actionable", "blocked"] },
  current: { type: "object" }, candidates: { type: "array", items: { type: "object" } },
  plan_id: setupPlanId, target: { type: "object" }, activation: setupActivation,
  reasons: { type: "array", items: { type: "object" } },
}, required: ["library_id", "state", "current"] };
const asrPreparationConfirmation = { type: "string", minLength: 1, maxLength: 120,
  description: "首次省略。若后端提示 ASR 尚未准备，先向用户说明需要下载权重或安装所选设备的依赖。用户确认后，再重试并原样传入后端给出的值。" };
const batchOptions = { type: "object", additionalProperties: false, properties: {
  analysis_modes: { type: "array", minItems: 1, maxItems: 8,
    items: { type: "string", pattern: "^(high_recall|medium_recall|low_recall|question_extraction|strict_exam_intent|custom_[a-f0-9]{32})$" },
    description: "省略时沿用 APP 已保存的分析方案；显式指定只覆盖本次任务。" },
  asr_model_id: { type: "string", minLength: 1, maxLength: 100, description: "省略时使用当前默认 ASR。" },
  keywords: { type: "array", maxItems: 50, items: { type: "string", minLength: 1, maxLength: 120 } },
  use_keyword_prefilter: { type: "boolean", default: false },
  filter_formula_noise: { type: "boolean", default: false },
  filter_formula: { type: "string", maxLength: 2000 },
  force_retranscribe: { type: "boolean", default: false,
    description: "仅在用户明确要求重新转写时使用；会替换已有字幕和复习结果。" },
} };
const batchOperations = ["transcribe", "extract_slides", "analyze"];
const batchGroup = { type: "object", additionalProperties: false, properties: {
  course_id: { ...course.course_id, description: "list_courses 返回的课程或库内文件夹 ID。" },
  video_ids: { type: "array", items: id, minItems: 1, maxItems: 500 },
  input_directory: { type: "string", minLength: 1, maxLength: 1000,
    description: "用户明确指定的本机绝对目录。递归导入，并按现有归档设置决定是否删除来源。" },
  operations: { type: "array", maxItems: 3, uniqueItems: true, items: { enum: batchOperations },
    description: "transcribe 补字幕，extract_slides 提 PPT，analyze 按方案分析字幕。只列用户要求的操作。" },
  only_missing: { const: "slides", description: "只对没有有效 PPT 提取结果的视频执行 extract_slides；同组其他操作不受筛选影响。" },
}, oneOf: ["course_id", "video_ids", "input_directory"].map(name => ({ required: [name] })),
  if: { required: ["only_missing"] }, then: { required: ["operations"], properties: {
    operations: { contains: { const: "extract_slides" } },
  } } };
const batchTarget = {
  groups: { type: "array", minItems: 1, maxItems: 20, items: batchGroup,
    description: "同一个用户请求中的所有范围。不同范围可选不同操作，重叠视频的操作合并成一个任务。" },
  options: batchOptions,
  import_only: { type: "boolean", default: false,
    description: "只导入本机文件。各组仅指定 input_directory，省略 operations。" },
  expected_recall_revision: { type: "integer", minimum: 0,
    description: "分析沿用 APP 方案时传入预览的 recall_selection_revision，设置变化时重新预览。" },
};
const batchTargetRule = {
  if: { required: ["import_only"], properties: { import_only: { const: true } } },
  then: { properties: { groups: { items: { required: ["input_directory"],
    properties: { operations: { maxItems: 0 } } } } } },
  else: { properties: { groups: { items: { required: ["operations"], properties: { operations: { minItems: 1 } } } } } },
};
const retranscriptionConfirmation = { type: "string", minLength: 64, maxLength: 64,
  description: "有重转覆盖提示时说明影响，用户明确同意后传入预览或任务查询返回的 confirmation。" };
function tool(name, description, properties, required = [], readOnly = true, annotations = {}, rules = {}) {
  // Image tools use content only; outputSchema would require structuredContent.
  const outputSchema = ["read_slide", "read_video_frame"].includes(name) ? undefined
    : retrievalSchemas[name] ?? (name === "plan_setup" ? setupPlanSchema : name === "preview_batch" ? batchPreviewSchema
    : ["start_batch_processing", "retry_batch", "resume_batch",
      "start_semantic_prepare", "start_semantic_setup", "start_setup", "get_job", "cancel_job"].includes(name)
      ? batchJobSchema : resultSchema);
  const schema = playbackTools.has(name)
    ? { ...outputSchema, properties: { ...outputSchema.properties, ...playbackOutput } }
    : outputSchema;
  return { name, description, inputSchema: { type: "object", properties,
    required, additionalProperties: false, ...rules }, ...(schema ? { outputSchema: schema } : {}),
  annotations: { readOnlyHint: readOnly, destructiveHint: false, openWorldHint: false, ...annotations } };
}
const allCourseTools = [
  tool("list_courses", "查找 ClassCue 课程与视频文件夹，获取课程 ID 和字幕覆盖情况。",
    { query: string, ...pagination }),
  tool("list_videos", "查看课程中的视频及字幕状态；转写前用它确认目标。",
    { ...course, query: string, subtitle_status: { type: "string", enum: ["all", "available", "missing"] },
      ...pagination }),
  tool("search_library", "统一搜索视频库名称目录、人工书签提醒、字幕、已保存考点与题目，找回哪个视频的哪段讲解。默认全部来源；sources 可限定 catalog/bookmarks/subtitles/analysis。query 为短语；queries 配合 any/all；term_groups 组内任一、组间全部（如[[范式,规范化],[冗余,分解]]）。字幕可在 window_seconds 内跨句满足组合，单词或发音序列不跨句。phonetic_mode 默认 auto：完整字面检索无结果时尝试字幕同音匹配；用户提示 ASR 同音错字或已有结果不相关时用 always，off 仅字面检索。明确错词如 B包 可与闭包作为同组字面候选。发音仅忽略声调的完整音节匹配，不是纠错或语义模型。证据保留原字幕，phonetic_matches 是待上下文核实的假设。可接 read_transcript 核对或 list_slides/read_slide 看图。名称和整段提醒不推测时间，备注和分析不是教师原话。search_complete=false 时不能断言没有内容；phonetic_index_pending>0 表示仍有待建索引，可同参数从首页重试或收紧范围。继续翻页须带 snapshot_id，不自动扩大范围。",
    { query: searchTerm, queries: { type: "array", minItems: 1, maxItems: 8, items: searchTerm },
      semantic_query: { type: "string", minLength: 1, maxLength: 1000,
        description: "按意思查找字幕的完整问题。单独提供做语义检索；与一组字面词同传做混合检索。需先准备本地 Qwen 模型并为该范围建立索引。相似度不是置信度；仍须读前后文核实。仅字幕参与，保留课程、视频、时间和排除词约束。" },
      term_groups: { type: "array", minItems: 1, maxItems: 6,
        items: { type: "array", minItems: 1, maxItems: 8, items: searchTerm },
        description: "组内任一词，组间全部满足；最多32词。词由 Agent 根据问题提出。" },
      match_mode: { enum: ["any", "all"], default: "any" },
      phonetic_mode: { enum: phoneticModes, default: "auto",
        description: "auto 无字面结果时回退；always 主动补充字幕同音候选；off 仅字面。原字幕不改写。" },
      exclude_terms: { type: "array", maxItems: 8, items: searchTerm },
      sources: { type: "array", minItems: 1, maxItems: 4, uniqueItems: true,
        items: { enum: searchSources }, default: searchSources },
      ...course, video_id: id, start_seconds: seconds, end_seconds: seconds,
      window_seconds: { type: "integer", minimum: 1, maximum: 120, default: 45 },
      context_seconds: { type: "integer", minimum: 0, maximum: 120, default: 15 },
      diverse: { type: "boolean", default: true }, ...pagination,
      limit: { ...pagination.limit, maximum: librarySearchPageSize,
        description: "默认 20 条。需要一次比较更多候选时可增至 60 条。" },
      snapshot_id: { type: "string", pattern: "^[a-f0-9]{64}$",
        description: "翻页时原样传入上一页快照；资料变化会要求重新搜索。" },
    }, [], true, {}, {
      anyOf: ["query", "queries", "term_groups", "semantic_query"].map(name => ({ required: [name] })),
      dependentRequired: { start_seconds: ["end_seconds"], end_seconds: ["start_seconds"] },
    }),
  tool("get_semantic_status", "读取本地 Qwen 检索模型及指定范围的字幕索引覆盖，不加载模型、不下载、不建立索引。pending_videos 表示仍未索引的字幕视频，无索引不能据此断言课堂没有内容。",
    { ...course, video_id: id }),
  tool("start_semantic_prepare", "准备或切换本地 Qwen3-Embedding-0.6B 检索模型，可下载共享权重和所选 CPU/GPU 独立环境。省略 device 沿用当前设备，首次检测到可用 GPU 时默认 GPU，否则 CPU；不建立索引、不转写、不调用外部 AI。仅用户要求准备检索模型时使用。持久 request_id 保障响应丢失重试不重复提交；用 get_job 查询、cancel_job 停止。",
    { request_id: requestId, device: { type: "string", enum: ["cpu", "cuda"] } },
    ["request_id"], false, { idempotentHint: true, openWorldHint: true }),
  tool("start_semantic_setup", "为用户明确指定的课程或视频准备语义检索：先准备或切换本地 Qwen 检索环境，再为已有字幕建立索引；可下载共享模型权重和 CPU/GPU 环境。省略 device 沿用当前设备，首次检测到可用 GPU 时默认 GPU，否则 CPU。不转写、不做 OCR、不调用外部 AI。仅用户要求开启该范围的语义检索时使用，普通查找不隐式下载或索引。持久 request_id 保障重试不重复；用 get_job 查询、cancel_job 停止，保留已完成视频索引。",
    { ...course, video_id: id, request_id: requestId,
      device: { type: "string", enum: ["cpu", "cuda"] } },
    ["request_id"], false, { idempotentHint: true, openWorldHint: true },
    { anyOf: [{ required: ["course_id"] }, { required: ["video_id"] }] }),
  tool("start_semantic_index", "为明确指定的课程或视频建立本地字幕语义索引。只使用已准备的 Qwen3-Embedding-0.6B，不转写、不调用外部 AI，不处理 PPT。后台执行并复用已有索引；返回任务 ID，用 get_job 查询或 cancel_job 停止。停止保留已完成视频。",
    { ...course, video_id: id }, [], false, {},
    { anyOf: [{ required: ["course_id"] }, { required: ["video_id"] }] }),
  tool("search_bookmarks", "检索用户在 ClassCue 自己添加的复习书签和提醒。用户说“我记得有个视频讲过自注意力”或寻找自己的标记时优先使用。只对书签备注做字面匹配；可用 query 或 queries（any/all），均省略则分页浏览全部书签。可限定课程或视频，返回备注原文、文件夹、可空时间点、播放链接和附近字幕读取区间。无时间点表示整段视频提醒，不能推测讲解位置；备注不是教师原话，不修改书签、不启动转写或模型。",
    { ...course, video_id: id, query: { ...string, minLength: 1 },
      queries: { type: "array", minItems: 1, maxItems: 8, items: { ...string, minLength: 1 } },
      match_mode: { type: "string", enum: ["any", "all"], default: "any" },
      context_seconds: { type: "integer", minimum: 1, maximum: 120, default: 30 },
      ...pagination }, [], true, {}, { not: { required: ["query", "queries"] } }),
  tool("search_subtitles", "在指定视频、课程或全库字面检索字幕。query 与 queries 二选一；候选词 any 命中任一词，all 要求同句包含全部词。默认合并间隔5秒内命中、跨视频轮流返回；附有限上下文及继续读取区间。不能跨字幕句匹配短语，不自动扩展同义词或课程。",
    { ...course, video_id: id, query: { ...string, minLength: 1 },
      queries: { type: "array", minItems: 1, maxItems: 8, items: { ...string, minLength: 1 } },
      match_mode: { type: "string", enum: ["any", "all"], default: "any" },
      merge_gap_seconds: { type: "integer", minimum: 0, maximum: 60, default: 5 },
      diverse: { type: "boolean", default: true }, context_seconds: { type: "integer", minimum: 0, maximum: 120, default: 20 },
      ...pagination }, [], true, {}, { oneOf: [{ required: ["query"] }, { required: ["queries"] }] }),
  tool("read_transcript", "读取完整字幕，省略起止时间读取全片；核对片段可指定秒数。默认 compact：columns 声明 items 每行是[起始秒,结束秒,原文]，时间四舍五入为整数秒、短句起止可相同，省略句子编号。精确定位或查编号用 format=detailed 保留毫秒精度。原文不改写。默认最多10000句、整份JSON约32000字符，超限返回 has_more=true；用 next_offset 和 transcript_version 续读。宿主截断时降低 max_chars，不能仅凭 has_more=false 声称已读全。",
    { video_id: id, start_seconds: { ...seconds, default: 0 }, end_seconds: seconds,
      limit: { type: "integer", minimum: 1, maximum: 10000, default: 10000 },
      format: { type: "string", enum: ["compact", "detailed"], default: "compact" },
      max_chars: { type: "integer", minimum: 1000, maximum: 200000, default: 32000,
        description: "整份JSON的保守字符预算。默认适配常见宿主；实际截断时降低，不代表模型 token 数。" },
      offset: pagination.offset, transcript_version: { type: "string",
        description: "继续读取时必须传入上一页返回的字幕版本。" } },
    ["video_id"]),
  tool("open_video", "用户希望立即观看时，直接唤起 ClassCue 桌面版并定位到指定秒数；未保存修改会阻止导航。返回导航请求，不保证播放器已完成定位。play_url 直接打开网页回放；长期笔记只原样引用 play_url_scope=preferred 的链接。",
    { video_id: id, start_seconds: { ...seconds, default: 0 } }, ["video_id"], false),
  tool("plan_setup", "检查本机硬件、模型和空间，规划首次本地转写或针对精度、速度的替代方案。最佳优先 FireRed GPU，赶时间优先 Dolphin。只生成计划，不下载或写设置。普通课程查找不调用。只有用户要求安装时才用 start_setup。",
    { goal: { enum: ["initialize", "improve_accuracy", "improve_speed"] },
      preference: { enum: ["auto", "best", "fast"], default: "auto" },
      target: { type: "object", additionalProperties: false, required: ["model_id", "device"],
        properties: { model_id: { enum: ["fireredasr2-aed", "dolphin-small-cn"] }, device: { enum: ["cpu", "gpu"] } } },
      activation: setupActivation }, ["goal"]),
  tool("start_setup", "提交用户要求执行的本地转写初始化计划。可能联网下载权重及独立环境，验证后按计划决定是否设为默认。返回任务 ID，用 get_job 查询、cancel_job 停止。同一请求标识可找回原任务。",
    { plan_id: setupPlanId, request_id: requestId }, ["plan_id", "request_id"], false,
    { idempotentHint: true, openWorldHint: true }),
  tool("preview_batch", "使用与提交相同的 groups 预览一次处理请求。返回各组命中、有效缓存、每个操作待做数量、缺字幕前置条件及导入和 AI 影响。预览只读。",
    batchTarget, ["groups"], true, {}, batchTargetRule),
  tool("start_batch_processing", "一次提交同一个请求的所有课程和视频范围，返回一个 job_id。例如两门课分别做 ASR＋PPT 和仅补缺失 PPT：groups=[{course_id: 第一门课ID, operations: ['transcribe','extract_slides']}, {course_id: 第二门课ID, operations: ['extract_slides'], only_missing: 'slides'}]。应用依阶段调度并复用缓存。只有显式 analyze 才会发送字幕到 AI 服务；仅分析需要已有字幕或同时明确选择转写。先用 preview_batch 核对范围和影响。",
    { ...batchTarget, request_id: requestId, asr_preparation_confirmation: asrPreparationConfirmation,
      retranscription_confirmation: retranscriptionConfirmation }, ["groups", "request_id"], false,
    { destructiveHint: true, openWorldHint: true, idempotentHint: true }, batchTargetRule),
  tool("retry_batch", "重试未完成的批次，沿用原方案，复用已经保存的重转结果。原批次要求重转时，仍可能重转未确认完成的视频。如果 get_job 返回 retranscription_warning，请向用户说明可能覆盖现有字幕和复习结果，得到明确同意后传入其中的 confirmation。使用当前 AI 连接，可能产生费用。",
    { job_id: { type: "string", minLength: 1, maxLength: 100, pattern: "^[a-zA-Z0-9_-]+$" },
      request_id: requestId, asr_preparation_confirmation: asrPreparationConfirmation,
      retranscription_confirmation: { type: "string", minLength: 64, maxLength: 64 } }, ["job_id", "request_id"], false,
    { destructiveHint: true, openWorldHint: true, idempotentHint: true }),
  tool("resume_batch", "资源已恢复时继续暂停的批次。复用已保存的重转结果，继续原批次尚未完成的操作。如果 get_job 返回 retranscription_warning，请向用户说明并取得明确同意，然后传入其中的 confirmation。可能继续调用 AI。",
    { job_id: { type: "string", minLength: 1, maxLength: 100, pattern: "^[a-zA-Z0-9_-]+$" },
      request_id: requestId, asr_preparation_confirmation: asrPreparationConfirmation,
      retranscription_confirmation: { type: "string", minLength: 64, maxLength: 64 } }, ["job_id", "request_id"], false,
    { destructiveHint: true, openWorldHint: true, idempotentHint: true }),
  tool("get_job", "查询课程处理批次和历史任务的进度、逐视频步骤及失败原因。返回 retranscription_warning 时，重试或续跑前需向用户说明覆盖风险并取得明确同意。逐项结果可用 limit/offset 分页。",
    { job_id: { type: "string", maxLength: 100 }, limit: { ...pagination.limit, default: 50 },
      offset: pagination.offset }, ["job_id"]),
  tool("cancel_job", "请求停止课程处理批次或历史课程任务，保留已保存结果。正在停止不等于已经停止；继续查询终态。",
    { job_id: { type: "string", maxLength: 100 } }, ["job_id"], false, { idempotentHint: true }),
  tool("list_slides", "列出指定时间范围内已提取的 PPT 状态及其实际可见区间，时间为秒。不会启动提取；先选 slide_id 再用 read_slide 看图，不能把某页精选图说成当时画面。",
    { video_id: id, start_seconds: seconds, end_seconds: seconds, ...pagination },
    ["video_id", "start_seconds", "end_seconds"]),
  tool("read_slide", "读取指定视频的一张已提取 PPT，以图像内容返回。图片缩放至最长边1600像素；不会启动提取。",
    { video_id: id, slide_id: id }, ["video_id", "slide_id"]),
  tool("read_video_frame", "读取视频指定秒数的实际画面，以图像内容返回。适合确认当时的 PPT、板书或手写内容；不会运行 ASR 或 AI。精确时间以原视频解码为准。",
    { video_id: id, start_seconds: seconds }, ["video_id", "start_seconds"]),
  tool("read_analysis", "一次读取指定视频集合或课程的已保存考点、题目及分析运行状态。video_id、video_ids、course_id 三选一；看一周题目时一次传入全部目标 video_ids，analysis_mode=question_extraction。默认最多1000条、512 KiB序列化条目，仅 has_more=true 时继续。隐藏已移除条目，保留已掌握条目；模型分析和手动题目不是教师原话。不启动模型。",
    { video_id: id, video_ids: { type: "array", items: id, minItems: 1, maxItems: 500 },
      course_id: course.course_id,
      analysis_mode: { type: "string", pattern: "^(high_recall|medium_recall|low_recall|question_extraction|strict_exam_intent|custom_[a-f0-9]{32})$" },
      limit: { type: "integer", minimum: 1, maximum: 1000, default: 1000 }, offset: pagination.offset },
    [], true, {}, { oneOf: ["video_id", "video_ids", "course_id"].map(name => ({ required: [name] })) }),
  tool("list_jobs", "查找当前库的课程处理批次和历史任务，活动任务优先，便于换聊天后找回任务 ID。可按状态与包含的视频筛选，不启动或恢复任务。",
    { status: { type: "string", enum: ["all", "active", "finished"], default: "all" }, video_id: id, ...pagination }),
  tool("get_processing_status", "读取当前库保存的召回方案、ASR 选择、已有就绪检查缓存及 AI 模型配置。unknown 表示尚未检查，不等于未准备；不验证密钥、不下载模型、不发起模型请求。工具连接可自动启动本地服务。",
    {}),
];
// Old callers remain supported without advertising duplicate search choices.
export const legacyCourseTools = allCourseTools.filter(tool =>
  ["search_subtitles", "search_bookmarks"].includes(tool.name));
export const courseTools = allCourseTools.filter(tool =>
  !["search_subtitles", "search_bookmarks"].includes(tool.name));
export async function callCourseTool(name, args, app) {
  if (!app || typeof app.project_root !== "string" || !isAbsolute(app.project_root)
      || typeof app.python !== "string" || !isAbsolute(app.python))
    throw new Error("ClassCue 的本机连接路径无效，请重新生成 MCP 配置。");
  return new Promise((resolve, reject) => {
    const child = spawn(app.python, [join(app.project_root, "scripts", "classcue_mcp_tools.py"), "--tool", name],
      { cwd: app.project_root, windowsHide: true, env: { ...process.env, PYTHONUTF8: "1" }, stdio: ["pipe", "pipe", "ignore"] });
    let output = "", settled = false;
    child.stdout.setEncoding("utf8");
    const fail = error => { if (!settled) { settled = true; clearTimeout(timer); child.kill(); reject(error); } };
    // Semantic HTTP gets 150s after service discovery; keep the process alive beyond it.
    const timeout = name === "search_library" && args?.semantic_query ? 210000 : 110000;
    const timer = setTimeout(() => fail(new Error("本地工具调用超时，请查询状态后再决定是否重试。")), timeout);
    child.on("error", () => fail(new Error("无法启动 ClassCue 连接进程，请检查应用安装。")));
    child.stdin.on("error", () => fail(new Error("ClassCue 连接进程已退出。")));
    child.stdout.on("data", bytes => {
      output += bytes;
      if (output.length > 2 * 1024 * 1024) fail(new Error("本地工具返回内容过大。"));
    });
    child.on("close", code => {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      try {
        if (code !== 0) throw new Error("连接进程退出，请检查 ClassCue 安装。");
        const value = JSON.parse(output);
        if (value.error) throw new Error(value.error);
        resolve(value.result);
      } catch (error) { reject(error); }
    });
    child.stdin.end(JSON.stringify(args));
  });
}
