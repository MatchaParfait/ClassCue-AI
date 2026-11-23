import { CircuitBoard, Cpu } from "lucide-react";
import type { AsrModel } from "../types";
import { GpuDeviceStatus, gpuUnavailableReason } from "./GpuDeviceStatus";

export function ParaformerDeviceControls({
  device, model, onChange, onSelect, canSelect,
}: {
  device: "cpu" | "gpu";
  model: AsrModel;
  onChange: (value: "cpu" | "gpu") => void;
  onSelect?: (value: "cpu" | "gpu") => void;
  canSelect?: (value: "cpu" | "gpu") => boolean;
}) {
  const gpuAvailable = model.gpu_available === true;
  const reason = gpuUnavailableReason(model);
  const gpuSelectable = canSelect?.("gpu") ?? gpuAvailable;
  const cpuSelectable = canSelect?.("cpu") ?? true;
  return (
    <div className="firered-device-controls">
      <fieldset className="firered-device-selector">
        <legend>处理设备</legend>
        <div className="firered-device-modes">
          <label className={`${device === "gpu" ? "selected " : ""}${gpuSelectable ? "" : "unavailable"}`}
            title={gpuSelectable ? model.gpu_name : canSelect ? "请先准备模型" : reason}>
            <input type="radio" name={`${model.engine}-device`} value="gpu" checked={device === "gpu"}
              disabled={!gpuSelectable} onClick={() => onSelect?.("gpu")} onChange={() => onChange("gpu")} />
            <CircuitBoard size={16} aria-hidden="true" /><span>{gpuAvailable ? "GPU（推荐）" : "GPU"}</span>
          </label>
          <label className={`${device === "cpu" ? "selected " : ""}${cpuSelectable ? "" : "unavailable"}`}
            title={cpuSelectable ? undefined : "请先准备模型"}>
            <input type="radio" name={`${model.engine}-device`} value="cpu" checked={device === "cpu"}
              disabled={!cpuSelectable} onClick={() => onSelect?.("cpu")} onChange={() => onChange("cpu")} />
            <Cpu size={16} aria-hidden="true" /><span>CPU</span>
          </label>
        </div>
      </fieldset>
      {(!canSelect || model.gpu_available && model.gpu_name) && <GpuDeviceStatus model={model} />}
      {canSelect && model.gpu_prepare_available === false && !gpuSelectable &&
        <p className="settings-hint" role="status">本机暂不支持 GPU 转写。</p>}
    </div>
  );
}
