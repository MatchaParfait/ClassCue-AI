import { useEffect, useRef, useState } from "react";
import { receiverPage, type ImportPlan, type InventoryKind } from "../api/studyBundles";

function RegistryList({ plan, kind, title }: { plan: ImportPlan; kind: InventoryKind; title: string }) {
  const [page, setPage] = useState(plan.receiver[kind]);
  const [error, setError] = useState(""), [loading, setLoading] = useState(false);
  const active = useRef<AbortController>();
  useEffect(() => () => active.current?.abort(), []);
  const move = async (offset: number) => {
    if (active.current) return;
    const ctrl = new AbortController(); active.current = ctrl;
    setError(""); setLoading(true);
    try {
      const next = await receiverPage(plan, kind, offset, ctrl.signal);
      if (!ctrl.signal.aborted) {
        if (next.total !== plan.receiver[kind].total) setError("接收文件夹的登记数量已变化，请重新扫描后查看完整名单。");
        else setPage(next);
      }
    } catch (reason) {
      if (!ctrl.signal.aborted) setError(reason instanceof Error ? reason.message : String(reason));
    } finally {
      active.current = undefined;
      if (!ctrl.signal.aborted) setLoading(false);
    }
  };
  return <details className="bundle-registry-list">
    <summary>{title}（{page.total}）</summary>
    <p>{kind === "unpaired"
      ? "按已登记指纹比对；清单内没有能与这些原片登记指纹核对上的内包。这里不会逐一打开原片，也不代表发送方一定没有这些视频。"
      : "这些库记录缺少有效的 SHA-256 指纹，不能判断是否配对，不计入未配对数。"}</p>
    {page.total === 0 ? <small>没有这类登记记录。</small> : <>
      <ul aria-label={title}>{page.items.map(v =>
        <li key={v.video_id}>{[...v.group, v.name].join(" › ")}</li>)}</ul>
      {page.items.length > 0 ? <small>第 {page.offset + 1}–{page.offset + page.items.length} 条，共 {page.total} 条</small>
        : <small>本页已经没有记录；文件夹可能已变化，请重新扫描。</small>}
    </>}
    {(page.offset > 0 || page.offset + page.page_size < page.total) && <div className="bundle-modes">
      <button type="button" className="secondary-button compact" disabled={loading || !page.offset}
        onClick={() => void move(Math.max(0, page.offset - page.page_size))}>上一页</button>
      <button type="button" className="secondary-button compact" disabled={loading || page.offset + page.page_size >= page.total}
        onClick={() => void move(page.offset + page.page_size)}>下一页</button>
    </div>}
    {error && <p role="alert" className="field-error">{error}</p>}
  </details>;
}

export function BundleReceiverInventory({ plan }: { plan: ImportPlan }) {
  const local = plan.receiver;
  const packageSide = plan.entries.filter(e => e.status === "unmatched");
  return <section className="bundle-inventory" aria-label="双向未配对汇总">
    <p><strong>包内未匹配 {packageSide.length} · 接收夹未配对 {local.unpaired.total}</strong></p>
    <p>接收夹名单只读，不算作导入失败，不搬移视频，也不启动分析。翻页时若变更了库目录，请重新扫描。</p>
    {local.unverifiable_package_entries > 0 && <p>包内有 {local.unverifiable_package_entries} 条未导出、不支持或损坏，不能核对指纹；上面的接收夹未配对原片可能对应这些条目，不按名称猜测。</p>}
    <details className="bundle-registry-list">
      <summary>包内找不到目标的条目（{packageSide.length}）</summary>
      {packageSide.length > 0 ? <ul aria-label="包内找不到目标的条目">{packageSide.map(e =>
        <li key={e.entry_id}>{[...e.group, e.name].join(" › ")}</li>)}</ul> : <small>没有这类内包。</small>}
    </details>
    <RegistryList plan={plan} kind="unpaired" title="接收夹未配对的已登记原片" />
    {local.invalid_registration.total > 0 && <RegistryList plan={plan} kind="invalid_registration" title="接收夹登记指纹无效" />}
  </section>;
}
