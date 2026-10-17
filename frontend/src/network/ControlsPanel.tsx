/**
 * Network controls: toggles, and the sub-toggles that open beneath them.
 *
 * Every section follows one pattern so the panel reads at a glance: a header
 * switch that turns the layer on, and - only while it is on - a nested group
 * of finer controls, indented on a guide line. Turning a layer off collapses
 * its sub-toggles but remembers them, so turning it back on restores the view.
 *
 * Every control is a real checkbox, radio or range input underneath its
 * styling, so keyboard and screen-reader use work as on unstyled controls.
 */

import { useMemo, useState, type ReactNode } from "react";

import type { NetworkData, StoryScope } from "../api/types";
import {
  DEFAULT_CONTROLS,
  type FacetCounts,
  NODE_COLOURS,
  type NetworkControls,
  SCOPES,
  SCOPE_LABEL,
} from "./graph";

interface Props {
  data: NetworkData | null;
  controls: NetworkControls;
  /** What each outlet and topic choice would show, under the other filters. */
  facets: FacetCounts | null;
  onChange: (next: NetworkControls) => void;
  header: ReactNode;
}

function Switch({
  checked,
  onChange,
  label,
}: {
  checked: boolean;
  onChange: (value: boolean) => void;
  label: string;
}) {
  return (
    <label className="nw-switch">
      <input type="checkbox" checked={checked} onChange={(e) => onChange(e.target.checked)} />
      <span className="nw-switch-track" aria-hidden="true" />
      <span className="nw-sr">{label}</span>
    </label>
  );
}

function Chip({
  on,
  onToggle,
  children,
  swatch,
}: {
  on: boolean;
  onToggle: () => void;
  children: ReactNode;
  swatch?: string;
}) {
  return (
    <button
      type="button"
      className={`nw-chip${on ? " is-on" : ""}`}
      aria-pressed={on}
      onClick={onToggle}
    >
      {swatch && <i style={{ background: swatch }} />}
      {children}
    </button>
  );
}

function Segmented<T extends string>({
  value,
  options,
  onChange,
  label,
}: {
  value: T;
  options: { value: T; label: string }[];
  onChange: (value: T) => void;
  label: string;
}) {
  return (
    <div className="nw-segmented" role="radiogroup" aria-label={label}>
      {options.map((option) => (
        <label key={option.value} className={value === option.value ? "is-on" : ""}>
          <input
            type="radio"
            checked={value === option.value}
            onChange={() => onChange(option.value)}
          />
          {option.label}
        </label>
      ))}
    </div>
  );
}

function Section({
  title,
  hint,
  on,
  onToggle,
  children,
}: {
  title: string;
  hint?: string;
  on?: boolean;
  onToggle?: (value: boolean) => void;
  children: ReactNode;
}) {
  const open = on ?? true;
  return (
    <section className={`nw-section${open ? "" : " is-off"}`}>
      <header>
        <div>
          <h3>{title}</h3>
          {hint && <p>{hint}</p>}
        </div>
        {onToggle && <Switch checked={open} onChange={onToggle} label={title} />}
      </header>
      {open && <div className="nw-sub">{children}</div>}
    </section>
  );
}

function SubRow({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="nw-subrow">
      <span>{label}</span>
      {children}
    </div>
  );
}

