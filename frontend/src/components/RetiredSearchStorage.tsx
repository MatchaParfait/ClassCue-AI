import { useMutation, useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { request } from "../api/client";

type Action = "isolate" | "restore" | "release";
type Plan = {
  plan_id: string;
  model: { state: "absent" | "skipped" | "owned" | "isolated" | "partial"; path: string;
    source_path?: string; bytes?: number; files?: string[]; reason?: string; can_restore?: boolean };
  index: { state: "absent" | "skipped" | "owned"; path: string; chunks?: number; payload_bytes?: number; reason?: string };
  skipped: { path: string; reason: string }[];
};
const base = "/api/maintenance/retired-search";
const actions: Record<Action, string> = {
  isolate: "仅隔离模型，可恢复", restore: "将模型恢复原位", release: "永久释放所列资源",
};
const format = (size: number) => size >= 1024 ** 3 ? `${(size / 1024 ** 3).toFixed(2)} GiB`
  : size >= 1024 ** 2 ? `${(size / 1024 ** 2).toFixed(1)} MiB` : `${size.toLocaleString()} B`;

export function useRetiredSearchAvailable(active: boolean) {
  return useQuery({ queryKey: ["retired-search-storage"], enabled: active, retry: false,
    queryFn: () => request<{ available: boolean }>(base) });
}

export function RetiredSearchStorage({ active }: { active: boolean }) {
  const [plan, setPlan] = useState<Plan | null>(null);
  const [confirm, setConfirm] = useState<Action | null>(null);
  const [notice, setNotice] = useState("");
  const [failure, setFailure] = useState("");
  const status = useRetiredSearchAvailable(active);
  const inspect = useMutation({
    mutationFn: () => request<Plan>(`${base}/preview`, { method: "POST" }),
    onSuccess: setPlan,
    onError: error => setFailure(error instanceof Error ? error.message : "旧缓存检查未完成。"),
  });
  const clean = useMutation({
    mutationFn: ({ action, planId }: { action: Action; planId: string }) =>
      request<{ released_bytes: number; removed_chunks: number | null; warning?: string }>(`${base}/clean`, {
        method: "POST", body: JSON.stringify({ action, plan_id: planId, confirm: true }),
      }),
    onSuccess: (value, { action }) => {
      setConfirm(null); setPlan(null);
      if (value.warning) setFailure(value.warning);
      setNotice(action === "isolate" ? "已隔离。文件仍在同一磁盘，可再次检查后恢复。"
        : action === "restore" ? "模型已恢复到原位置。新版不会加载它。"
        : `移除文件 ${format(value.released_bytes)}${value.removed_chunks === null ? "" : `；已移除 ${value.removed_chunks} 个旧向量片段，数据库内空间可复用`}。`);
      void status.refetch();
    },
    onError: error => {
      setConfirm(null); setPlan(null);
      setFailure(error instanceof Error ? error.message : "清理未完成。请检查剩余文件后重试。");
    },
  });
  if (!status.data?.available && !plan && !notice && !failure) return null;
  const model = plan?.model;
  const busy = inspect.isPending || clean.isPending;
  return <section className="settings-section" aria-label="旧课程检索缓存">
    <div className="settings-section-heading"><div><h2>旧课程检索缓存</h2>
      <p>新版使用原文字幕搜索，不再安装向量模型。可以保留旧缓存，或确认后释放。</p></div></div>
    <p className="settings-hint">关闭仍在使用同一模型目录的旧版后再清理。不会删除媒体、原字幕、考点、书签、共享模型或数据库文件。</p>
    {notice && <p role="status">{notice}</p>}
    {failure && <p role="alert">{failure}</p>}
    <button type="button" className="secondary-button" disabled={busy}
      onClick={() => { setPlan(null); setConfirm(null); setFailure(""); setNotice(""); inspect.mutate(); }}>
      {inspect.isPending ? "正在校验旧模型…" : "检查旧检索缓存"}</button>
    {plan && <>
      <ul style={{ overflowWrap: "anywhere" }}>
        {model && model.state !== "absent" && <li>
          <strong>旧模型{model.state === "isolated" ? "（已隔离）" : model.state === "partial" ? "（可继续清理）" : ""}</strong>
          <div>{model.path}</div><div>{model.reason ?? `预计移除文件 ${format(model.bytes ?? 0)}`}</div>
          {model.files?.length ? <small>{model.files.join("、")}</small> : null}
        </li>}
        {plan.index.state !== "absent" && <li><strong>当前库的旧向量索引</strong><div>{plan.index.path}</div>
          <div>{plan.index.reason ?? `${plan.index.chunks} 个派生片段，约 ${format(plan.index.payload_bytes ?? 0)} 内容；删除后 SQLite 内部可复用，不等于磁盘释放。`}</div>
        </li>}
        {plan.skipped.map(item => <li key={item.path}><strong>保留</strong><div>{item.path}</div><div>{item.reason}</div></li>)}
      </ul>
      {!confirm && <div className="retired-search-actions">
        {model?.state === "owned" && <button className="secondary-button" type="button" onClick={() => setConfirm("isolate")}>{actions.isolate}</button>}
        {model?.can_restore && <button className="secondary-button" type="button" onClick={() => setConfirm("restore")}>{actions.restore}</button>}
        {((model && ["owned", "isolated", "partial"].includes(model.state)) || plan.index.state === "owned") &&
          <button className="secondary-button" type="button" onClick={() => setConfirm("release")}>{actions.release}</button>}
        <button className="text-button" type="button" onClick={() => setPlan(null)}>暂不处理</button>
      </div>}
      {confirm && <fieldset className="retired-search-confirm" aria-label="确认操作"><legend>{actions[confirm]}</legend>
        <p>{confirm === "release" ? "仅处理上面已核对的资源。永久移除不可撤回；旧版需要重新下载模型或重建索引。"
          : confirm === "restore" ? "将已隔离的模型移回原位置，不覆盖新文件，也不恢复索引。" : "模型移到同一磁盘的暂存位置，不释放空间，不更改数据库。"}</p>
        <div className="retired-search-actions">
          <button className="secondary-button" type="button" disabled={busy}
            onClick={() => clean.mutate({ action: confirm, planId: plan.plan_id })}>{busy ? "正在处理…" : `确认${actions[confirm]}`}</button>
          <button className="text-button" type="button" disabled={busy} onClick={() => setConfirm(null)}>取消</button>
        </div>
      </fieldset>}
    </>}
  </section>;
}
