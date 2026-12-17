import { Smile } from "lucide-react";
import { useId, useState } from "react";
import { saveMascotLook, useMascotLook } from "./preference";
import "./mascot-settings.css";

const LOOKS = [{ id: "flat", label: "平涂 2D", note: "默认" }, { id: "matte", label: "哑光 3D", note: "" }] as const;

export function MascotStyleSettings() {
  const look = useMascotLook();
  const [saveError, setSaveError] = useState(false);
  const id = useId();
  return <section className="settings-section mascot-style-settings" aria-labelledby={`${id}-title`}>
    <div className="settings-section-heading"><Smile aria-hidden="true" size={20} /><h2 id={`${id}-title`}>首页奶蛙</h2></div>
    <fieldset aria-describedby={`${id}-help`}>
      <legend>角色画风</legend>
      <div className="mascot-style-options">
        {LOOKS.map(option => <label key={option.id}>
          <input type="radio" name={`${id}-look`} value={option.id} checked={look === option.id}
            onChange={() => setSaveError(!saveMascotLook(option.id))} />
          <strong>{option.label}</strong>{option.note && <small>{option.note}</small>}
        </label>)}
      </div>
    </fieldset>
    <p className="settings-hint" id={`${id}-help`}>两种画风的动作相同。点一下首页奶蛙，它就会无声地大笑；开启系统减少动态效果时保留静态形象。</p>
    {saveError && <p className="field-error" role="alert">无法保存角色画风，请检查浏览器存储权限。</p>}
  </section>;
}
