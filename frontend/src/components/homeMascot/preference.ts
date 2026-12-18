import { useSyncExternalStore } from "react";

export type MascotLook = "flat" | "matte";
export const MASCOT_LOOK_KEY = "classroom.home-mascot.look.v1";
const CHANGE = "home-mascot-look-change";

export function readMascotLook(): MascotLook {
  try { return window.localStorage.getItem(MASCOT_LOOK_KEY) === "matte" ? "matte" : "flat"; }
  catch { return "flat"; }
}

export function saveMascotLook(look: MascotLook): boolean {
  try {
    window.localStorage.setItem(MASCOT_LOOK_KEY, look);
    window.dispatchEvent(new Event(CHANGE));
    return true;
  } catch { return false; }
}

function subscribe(change: () => void) {
  const storage = (event: StorageEvent) => {
    if (event.key === MASCOT_LOOK_KEY || event.key === null) change();
  };
  window.addEventListener(CHANGE, change);
  window.addEventListener("storage", storage);
  return () => {
    window.removeEventListener(CHANGE, change);
    window.removeEventListener("storage", storage);
  };
}

export function useMascotLook() {
  return useSyncExternalStore(subscribe, readMascotLook, () => "flat" as const);
}
