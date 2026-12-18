import { useMutation, useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { request } from "../api/client";

type Plan = {
  plan_id: string;
  model: { state: "absent" | "skipped"; path: string; reason?: string };
  index: { state: "absent" | "skipped" | "owned"; path: string; chunks?: number; payload_bytes?: number; reason?: string };
  skipped: { path: string; reason: string }[];
};
const base = "/api/maintenance/retired-search";
const format = (size: number) => size >= 1024 ** 3 ? `${(size / 1024 ** 3).toFixed(2)} GiB`
  : size >= 1024 ** 2 ? `${(size / 1024 ** 2).toFixed(1)} MiB` : `${size.toLocaleString()} B`;

export function useRetiredSearchAvailable(active: boolean) {
  return useQuery({ queryKey: ["retired-search-storage"], enabled: active, retry: false,
    queryFn: () => request<{ available: boolean }>(base) });
}

export function RetiredSearchStorage({ active }: { active: boolean }) {
  const [plan, setPlan] = useState<Plan | null>(null);
  const [confirm, setConfirm] = useState(false);
  const [notice, setNotice] = useState("");
  const [failure, setFailure] = useState("");
  const status = useRetiredSearchAvailable(active);
  const inspect = useMutation({
    mutationFn: () => request<Plan>(`${base}/preview`, { method: "POST" }),
    onSuccess: setPlan,
    onError: error => setFailure(error instanceof Error ? error.message : "旧缓存检查未完成。"),
  });
  const clean = useMutation({
    mutationFn: (planId: string) => request<{ removed_chunks: number | null; warning?: string }>(`${base}/clean`, {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ action: "release", plan_id: planId, confirm: true }),
    }),
    onSuccess: ({ removed_chunks, warning }) => {
      setConfirm(false); setPlan(null);
      if (warning) setFailure(warning);
      setNotice(removed_chunks === null ? "" : removed_chunks === 0 ? "当前库已无旧向量索引。"
        : `已移除 ${removed_chunks} 个旧向量片段，数据库内部空间可复用。`);
      void status.refetch();
    },
    onError: error => {
      setConfirm(false); setPlan(null);
      setFailure(error instanceof Error ? error.message : "清理未完成。请重新检查后重试。");
    },
  });
  const statusFailed = active && status.isError;
  if (!statusFailed && !status.data?.available && !plan && !notice && !failure) return null;
  const busy = inspect.isPending || clean.isPending;
  return <section className="settings-section" aria-label="旧课程检索缓存">
    <div className="settings-section-heading"><div><h2>旧课程检索缓存</h2>
      <p>新版使用原文字幕搜索，不再安装向量模型。只可清理当前库的旧向量索引。</p></div></div>
    <p className="settings-hint">旧模型和运行环境仅列出，始终保留。若旧版仍在使用同一个库，请先关闭旧版。不会删除媒体、原字幕、考点、书签或数据库文件。</p>
    {notice && <p role="status">{notice}</p>}
    {failure && <p role="alert">{failure}</p>}
    {statusFailed ? <>
      <p role="alert">未能读取旧检索缓存状态，请重试。</p>
      <button type="button" className="secondary-button" disabled={status.isFetching || busy}
        onClick={() => void status.refetch()}>{status.isFetching ? "正在重试…" : "重试检查"}</button>
    </> : status.data?.available && <button type="button" className="secondary-button" disabled={busy}
        onClick={() => { setPlan(null); setConfirm(false); setFailure(""); setNotice(""); inspect.mutate(); }}>
        {inspect.isPending ? "正在检查旧检索缓存…" : "检查旧检索缓存"}</button>}
    {plan && <>
      <ul style={{ overflowWrap: "anywhere" }}>
        {plan.model.state !== "absent" && <li><strong>旧模型（保留）</strong>
          <div>{plan.model.path}</div><div>{plan.model.reason ?? "新版不再使用此模型，文件保持原状。"}</div></li>}
        {plan.index.state !== "absent" && <li><strong>当前库的旧向量索引</strong><div>{plan.index.path}</div>
          <div>{plan.index.reason ?? `${plan.index.chunks} 个派生片段，约 ${format(plan.index.payload_bytes ?? 0)} 内容；删除后 SQLite 内部可复用，不等于磁盘释放。`}</div>
        </li>}
        {plan.skipped.map(item => <li key={item.path}><strong>保留</strong><div>{item.path}</div><div>{item.reason}</div></li>)}
      </ul>
      {confirm ? <fieldset className="retired-search-confirm" aria-label="确认操作"><legend>永久移除当前库的旧向量索引</legend>
        <p>此操作不可撤回。原字幕和学习记录不变；若回退到旧版，向量索引需要重建。</p>
        <div className="retired-search-actions">
          <button className="secondary-button" type="button" disabled={busy}
            onClick={() => clean.mutate(plan.plan_id)}>{busy ? "正在处理…" : "确认移除旧向量索引"}</button>
          <button className="text-button" type="button" disabled={busy} onClick={() => setConfirm(false)}>取消</button>
        </div>
      </fieldset> : <div className="retired-search-actions">
        {plan.index.state === "owned" &&
          <button className="secondary-button" type="button" onClick={() => setConfirm(true)}>移除旧向量索引</button>}
        <button className="text-button" type="button" onClick={() => setPlan(null)}>暂不处理</button>
      </div>}
    </>}
  </section>;
}
