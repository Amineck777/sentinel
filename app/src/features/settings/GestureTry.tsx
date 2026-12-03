// 歯車の「仕草を試す」(ADR 0121 PR3)。仕草を選んで押すと、アバター窓でその場で動く。
// 手の位置を調整するとき(MAINTENANCE.md「仕草と手の動き」)に、会話をせずに確かめるため。
// 量と間隔の制限を受けない合図(source: "test")で送る。
import { useState } from "react";
import { sendCue } from "../avatar/cueChannel";
import { GESTURE_LABEL, GESTURE_NAMES, type GestureName } from "../avatar/motion/gestures";

export function GestureTry() {
  const [name, setName] = useState<GestureName>("bow");
  return (
    <div className="settings__field">
      <span>仕草を試す</span>
      <div className="settings__row">
        <select
          className="settings__select"
          value={name}
          onChange={(e) => setName(e.target.value as GestureName)}
        >
          {GESTURE_NAMES.map((n) => (
            <option key={n} value={n}>
              {GESTURE_LABEL[n]}
            </option>
          ))}
        </select>
        <button
          type="button"
          className="settings__btn"
          onClick={() => sendCue({ kind: "gesture", gesture: name, source: "test" })}
        >
          試す
        </button>
      </div>
    </div>
  );
}
