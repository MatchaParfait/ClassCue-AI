// Build-time opt-in for the paused materials library; never clears stored data.
export const MATERIALS_ENABLED = import.meta.env.VITE_ENABLE_MATERIALS === "true";

// Off in normal builds. Only device UI is gated; local study, sharing and stored data are unchanged.
export const TABLET_TRANSFER_ENABLED = import.meta.env.VITE_ENABLE_TABLET_TRANSFER === "true";
