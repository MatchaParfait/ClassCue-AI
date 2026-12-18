import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, expect, it, vi } from "vitest";
import { DesktopSettings } from "./DesktopSettings";
import type { DesktopAPI } from "../hooks/useDesktopAPI";

let root: Root | undefined, host: HTMLDivElement | undefined;
async function mount(api?: DesktopAPI) {
  (globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
  if (api) window.pywebview = { api };
  host = document.createElement("div"); document.body.append(host); root = createRoot(host);
  await act(async () => root!.render(<DesktopSettings />));
}
afterEach(() => { act(() => root?.unmount()); host?.remove(); delete window.pywebview; });

it("only hands the desktop user's click to the no-argument native confirmation", async () => {
  const uninstall = vi.fn(async () => ({ cancelled: true }));
  await mount({ describe: async () => ({ tray: true }), retry: vi.fn(), respond: vi.fn(),
    set_hotkey: vi.fn(), set_close_behavior: vi.fn(), uninstall_application: uninstall } as unknown as DesktopAPI);
  const button = [...host!.querySelectorAll("button")].find(b => b.textContent === "退出并彻底卸载…")!;
  expect(button.disabled).toBe(false);
  expect(uninstall).not.toHaveBeenCalled();
  await act(async () => button.click());
  expect(uninstall).toHaveBeenCalledWith();
});
it("does not offer uninstall in a browser", async () => {
  await mount();
  expect(host!.querySelector("button")).toBeNull();
});
