import { AlertTriangle, CircuitBoard, Cpu } from "lucide-react";
import type { AsrModel } from "../types";
import { GpuDeviceStatus } from "./GpuDeviceStatus";

export const FIRERED_CPU_NOTICE =
  "FireRed CPU 推理较慢，内存需求较高。";

export function FireRedDeviceControls({
  device, onChange, onSelect, model, disabled,
}: {
  device: "gpu" | "cpu";
  onChange: (value: "gpu" | "cpu") => void;
  onSelect?: (value: "gpu" | "cpu") => void;
  model?: AsrModel;
  disabled?: boolean;
}) {
  return (
    <div className="firered-device-controls">
      <fieldset className="firered-device-selector">
        <legend>处理设备</legend>
        <div className="firered-device-modes">
          <label className={device === "gpu" ? "selected" : ""}>
            <input type="radio" name="firered-device" value="gpu" checked={device === "gpu"}
              disabled={disabled || model?.gpu_prepare_available === false}
              onClick={() => onSelect?.("gpu")} onChange={() => onChange("gpu")} />
            <CircuitBoard size={16} aria-hidden="true" /><span>GPU</span>
          </label>
          <label className={device === "cpu" ? "selected" : ""}>
            <input type="radio" name="firered-device" value="cpu" checked={device === "cpu"}
              disabled={disabled} onClick={() => onSelect?.("cpu")} onChange={() => onChange("cpu")} />
            <Cpu size={16} aria-hidden="true" /><span>CPU</span>
          </label>
        </div>
      </fieldset>
      {model && <GpuDeviceStatus model={model} />}
        {device === "cpu" && <p className="firered-cpu-notice" role="alert">
          <AlertTriangle size={16} aria-hidden="true" /><span>{FIRERED_CPU_NOTICE}</span>
        </p>}
    </div>
  );
}
