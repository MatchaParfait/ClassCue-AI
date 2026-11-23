import { useQuery } from "@tanstack/react-query";
import { getAsrModelStatus } from "../api/client";
import type { AsrModel } from "../types";

export const ASR_PREPARATION_MESSAGE = "当前转写模型尚未准备好，请前往 ASR 设置准备模型。";

export function asrModelReadiness(model?: AsrModel, device = model?.device): boolean | undefined {
  if (!model) return undefined;
  if (model.active_job_kind || model.download_state?.resumable === true || model.downloaded === false) return false;
  if (model.downloaded !== true) return undefined;
  let runtime: boolean | null | undefined = true;
  if (model.engine === "qwen") runtime = model.qwen_ready;
  if (model.engine === "firered") runtime = device !== "cpu" && (model.firered_runtime_ready ?? model.aed_ready);
  if (["paraformer", "dolphin"].includes(model.engine)) {
    runtime = device === "gpu" ? model.gpu_available ?? model.gpu_runtime_ready : model.cpu_runtime_ready;
  }
  if (model.engine === "firered" && model.gpu_available === false) return false;
  return runtime ?? undefined;
}

export function asrStatusOptions(model: AsrModel | undefined, full = false) {
  return {
    queryKey: ["asr-status", model?.id, model?.device, full] as const,
    queryFn: () => getAsrModelStatus(model!.id, { full }),
    enabled: Boolean(model),
    staleTime: full ? 300_000 : 60_000,
    retry: false,
  };
}

export function useAsrStatus(model: AsrModel | undefined) {
  return useQuery(asrStatusOptions(model));
}
