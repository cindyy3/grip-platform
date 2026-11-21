"use client";

// One grip's page content: 3D view, measurements and notes. Adjustment
// sliders come next. (page.tsx reads the id from the URL.)

import dynamic from "next/dynamic";
import Link from "next/link";
import { useEffect, useState } from "react";
import { FINGERS, fetchGrip, fileURL, type GripDetail } from "@/lib/api";
import { MethodChip, formatDate } from "../../components";

// The 3D viewer only runs in the browser (it needs WebGL), so skip it on the server.
const GripViewer = dynamic(() => import("./GripViewer"), {
  ssr: false,
  loading: () => <div className="h-[420px] w-full animate-pulse rounded-xl border bg-neutral-100 dark:bg-neutral-900" />,
});

export default function GripView({ id }: { id: string }) {
  const [grip, setGrip] = useState<GripDetail | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;   // ignore a slow response if the page has moved on
    (async () => {
      try {
        const g = await fetchGrip(id);
        if (!cancelled) setGrip(g);
      } catch (e) {
        if (!cancelled) setError((e as Error).message);
      }
    })();
    return () => { cancelled = true; };
  }, [id]);

  return (
    <main className="mx-auto w-full max-w-4xl px-6 py-10">
      <Link href="/" className="text-sm text-neutral-500 hover:underline">← All grips</Link>
      {error && <p className="mt-6 text-sm text-red-600">{error}</p>}
      {grip && (
        <>
          <h1 className="mt-4 text-2xl font-semibold">{formatDate(grip.createdAt)}</h1>
          {grip.summary && (
            <div className="mt-3 flex flex-wrap gap-1.5">
              {FINGERS.map((f) => <MethodChip key={f} finger={f} method={grip.summary!.methods[f]} />)}
            </div>
          )}

          <div className="mt-6">
            {grip.stlURL ? (
              <>
                <GripViewer stlURL={fileURL(grip.stlURL)} shape={grip.fitted} methods={grip.summary?.methods} />
                <p className="mt-2 text-xs text-neutral-500">
                  Drag to rotate, scroll to zoom. Dots mark each finger groove: green = measured in 3D,
                  blue = 2D, orange = estimated. The dark see-through rod is the pen.
                  {` ${grip.fitted.lengthMM.toFixed(0)} mm long, ${grip.fitted.outerDiameter} mm thick.`}
                </p>
              </>
            ) : (
              <p className="text-sm text-red-600">No 3D model: this design failed the generator&apos;s checks.</p>
            )}
          </div>

          <h2 className="mt-8 font-medium">Grooves</h2>
          <table className="mt-2 w-full text-sm">
            <thead className="text-left text-neutral-500">
              <tr><th className="py-1">Finger</th><th>Height</th><th>Angle</th><th>Tilt</th><th>Depth</th></tr>
            </thead>
            <tbody>
              {grip.settings.grooves.map((g, i) => (
                <tr key={i} className="border-t">
                  <td className="py-1.5 capitalize">{g._note ?? FINGERS[i]}</td>
                  <td>{g.height.toFixed(1)} mm</td>
                  <td>{Math.round(g.angle)}°</td>
                  <td>{Math.round(g.tilt)}°</td>
                  <td>{g.depth} mm</td>
                </tr>
              ))}
            </tbody>
          </table>

          {grip.summary?.notes && grip.summary.notes.length > 0 && (
            <>
              <h2 className="mt-8 font-medium">Notes</h2>
              <ul className="mt-2 list-disc space-y-1 pl-5 text-sm text-neutral-600 dark:text-neutral-300">
                {grip.summary.notes.map((n, i) => <li key={i}>{n}</li>)}
              </ul>
            </>
          )}

          {grip.stlURL && (
            <a href={fileURL(grip.stlURL)} className="mt-8 inline-block rounded-lg border px-3 py-1.5 text-sm hover:bg-neutral-100 dark:hover:bg-neutral-800">
              Download STL
            </a>
          )}
          <p className="mt-8 text-sm text-neutral-400">Adjustment sliders come in the next step.</p>
        </>
      )}
    </main>
  );
}
