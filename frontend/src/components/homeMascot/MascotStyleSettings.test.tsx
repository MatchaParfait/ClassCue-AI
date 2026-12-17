import { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, expect, it, vi } from "vitest";
import { CYBERSPACE_KEY } from "../../cyberspace/preferences";
import { MascotStyleSettings } from "./MascotStyleSettings";
import { MASCOT_LOOK_KEY, readMascotLook } from "./preference";

afterEach(() => { vi.restoreAllMocks(); localStorage.clear(); });
function mount() {
  (globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
  const host = document.createElement("div");
  document.body.append(host);
  const root = createRoot(host);
  act(() => root.render(<MascotStyleSettings />));
  const option = (value: string) => host.querySelector<HTMLInputElement>(`input[value=${value}]`)!;
  return { host, option, close() { act(() => root.unmount()); host.remove(); } };
}

it("defaults to flat, keeps the choice across visits, and does not alter the subtitle experiment", () => {
  window.localStorage.setItem(CYBERSPACE_KEY, "off");
  const view = mount();
  expect(view.option("flat").checked).toBe(true);
  act(() => view.option("matte").click());
  expect(view.option("matte").checked).toBe(true);
  expect(window.localStorage.getItem(MASCOT_LOOK_KEY)).toBe("matte");
  expect(window.localStorage.getItem(CYBERSPACE_KEY)).toBe("off");
  view.close();
  const restored = mount();
  expect(restored.option("matte").checked).toBe(true);
  restored.close();
});

it("reacts to another tab, ignores invalid values, and reports inability to save", () => {
  const view = mount();
  act(() => {
    window.localStorage.setItem(MASCOT_LOOK_KEY, "matte");
    window.dispatchEvent(new StorageEvent("storage", { key: MASCOT_LOOK_KEY }));
  });
  expect(view.option("matte").checked).toBe(true);
  vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => { throw new Error("unavailable"); });
  act(() => view.option("flat").click());
  expect(view.host.querySelector('[role="alert"]')?.textContent).toContain("无法保存");
  expect(readMascotLook()).toBe("matte");
  expect(view.option("matte").checked).toBe(true);
  view.close();
  vi.restoreAllMocks();
  window.localStorage.setItem(MASCOT_LOOK_KEY, "invalid");
  expect(readMascotLook()).toBe("flat");
});
