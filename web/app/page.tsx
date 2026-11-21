"use client";

// Grip list: every capture/sweep the backend has turned into a grip, newest first.

import Link from "next/link";
import { useEffect, useState } from "react";
import { FINGERS, fetchGrips, fileURL, type GripListItem } from "@/lib/api";
import { MethodChip, formatDate } from "./components";

export default function GripList() {
  const [grips, setGrips] = useState<GripListItem[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [reloadKey, setReloadKey] = useState(0);   // bump to reload the list

  useEffect(() => {
    let cancelled = false;   // ignore a slow response if a newer reload started
    (async () => {
      try {
        const list = await fetchGrips();
        if (!cancelled) { setGrips(list); setError(null); }
      } catch (e) {
        if (!cancelled) setError(`Couldn't reach the backend (${(e as Error).message}). Is \`python -m backend.main\` running?`);
      }
    })();
    return () => { cancelled = true; };
  }, [reloadKey]);

  return (
    <main className="mx-auto w-full max-w-4xl px-6 py-10">
      <header className="mb-8 flex items-end justify-between">
        <div>
          <h1 className="text-2xl font-semibold">Grips</h1>
          <p className="text-sm text-neutral-500">Designs made from the GripCapture app, newest first.</p>
        </div>
        <button onClick={() => setReloadKey((k) => k + 1)} className="rounded-lg border px-3 py-1.5 text-sm hover:bg-neutral-100 dark:hover:bg-neutral-800">
          Refresh
        </button>
      </header>

      {error && <p className="rounded-lg bg-red-50 p-4 text-sm text-red-700 dark:bg-red-950 dark:text-red-200">{error}</p>}
      {!error && grips === null && <p className="text-sm text-neutral-500">Loading…</p>}
      {grips?.length === 0 && <p className="text-sm text-neutral-500">No grips yet. Send a capture or sweep from the app.</p>}

      <ul className="space-y-3">
        {grips?.map((g) => (
          <li key={g.id}>
            <Link href={`/grips/${g.id}`}
                  className="block rounded-xl border p-4 transition hover:border-neutral-400 hover:shadow-sm">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex items-center gap-2">
                  <span className="font-medium">{formatDate(g.createdAt)}</span>
                  <span className="rounded bg-neutral-100 px-1.5 py-0.5 text-xs text-neutral-600 dark:bg-neutral-800 dark:text-neutral-300">
                    {g.kind === "sweep" ? "3D sweep" : "Quick capture"}
                  </span>
                  {g.approved && <span className="text-xs font-medium text-emerald-600">✓ approved</span>}
                </div>
                <span className="text-sm text-neutral-500">
                  {g.gripLengthMM != null ? `${Math.round(g.gripLengthMM)} mm long` : ""}
                </span>
              </div>
              <div className="mt-3 flex flex-wrap gap-1.5">
                {g.methods
                  ? FINGERS.map((f) => <MethodChip key={f} finger={f} method={g.methods![f]} />)
                  : <span className="text-xs text-neutral-400">made before per-finger info was saved</span>}
              </div>
              {g.problems.length > 0 && (
                <p className="mt-2 text-xs text-red-600">{g.problems.join("; ")}</p>
              )}
              {g.stlURL && (
                <span className="mt-2 inline-block text-xs text-neutral-500"
                      onClick={(e) => { e.preventDefault(); window.open(fileURL(g.stlURL!)); }}>
                  Download STL ↓
                </span>
              )}
            </Link>
          </li>
        ))}
      </ul>
    </main>
  );
}
