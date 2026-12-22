import { afterEach, expect, it, vi } from "vitest";

afterEach(() => { vi.unstubAllEnvs(); vi.resetModules(); });

it.each([undefined, "", "false", "1", "TRUE", "true"])("requires an explicit true to enable materials (%s)", async value => {
  vi.resetModules();
  vi.stubEnv("VITE_ENABLE_MATERIALS", value);
  const { MATERIALS_ENABLED } = await import("./featureFlags");
  expect(MATERIALS_ENABLED).toBe(value === "true");
});

it.each([undefined, "", "false", "1", "TRUE", "true"])("requires an explicit true to enable tablet transfer (%s)", async value => {
  vi.resetModules();
  vi.stubEnv("VITE_ENABLE_TABLET_TRANSFER", value);
  const { TABLET_TRANSFER_ENABLED } = await import("./featureFlags");
  expect(TABLET_TRANSFER_ENABLED).toBe(value === "true");
});
