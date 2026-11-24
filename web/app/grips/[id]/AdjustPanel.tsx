"use client";

// Sliders for adjusting a grip design. Works on a copy of the settings ("draft");
// the parent sends the draft to the backend for a preview.

import { FINGERS, type GripSettings } from "@/lib/api";

// Hole fit: the hole is made this much smaller than the pen, so soft TPU stretches
// on and holds. "Looser" is handy as a backup print in case the first is too tight.
const FITS = [
  { label: "Snug", interference: 0.6 },
  { label: "Looser", interference: 0.3 },
];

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
  const setGroove = (i: number, key: string, value: number | boolean) =>
    onChange({ ...draft, grooves: draft.grooves.map((g, j) => (j === i ? { ...g, [key]: value } : g)) });

  const tapered = draft.top_diameter != null;
  const hole = draft.pen_diameter - draft.interference;

  return (
    <div className="space-y-6">
      <section className="space-y-3">
        <h3 className="text-sm font-medium">Pen</h3>
        <Slider label="Pen diameter" unit=" mm" min={6} max={14} step={0.1}
                value={draft.pen_diameter} changed={draft.pen_diameter !== original.pen_diameter}
                onChange={(v) => set("pen_diameter", Math.round(v * 10) / 10)} />
        <Slider label="Nose cone length (point → straight barrel)" unit=" mm" min={0} max={40} step={0.5}
                value={draft.pen_taper_length ?? 0}
                changed={(draft.pen_taper_length ?? 0) !== (original.pen_taper_length ?? 0)}
                onChange={(v) => set("pen_taper_length", v)} />
        <div>
          <div className="flex justify-between text-xs text-neutral-600 dark:text-neutral-300">
            <span>
              Fit (for TPU)
              {draft.interference !== original.interference && <span className="ml-1 text-amber-600">●</span>}
            </span>
            <span className="tabular-nums">hole {hole.toFixed(1)} mm</span>
          </div>
          <div className="mt-1 grid grid-cols-2 gap-1">
            {FITS.map((f) => (
              <button key={f.label} type="button" onClick={() => set("interference", f.interference)}
                      className={`rounded-md border px-2 py-1 text-xs ${draft.interference === f.interference
                        ? "border-emerald-600 bg-emerald-50 text-emerald-800 dark:bg-emerald-950 dark:text-emerald-200"
                        : "hover:bg-neutral-100 dark:hover:bg-neutral-800"}`}>
                {f.label} (−{f.interference} mm)
              </button>
            ))}
          </div>
        </div>
      </section>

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
        const on = g.enabled !== false;
        return (
          <section key={i} className="space-y-3">
            <div className="flex items-center justify-between">
              <h3 className="text-sm font-medium">{FINGERS[i] ?? `Groove ${i + 1}`} groove</h3>
              <label className="flex items-center gap-1.5 text-xs text-neutral-600 dark:text-neutral-300">
                <input type="checkbox" checked={on} onChange={(e) => setGroove(i, "enabled", e.target.checked)} />
                Groove
                {on !== (o?.enabled !== false) && <span className="text-amber-600">●</span>}
              </label>
            </div>
            {!on && (
              <p className="text-xs text-neutral-500">
                No groove. Use this when the finger doesn&apos;t touch the pen (e.g. a thumb resting on the index finger).
              </p>
            )}
            {on && <>
            <Slider label="Height from pen tip" unit=" mm" min={0} max={80} step={0.5}
                    value={g.height} changed={g.height !== o?.height} onChange={(v) => setGroove(i, "height", v)} />
            <Slider label="Angle around pen" unit="°" min={0} max={359} step={1}
                    value={((g.angle % 360) + 360) % 360} changed={g.angle !== o?.angle}
                    onChange={(v) => setGroove(i, "angle", v)} />
            <Slider label="Tilt (0 = along pen)" unit="°" min={-90} max={90} step={1}
                    value={g.tilt} changed={g.tilt !== o?.tilt} onChange={(v) => setGroove(i, "tilt", v)} />
            <Slider label="Depth" unit=" mm" min={0.5} max={6} step={0.1}
                    value={g.depth} changed={g.depth !== o?.depth} onChange={(v) => setGroove(i, "depth", v)} />
            </>}
          </section>
        );
      })}
    </div>
  );
}
