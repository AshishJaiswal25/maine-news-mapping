/**
 * Map controls: which unit, which background, which overlays.
 *
 * Every control here changes how existing data is drawn. None of them fetches
 * anything, which is why switching any of them is instant.
 *
 * Legislative districts are the third unit, House or Senate. The chamber is
 * remembered on its own, so switching away to towns and back returns to the
 * chamber the reader last chose.
 *
 * The overlays are not decoration. County lines are what let a reader locate a
 * town they do not know, and the unorganized-territory overlay makes visible a
 * fact the map would otherwise imply wrongly: 42 of Maine's subdivisions have
 * no town government, so they have no selectboard to cover and will always
 * rank as extreme deserts for structural reasons.
 *
 * The segmented control and switches are styled rather than native, but every
 * one is a real radio or checkbox underneath. Keyboard navigation and screen
 * readers work as they would on the unstyled controls.
 */

import type { Chamber, MapLevel } from "../api/types";
import { BASEMAPS, basemapById } from "./basemaps";

export interface LayerState {
  level: MapLevel;
  /** The chamber the Districts unit shows, kept while another unit is up. */
  chamber: Chamber;
  basemap: string;
  showCountyLines: boolean;
  showUnorganized: boolean;
  opacity: number;
}

interface Props {
  state: LayerState;
  onChange: (next: LayerState) => void;
  countiesAvailable: boolean;
  /** Districts per chamber, or null when none have been ingested. */
  districtCounts: Record<Chamber, number> | null;
}

const CHAMBERS: { id: Chamber; label: string }[] = [
  { id: "house", label: "House" },
  { id: "senate", label: "Senate" },
];

export function LayersPanel({ state, onChange, countiesAvailable, districtCounts }: Props) {
  const set = (patch: Partial<LayerState>) => onChange({ ...state, ...patch });
  const districts = state.level === "house" || state.level === "senate";

  return (
    <div className="panel layers-panel">
      <section>
        <h3>Unit</h3>
        <div className="segmented segmented-stacked" role="radiogroup" aria-label="Map unit">
          <label className={state.level === "town" ? "is-active" : ""}>
            <input
              type="radio"
              name="map-level"
              checked={state.level === "town"}
              onChange={() => set({ level: "town" })}
            />
            Towns<em>529</em>
          </label>
          <label
            className={[
              state.level === "county" ? "is-active" : "",
              countiesAvailable ? "" : "is-disabled",
            ]
              .filter(Boolean)
              .join(" ")}
          >
            <input
              type="radio"
              name="map-level"
              checked={state.level === "county"}
              onChange={() => set({ level: "county" })}
              disabled={!countiesAvailable}
            />
            Counties<em>16</em>
          </label>
          <label
            className={[districts ? "is-active" : "", districtCounts ? "" : "is-disabled"]
              .filter(Boolean)
              .join(" ")}
          >
            <input
              type="radio"
              name="map-level"
              checked={districts}
              onChange={() => set({ level: state.chamber })}
              disabled={!districtCounts}
            />
            Districts<em>{districtCounts?.[state.chamber] ?? "–"}</em>
          </label>
        </div>
        {districts && districtCounts && (
          <>
            <div
              className="segmented segmented-sub"
              role="radiogroup"
              aria-label="Legislative chamber"
            >
              {CHAMBERS.map((chamber) => (
                <label key={chamber.id} className={state.level === chamber.id ? "is-active" : ""}>
                  <input
                    type="radio"
                    name="map-chamber"
                    checked={state.level === chamber.id}
                    onChange={() => set({ level: chamber.id, chamber: chamber.id })}
                  />
                  {chamber.label}
                  <em>{districtCounts[chamber.id]}</em>
                </label>
              ))}
            </div>
            <p className="hint">
              Maine Legislature districts. A town split between districts, like Portland, counts
              in each.
            </p>
          </>
        )}
      </section>

      <section>
        <h3>Overlays</h3>
        <Switch
          label="County lines"
          checked={state.showCountyLines}
          disabled={!countiesAvailable || state.level === "county"}
          hint={state.level === "county" ? "Already shown at this unit" : undefined}
          onChange={(v) => set({ showCountyLines: v })}
        />
        <Switch
          label="Unorganized territory"
          badge="42"
          checked={state.showUnorganized}
          hint="No town government, so no selectboard to cover"
          onChange={(v) => set({ showUnorganized: v })}
        />
      </section>

      <section>
        <h3>Background</h3>
        <div className="select-wrap">
          <select
            value={state.basemap}
            onChange={(e) => set({ basemap: e.target.value })}
            aria-label="Basemap"
          >
            {BASEMAPS.map((b) => (
              <option key={b.id} value={b.id}>
                {b.label}
              </option>
            ))}
          </select>
        </div>
        <p className="hint">{basemapById(state.basemap).note}</p>
      </section>

      <section>
        <h3>
          Opacity <span className="value">{Math.round(state.opacity * 100)}%</span>
        </h3>
        <input
          className="range"
          type="range"
          min={0.25}
          max={1}
          step={0.05}
          value={state.opacity}
          onChange={(e) => set({ opacity: Number(e.target.value) })}
          aria-label="Data layer opacity"
          style={{ ["--fill" as string]: `${((state.opacity - 0.25) / 0.75) * 100}%` }}
        />
      </section>
    </div>
  );
}

interface SwitchProps {
  label: string;
  checked: boolean;
  onChange: (value: boolean) => void;
  disabled?: boolean;
  badge?: string;
  hint?: string;
}

function Switch({ label, checked, onChange, disabled, badge, hint }: SwitchProps) {
  return (
    <label className={`switch-row${disabled ? " is-disabled" : ""}`} title={hint}>
      <span className="switch-label">
        {label}
        {badge && <em>{badge}</em>}
      </span>
      <span className="switch">
        <input
          type="checkbox"
          checked={checked}
          disabled={disabled}
          onChange={(e) => onChange(e.target.checked)}
        />
        <span className="track" />
      </span>
    </label>
  );
}

export const DEFAULT_LAYER_STATE: LayerState = {
  level: "town",
  chamber: "house",
  basemap: "light",
  showCountyLines: false,
  showUnorganized: false,
  opacity: 0.85,
};