export function ControlsPanel({ data, controls, facets, onChange, header }: Props) {
  const [outletListOpen, setOutletListOpen] = useState(false);
  const set = (patch: (draft: NetworkControls) => void) => {
    const next: NetworkControls = structuredClone(controls);
    patch(next);
    onChange(next);
  };

  const counties = useMemo(
    () =>
      (data?.places ?? [])
        .filter((p) => p.kind === "county")
        .map((p) => ({ geoid: p.geoid, name: p.name.replace(/ County$/, "") }))
        .sort((a, b) => a.name.localeCompare(b.name)),
    [data],
  );
  const outlets = data?.outlets ?? [];
  const topics = data?.topics ?? [];
  // Each count is what that choice shows under every other filter: the same
  // distinct stories the graph, map, table and topics count once it is on.
  const shownTopics = topics.filter((t) => !controls.hiddenTopics.includes(t.id)).length;

  return (
    <aside className="nw-panel">
      {header}

      <div className="nw-scroll">
        <Section
          title="Outlets"
          hint="Newsrooms in Media Cloud's Maine collection"
          on={controls.outlets.on}
          onToggle={(on) => set((c) => void (c.outlets.on = on))}
        >
          <SubRow label="Reach">
            <div className="nw-chips">
              <Chip
                on={controls.outlets.statewide}
                swatch={NODE_COLOURS.statewide}
                onToggle={() => set((c) => void (c.outlets.statewide = !c.outlets.statewide))}
              >
                Statewide
              </Chip>
              <Chip
                on={controls.outlets.local}
                swatch={NODE_COLOURS.local}
                onToggle={() => set((c) => void (c.outlets.local = !c.outlets.local))}
              >
                Local
              </Chip>
            </div>
          </SubRow>
          <button
            type="button"
            className="nw-disclosure"
            aria-expanded={outletListOpen}
            onClick={() => setOutletListOpen((open) => !open)}
          >
            <span className={`nw-caret${outletListOpen ? " is-open" : ""}`} aria-hidden="true" />
            Individual outlets
            <em>
              {outlets.length - controls.outlets.hidden.length}/{outlets.length}
            </em>
          </button>
          {outletListOpen && (
            <div className="nw-list">
              <div className="nw-list-actions">
                <button type="button" onClick={() => set((c) => void (c.outlets.hidden = []))}>
                  All
                </button>
                <button
                  type="button"
                  onClick={() => set((c) => void (c.outlets.hidden = outlets.map((o) => o.domain)))}
                >
                  None
                </button>
              </div>
              {outlets.map((outlet) => {
                const shown = !controls.outlets.hidden.includes(outlet.domain);
                return (
                  <label key={outlet.domain} className="nw-check">
                    <input
                      type="checkbox"
                      checked={shown}
                      onChange={() =>
                        set((c) => {
                          c.outlets.hidden = shown
                            ? [...c.outlets.hidden, outlet.domain]
                            : c.outlets.hidden.filter((d) => d !== outlet.domain);
                        })
                      }
                    />
                    <i
                      style={{
                        background:
                          outlet.reach === "statewide"
                            ? NODE_COLOURS.statewide
                            : NODE_COLOURS.local,
                      }}
                    />
                    <span>{outlet.domain}</span>
                    <em>{facets?.outlets.get(outlet.id) ?? 0}</em>
                  </label>
                );
              })}
            </div>
          )}
        </Section>

        <Section
          title="Places"
          hint="Towns and counties the stories are about"
          on={controls.places.on}
          onToggle={(on) => set((c) => void (c.places.on = on))}
        >
          <SubRow label="Towns">
            <Switch
              checked={controls.places.towns}
              onChange={(v) => set((c) => void (c.places.towns = v))}
              label="Towns"
            />
          </SubRow>
          {controls.places.towns && (
            <div className="nw-nested">
              <SubRow label="News deserts">
                <Switch
                  checked={controls.places.deserts}
                  onChange={(v) => set((c) => void (c.places.deserts = v))}
                  label="Show towns with no tagged story"
                />
              </SubRow>
              <SubRow label="Unorganized territory">
                <Switch
                  checked={controls.places.unorganized}
                  onChange={(v) => set((c) => void (c.places.unorganized = v))}
                  label="Unorganized territory"
                />
              </SubRow>
            </div>
          )}
          <SubRow label="County-wide stories">
            <Switch
              checked={controls.places.counties}
              onChange={(v) => set((c) => void (c.places.counties = v))}
              label="County-wide stories"
            />
          </SubRow>
        </Section>

        <Section title="Links" hint="A link is an outlet's stories about a place">
          <SubRow label="Tags">
            <Segmented
              label="Which tags make a link"
              value={controls.links.mentions ? "all" : "primary"}
              options={[
                { value: "primary", label: "Main subject" },
                { value: "all", label: "+ Mentions" },
              ]}
              onChange={(v) => set((c) => void (c.links.mentions = v === "all"))}
            />
          </SubRow>
          <div className="nw-subrow nw-range">
            <span>
              Minimum stories <strong>{controls.links.minStories}</strong>
            </span>
            <input
              type="range"
              min={1}
              max={10}
              value={controls.links.minStories}
              onChange={(e) => set((c) => void (c.links.minStories = Number(e.target.value)))}
            />
          </div>
          <div className="nw-subrow nw-stack">
            <span>Story scope</span>
            <div className="nw-chips">
              {SCOPES.map((scope: StoryScope) => (
                <Chip
                  key={scope}
                  on={controls.links.scopes[scope]}
                  onToggle={() => set((c) => void (c.links.scopes[scope] = !c.links.scopes[scope]))}
                >
                  {SCOPE_LABEL[scope]}
                </Chip>
              ))}
            </div>
          </div>
        </Section>

        <Section
          title="Topics"
          hint={
            topics.length === 0
              ? "What each story is mainly about"
              : `${shownTopics} of ${topics.length} · by each story's main topic`
          }
        >
          <div className="nw-list nw-topic-list">
            <div className="nw-list-actions">
              <button type="button" onClick={() => set((c) => void (c.hiddenTopics = []))}>
                All
              </button>
              <button
                type="button"
                onClick={() => set((c) => void (c.hiddenTopics = topics.map((t) => t.id)))}
              >
                None
              </button>
            </div>
            {topics.map((topic) => {
              const shown = !controls.hiddenTopics.includes(topic.id);
              return (
                <label key={topic.id} className="nw-check" title={topic.covers}>
                  <input
                    type="checkbox"
                    checked={shown}
                    onChange={() =>
                      set((c) => {
                        c.hiddenTopics = shown
                          ? [...c.hiddenTopics, topic.id]
                          : c.hiddenTopics.filter((t) => t !== topic.id);
                      })
                    }
                  />
                  <span>{topic.label}</span>
                  <em>{facets?.topics.get(topic.id) ?? 0}</em>
                </label>
              );
            })}
          </div>
        </Section>

        <Section
          title="Region"
          hint={
            controls.counties.length === 0
              ? "All 16 counties"
              : `${controls.counties.length} of 16 counties`
          }
        >
          <div className="nw-chips nw-county-chips">
            <Chip
              on={controls.counties.length === 0}
              onToggle={() => set((c) => void (c.counties = []))}
            >
              All
            </Chip>
            {counties.map((county) => {
              const on = controls.counties.includes(county.geoid);
              return (
                <Chip
                  key={county.geoid}
                  on={on}
                  onToggle={() =>
                    set((c) => {
                      c.counties = on
                        ? c.counties.filter((g) => g !== county.geoid)
                        : [...c.counties, county.geoid];
                    })
                  }
                >
                  {county.name}
                </Chip>
              );
            })}
          </div>
        </Section>

        <Section title="Appearance">
          <SubRow label="Colour by">
            <Segmented
              label="Colour nodes by"
              value={controls.look.colourBy}
              options={[
                { value: "type", label: "Type" },
                { value: "coverage", label: "Coverage" },
              ]}
              onChange={(v) => set((c) => void (c.look.colourBy = v))}
            />
          </SubRow>
          <SubRow label="Layout">
            <Segmented
              label="Layout"
              value={controls.look.layout}
              options={[
                { value: "force", label: "Organic" },
                { value: "circular", label: "Ring" },
              ]}
              onChange={(v) => set((c) => void (c.look.layout = v))}
            />
          </SubRow>
          <SubRow label="Labels">
            <Segmented
              label="Labels"
              value={controls.look.labels}
              options={[
                { value: "auto", label: "Auto" },
                { value: "all", label: "All" },
                { value: "off", label: "Off" },
              ]}
              onChange={(v) => set((c) => void (c.look.labels = v))}
            />
          </SubRow>
          <SubRow label="Glow">
            <Switch
              checked={controls.look.glow}
              onChange={(v) => set((c) => void (c.look.glow = v))}
              label="Glow"
            />
          </SubRow>
        </Section>

        <button type="button" className="nw-reset" onClick={() => onChange(DEFAULT_CONTROLS)}>
          Reset all
        </button>
      </div>
    </aside>
  );
}
