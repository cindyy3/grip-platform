"use client";

// Sliders for adjusting a grip design. Works on a copy of the settings ("draft");
// the parent sends the draft to the backend for a preview.

import { FINGERS, type GripSettings } from "@/lib/api";

function Slider({ label, value, min, max, step, unit, changed, onChange }: {
  label: string;
  value: number;
  min: number;
  max: number;
  step: number;
  unit: string;
  changed: boolean;
  onChange: (v: number) => void;
}) {
  return (
    <label className="block">
      <div className="flex justify-between text-xs">
        <span className="text-neutral-600 dark:text-neutral-300">
          {label}
          {changed && <span className="ml-1 text-amber-600" title="changed from the measured value">●</span>}
        </span>
        <span className="tabular-nums">{Number.isInteger(step) ? Math.round(value) : value.toFixed(1)}{unit}</span>
      </div>
      <input type="range" className="w-full accent-emerald-600" min={min} max={max} step={step}
             value={value} onChange={(e) => onChange(Number(e.target.value))} />
    </label>
  );
}

export default function AdjustPanel({ draft, original, onChange }: {
  draft: GripSettings;
  original: GripSettings;
  onChange: (next: GripSettings) => void;
}) {
  // small helpers that return an updated copy (never mutate the draft)
  const set = (key: keyof GripSettings, value: unknown) => onChange({ ...draft, [key]: value });
  const setGroove = (i: number, key: string, value: number) =>
    onChange({ ...draft, grooves: draft.grooves.map((g, j) => (j === i ? { ...g, [key]: value } : g)) });

  const tapered = draft.top_diameter != null;

  return (
    <div className="space-y-6">
      <section className="space-y-3">
        <h3 className="text-sm font-medium">Grip</h3>
        <Slider label="Thickness (bottom)" unit=" mm" min={14} max={34} step={0.5}
                value={draft.outer_diameter} changed={draft.outer_diameter !== original.outer_diameter}
                onChange={(v) => set("outer_diameter", v)} />
        <label className="flex items-center gap-2 text-xs text-neutral-600 dark:text-neutral-300">
          <input type="checkbox" checked={tapered}
                 onChange={(e) => set("top_diameter", e.target.checked ? draft.outer_diameter - 2 : null)} />
          Taper toward the top
        </label>
        {tapered && (
          <Slider label="Thickness (top)" unit=" mm" min={14} max={34} step={0.5}
                  value={draft.top_diameter!} changed={draft.top_diameter !== original.top_diameter}
                  onChange={(v) => set("top_diameter", v)} />
        )}
      </section>

      {draft.grooves.map((g, i) => {
        const o = original.grooves[i];
        return (
          <section key={i} className="space-y-3">
            <h3 className="text-sm font-medium">{FINGERS[i] ?? `Groove ${i + 1}`} groove</h3>
            <Slider label="Height from pen tip" unit=" mm" min={0} max={80} step={0.5}
                    value={g.height} changed={g.height !== o?.height} onChange={(v) => setGroove(i, "height", v)} />
            <Slider label="Angle around pen" unit="°" min={0} max={359} step={1}
                    value={((g.angle % 360) + 360) % 360} changed={g.angle !== o?.angle}
                    onChange={(v) => setGroove(i, "angle", v)} />
            <Slider label="Tilt (0 = along pen)" unit="°" min={-90} max={90} step={1}
                    value={g.tilt} changed={g.tilt !== o?.tilt} onChange={(v) => setGroove(i, "tilt", v)} />
            <Slider label="Depth" unit=" mm" min={0.5} max={6} step={0.1}
                    value={g.depth} changed={g.depth !== o?.depth} onChange={(v) => setGroove(i, "depth", v)} />
          </section>
        );
      })}
    </div>
  );
}
