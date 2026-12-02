import { createContext, useCallback, useContext, useEffect, useLayoutEffect, useRef, useState, type KeyboardEvent, type ReactNode } from "react";
import { ChevronDown, ChevronLeft, ChevronRight, Library, Play, X } from "lucide-react";
import { Link, useLocation, useNavigate } from "react-router-dom";
import type { Video } from "../types";
import { useUnsavedLeave } from "./UnsavedChanges";

type OpenTab = { key: string; title: string; href: string };
const SWITCH_HINT = "切换标签：Ctrl+Tab 向右，Ctrl+Shift+Tab 向左；也可用 Ctrl+PageUp / PageDown";
type ReviewTabsContextValue = {
  tabs: OpenTab[];
  register: (video: Video) => void;
  setLibrary: (libraryId: string) => void;
  remove: (key: string) => void;
  positions: Map<string, number>;
};
const ReviewTabsContext = createContext<ReviewTabsContextValue | null>(null);

export function ReviewTabsProvider({ children }: { children: ReactNode }) {
  const [library, setLibrary] = useState("");
  const [libraries, setLibraries] = useState<Record<string, OpenTab[]>>({});
  const positions = useRef(new Map<string, number>());
  const registerTab = useCallback((scope: string, tab: OpenTab) => {
    if (!scope) return;
    setLibrary(scope);
    setLibraries(current => {
      const tabs = current[scope] ?? [];
      const previous = tabs.find(item => item.key === tab.key);
      if (previous?.title === tab.title && previous.href === tab.href) return current;
      return { ...current, [scope]: previous
        ? tabs.map(item => item.key === tab.key ? tab : item) : [...tabs, tab] };
    });
  }, []);
  const register = useCallback((video: Video) => {
    if (!video.library_id) return;
    registerTab(video.library_id, {
      key: `video:${video.id}`, title: video.display_name, href: `/review/${video.id}`,
    });
  }, [registerTab]);
  const remove = useCallback((key: string) => {
    setLibraries(current => ({ ...current, [library]: (current[library] ?? []).filter(tab => tab.key !== key) }));
  }, [library]);
  return <ReviewTabsContext.Provider value={{ tabs: libraries[library] ?? [], register, setLibrary, remove, positions: positions.current }}>
    {children}
  </ReviewTabsContext.Provider>;
}

export function useReviewTabs() {
  return useContext(ReviewTabsContext);
}

export function ReviewTabs() {
  const context = useReviewTabs();
  const location = useLocation();
  const navigate = useNavigate();
  const leave = useUnsavedLeave();
  const list = useRef<HTMLDivElement>(null);
  const overview = useRef<HTMLDetailsElement>(null);
  const overviewTrigger = useRef<HTMLElement>(null);
  const focusAfterSwitch = useRef<string | null>(null);
  const focusAfterClose = useRef<{ tabKey?: string } | null>(null);
  const [edges, setEdges] = useState({ left: false, right: false });
  const tabs = context?.tabs ?? [];
  const showOverview = tabs.length > 1;
  const match = /^\/review\/(\d+)$/.exec(location.pathname);
  const activeKey = match ? `video:${Number(match[1])}` : null;
  const libraryActive = location.pathname === "/" || location.pathname.startsWith("/library/folder/");

  useEffect(() => {
    const details = overview.current;
    if (!details) return;
    details.open = false;
    const closeOutside = (event: PointerEvent) => {
      if (details.open && event.target instanceof Node && !details.contains(event.target)) details.open = false;
    };
    document.addEventListener("pointerdown", closeOutside);
    return () => document.removeEventListener("pointerdown", closeOutside);
  }, [location.key, showOverview]);

  useEffect(() => {
    if (!tabs.length) return;
    const switchTab = (event: globalThis.KeyboardEvent) => {
      if (!event.ctrlKey || event.altKey || event.metaKey || event.isComposing || event.defaultPrevented
        || document.visibilityState === "hidden" || document.body.hasAttribute("data-modal-locked")
        || list.current?.closest('[hidden], [inert], [aria-hidden="true"]')
        || (event.target instanceof Element && event.target.closest('[data-shortcut-recorder]'))) return;
      const direction = event.key === "Tab" ? (event.shiftKey ? -1 : 1)
        : !event.shiftKey && event.key === "PageUp" ? -1
        : !event.shiftKey && event.key === "PageDown" ? 1 : 0;
      if (!direction) return;
      const index = tabs.findIndex(tab => tab.key === activeKey);
      const next = tabs[index < 0 ? (direction > 0 ? 0 : tabs.length - 1)
        : (index + direction + tabs.length) % tabs.length];
      event.preventDefault();
      if (event.repeat || next.key === activeKey) return;
      leave(() => {
        focusAfterSwitch.current = next.key;
        navigate(next.href);
      });
    };
    document.addEventListener("keydown", switchTab);
    return () => document.removeEventListener("keydown", switchTab);
  }, [tabs, activeKey, leave, navigate]);

  useEffect(() => {
    const element = list.current;
    if (!element) return;
    const update = () => setEdges({
      left: element.scrollLeft > 1,
      right: element.scrollLeft + element.clientWidth < element.scrollWidth - 1,
    });
    const active = element.querySelector<HTMLElement>('[aria-current="page"]');
    if (active) {
      if (focusAfterSwitch.current === activeKey) {
        focusAfterSwitch.current = null;
        active.focus({ preventScroll: true });
      }
      const item = active.parentElement!;
      const left = item.offsetLeft, right = left + item.offsetWidth;
      if (left < element.scrollLeft) element.scrollLeft = left;
      else if (right > element.scrollLeft + element.clientWidth) element.scrollLeft = right - element.clientWidth;
    }
    update();
    const observer = typeof ResizeObserver === "undefined" ? null : new ResizeObserver(update);
    observer?.observe(element);
    element.addEventListener("scroll", update, { passive: true });
    return () => { observer?.disconnect(); element.removeEventListener("scroll", update); };
  }, [activeKey, tabs]);

  useLayoutEffect(() => {
    const pending = focusAfterClose.current;
    if (!pending) return;
    focusAfterClose.current = null;
    const target = [...(list.current?.querySelectorAll<HTMLAnchorElement>(".review-tab-link") ?? [])]
      .find(link => link.dataset.tabKey === pending.tabKey)
      ?? document.querySelector<HTMLAnchorElement>(".review-tabs-library, .workbench-brand");
    target?.focus({ preventScroll: true });
  }, [tabs]);

  if (!context || !tabs.length) return null;
  const close = (key: string, focus: boolean) => {
    const index = tabs.findIndex(tab => tab.key === key);
    const next = tabs[index + 1] ?? tabs[index - 1];
    const finish = () => {
      if (focus) focusAfterClose.current = { tabKey: key === activeKey ? next?.key : activeKey ?? next?.key };
      context.remove(key);
      if (key === activeKey) navigate(next?.href ?? "/", { replace: true });
    };
    if (key === activeKey) leave(finish);
    else finish();
  };
  const keydown = (event: KeyboardEvent<HTMLAnchorElement>, key: string) => {
    if (event.altKey || event.ctrlKey || event.metaKey || event.shiftKey || event.nativeEvent.isComposing) return;
    if (event.key === "Delete") { event.preventDefault(); close(key, true); return; }
    if (!["ArrowLeft", "ArrowRight", "Home", "End"].includes(event.key)) return;
    event.preventDefault();
    const links = [...(list.current?.querySelectorAll<HTMLAnchorElement>(".review-tab-link") ?? [])];
    const index = links.indexOf(event.currentTarget);
    const next = event.key === "Home" ? 0 : event.key === "End" ? links.length - 1
      : (index + (event.key === "ArrowRight" ? 1 : -1) + links.length) % links.length;
    links[next]?.focus({ preventScroll: true });
    const item = links[next]?.parentElement;
    if (item && list.current) {
      list.current.scrollLeft = Math.max(0, item.offsetLeft - (list.current.clientWidth - item.offsetWidth) / 2);
    }
  };
  return <nav className="review-tabs" aria-label="已打开的视频"
    title={SWITCH_HINT}
    aria-keyshortcuts="Control+Tab Control+Shift+Tab Control+PageUp Control+PageDown">
    <Link className="review-tabs-library" to="/" aria-current={libraryActive ? "page" : undefined} title="返回视频库">
      <Library size={15} aria-hidden="true" /><span>视频库</span>
    </Link>
    <button type="button" className="review-tabs-scroll" aria-label="向左滚动标签" title="向左滚动标签"
      disabled={!edges.left} onClick={() => list.current?.scrollBy({ left: -300, behavior: "auto" })}><ChevronLeft size={16} /></button>
    <div ref={list} className="review-tabs-list">
      {tabs.map(tab => <div className={`review-tab${tab.key === activeKey ? " is-active" : ""}`} key={tab.key}>
        <Link to={tab.href} className="review-tab-link" title={`${tab.title}\n${SWITCH_HINT}`} data-tab-key={tab.key}
          aria-current={tab.key === activeKey ? "page" : undefined} onKeyDown={event => keydown(event, tab.key)}>
          <Play size={13} aria-hidden="true" /><span>{tab.title}</span>
        </Link>
        <button type="button" className="review-tab-close" aria-label={`关闭视频标签：${tab.title}`} title={`关闭标签：${tab.title}`}
          onClick={() => close(tab.key, true)}><X size={13} /></button>
      </div>)}
    </div>
    <button type="button" className="review-tabs-scroll" aria-label="向右滚动标签" title="向右滚动标签"
      disabled={!edges.right} onClick={() => list.current?.scrollBy({ left: 300, behavior: "auto" })}><ChevronRight size={16} /></button>
    {showOverview && <details ref={overview} className="review-tabs-overview" onKeyDown={event => {
      if (event.key !== "Escape" || !event.currentTarget.open) return;
      event.preventDefault();
      event.stopPropagation();
      event.currentTarget.open = false;
      overviewTrigger.current?.focus({ preventScroll: true });
    }} onBlur={event => {
      if (event.relatedTarget instanceof Node && !event.currentTarget.contains(event.relatedTarget)) {
        event.currentTarget.open = false;
      }
    }}>
      <summary ref={overviewTrigger} aria-label={`查看全部 ${tabs.length} 个视频标签`}>
        <span className="review-tabs-overview-label">全部</span><span>{tabs.length}</span><ChevronDown size={14} aria-hidden="true" />
      </summary>
      <div className="review-tabs-overview-panel">
        <ul aria-label="全部视频标签">
          {tabs.map(tab => <li key={tab.key}>
            <Link to={tab.href} aria-current={tab.key === activeKey ? "page" : undefined}
              onClick={event => {
                if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
                if (overview.current) overview.current.open = false;
                overviewTrigger.current?.focus({ preventScroll: true });
              }}>
              <Play size={13} aria-hidden="true" /><span>{tab.title}</span>
            </Link>
          </li>)}
        </ul>
        <div className="review-tabs-shortcuts">
          <span>上一标签 <kbd>Ctrl</kbd> + <kbd>PageUp</kbd></span>
          <span>下一标签 <kbd>Ctrl</kbd> + <kbd>PageDown</kbd></span>
        </div>
      </div>
    </details>}
  </nav>;
}
