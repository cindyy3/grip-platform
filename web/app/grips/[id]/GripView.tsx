"use client";

// One grip's page: 3D view, adjustment sliders with live preview, approve and
// download, and notes. (page.tsx reads the id from the URL.)
//
// The sliders edit a copy of the settings (the "draft"). About half a second
// after the last change, the draft goes to the backend's /preview endpoint,
// which checks it and builds an STL; the viewer then shows that.

import dynamic from "next/dynamic";
import Link from "next/link";
import { useEffect, useMemo, useState } from "react";
import {
  FINGERS, approveGrip, fetchGrip, fileURL, previewGrip,
  type FittedShape, type GripDetail, type GripSettings, type PreviewResult,
} from "@/lib/api";
import { MethodChip, formatDate } from "../../components";
import AdjustPanel from "./AdjustPanel";

// The 3D viewer only runs in the browser (it needs WebGL), so skip it on the server.
const GripViewer = dynamic(() => import("./GripViewer"), {
  ssr: false,
  loading: () => <div className="h-[420px] w-full animate-pulse rounded-xl border bg-neutral-100 dark:bg-neutral-900" />,
});

const PREVIEW_DELAY_MS = 450;

const clone = <T,>(x: T): T => JSON.parse(JSON.stringify(x));
const same = (a: unknown, b: unknown) => JSON.stringify(a) === JSON.stringify(b);

export default function GripView({ id }: { id: string }) {
  const [grip, setGrip] = useState<GripDetail | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [draft, setDraft] = useState<GripSettings | null>(null);
  const [preview, setPreview] = useState<PreviewResult | null>(null);
  const [previewError, setPreviewError] = useState<string | null>(null);
  const [pending, setPending] = useState(false);
  // last preview that actually built, so the viewer keeps showing something
  // while a design with problems is on the sliders
  const [lastGood, setLastGood] = useState<{ stlURL: string; fitted: FittedShape } | null>(null);
  const [approving, setApproving] = useState(false);
  const [approveMessage, setApproveMessage] = useState<{ ok: boolean; text: string } | null>(null);

  // Load the grip. Sliders start from the approved design if there is one.
  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const g = await fetchGrip(id);
        if (cancelled) return;
        setGrip(g);
        setDraft(clone(g.approvedSettings ?? g.settings));
      } catch (e) {
        if (!cancelled) setError((e as Error).message);
      }
    })();
    return () => { cancelled = true; };
  }, [id]);

  const start = grip ? (grip.approvedSettings ?? grip.settings) : null;   // what the sliders started from
  const edited = draft != null && start != null && !same(draft, start);

  // Preview the draft shortly after the last slider change.
  useEffect(() => {
    if (!edited || !draft) return;
    let cancelled = false;
    const timer = setTimeout(async () => {
      try {
        const result = await previewGrip(id, draft);
        if (cancelled) return;
        setPreview(result);
        setPreviewError(null);
        if (result.stlURL) setLastGood({ stlURL: result.stlURL, fitted: result.fitted });
      } catch (e) {
        if (!cancelled) setPreviewError((e as Error).message);
      } finally {
        if (!cancelled) setPending(false);
      }
    }, PREVIEW_DELAY_MS);
    return () => { cancelled = true; clearTimeout(timer); };
  }, [draft, edited, id]);

  const onChange = (next: GripSettings) => {
    setDraft(next);
    setPending(start != null && !same(next, start));   // back to the start = nothing to preview
    setApproveMessage(null);
  };

  // Approve the current slider values. Re-approving replaces the earlier approved design;
  // the original measured design is never changed.
  const onApprove = async () => {
    if (!draft) return;
    setApproving(true);
    setApproveMessage(null);
    try {
      await approveGrip(id, draft);
      const g = await fetchGrip(id);
      setGrip(g);
      setDraft(clone(g.approvedSettings ?? g.settings));
      setPreview(null);
      setLastGood(null);
      setApproveMessage({ ok: true, text: "Approved. The approved STL is ready to download and print." });
    } catch (e) {
      setApproveMessage({ ok: false, text: `Couldn't approve: ${(e as Error).message}` });
    } finally {
      setApproving(false);
    }
  };

  // Approving again overwrites <id>.approved.stl, so add the approval time to the
  // link; otherwise the browser (and the 3D viewer) would keep showing the old file.
  const approvedVersion = typeof grip?.approvedSettings?._approved_at === "string"
    ? `?v=${encodeURIComponent(grip.approvedSettings._approved_at)}` : "";

  // What the viewer shows: the saved design until something is changed, then the latest preview.
  const shown = useMemo(() => {
    if (!grip) return null;
    const saved = grip.approvedStlURL
      ? { stlURL: grip.approvedStlURL + approvedVersion, fitted: grip.approvedFitted ?? grip.fitted }
      : grip.stlURL ? { stlURL: grip.stlURL, fitted: grip.fitted } : null;
    if (!edited) return saved;
    return lastGood ?? saved;
  }, [grip, edited, lastGood, approvedVersion]);

  const problems = edited ? (preview?.problems ?? []) : (grip?.summary?.problems ?? []);

  // Approve is allowed once the preview has caught up and the design passes the checks.
  // Unchanged + already approved = nothing new to approve.
  const canApprove = !approving && !pending && problems.length === 0 && !previewError
    && (edited ? preview?.stlURL != null : !grip?.approvedSettings);

  return (
    <main className="mx-auto w-full max-w-6xl px-6 py-10">
      <Link href="/" className="text-sm text-neutral-500 hover:underline">← All grips</Link>
      {error && <p className="mt-6 text-sm text-red-600">{error}</p>}
      {grip && draft && start && (
        <>
          <div className="mt-4 flex flex-wrap items-center gap-3">
            <h1 className="text-2xl font-semibold">{formatDate(grip.createdAt)}</h1>
            {grip.approvedSettings && <span className="text-sm font-medium text-emerald-600">✓ approved design</span>}
          </div>
          {grip.summary && (
            <div className="mt-3 flex flex-wrap gap-1.5">
              {FINGERS.map((f) => <MethodChip key={f} finger={f} method={grip.summary!.methods[f]} />)}
            </div>
          )}

          <div className="mt-6 grid gap-8 lg:grid-cols-[1fr_320px]">
            <div className="lg:sticky lg:top-6 lg:self-start">
              {shown ? (
                <GripViewer stlURL={fileURL(shown.stlURL)} shape={shown.fitted} methods={grip.summary?.methods} />
              ) : (
                <p className="text-sm text-red-600">No 3D model yet: this design fails the generator&apos;s checks.</p>
              )}
              <div className="mt-2 min-h-5 text-xs text-neutral-500">
                {pending ? "Updating preview…"
                  : edited && preview ? `Preview: ${preview.gripLengthMM.toFixed(0)} mm long${preview.cached ? " (cached)" : ""}`
                  : `${shown?.fitted.lengthMM.toFixed(0) ?? "?"} mm long, ${shown?.fitted.outerDiameter ?? "?"} mm thick. `
                    + "Drag to rotate, scroll to zoom. Dots: green = 3D, blue = 2D, orange = estimated."}
              </div>
              {shown && (shown.fitted.shiftedUpMM ?? 0) > 0.5 && (
                <p className="mt-1 text-xs text-amber-700 dark:text-amber-300">
                  All grooves moved up {shown.fitted.shiftedUpMM!.toFixed(0)} mm so the grip starts above the
                  pen&apos;s nose cone ({shown.fitted.gripStartMM!.toFixed(0)} mm from the point). Finger spacing is kept;
                  the height sliders still show where the fingers were measured.
                </p>
              )}
              {problems.length > 0 && (
                <div className="mt-2 rounded-lg bg-red-50 p-3 text-sm text-red-700 dark:bg-red-950 dark:text-red-200">
                  <p className="font-medium">This design can&apos;t be printed as is{edited && lastGood ? " (showing the last version that worked)" : ""}:</p>
                  <ul className="mt-1 list-disc pl-5">{problems.map((p, i) => <li key={i}>{p}</li>)}</ul>
                </div>
              )}
              {previewError && <p className="mt-2 text-sm text-red-600">Preview failed: {previewError}</p>}

              {grip.summary?.notes && grip.summary.notes.length > 0 && (
                <>
                  <h2 className="mt-8 font-medium">Measurement notes</h2>
                  <ul className="mt-2 list-disc space-y-1 pl-5 text-sm text-neutral-600 dark:text-neutral-300">
                    {grip.summary.notes.map((n, i) => <li key={i}>{n}</li>)}
                  </ul>
                </>
              )}
            </div>

            <aside className="rounded-xl border p-4">
              <div className="mb-4 flex items-center justify-between">
                <h2 className="font-medium">Adjust</h2>
                <button disabled={!edited}
                        onClick={() => { setDraft(clone(start)); setPending(false); }}
                        className="rounded-md border px-2 py-1 text-xs disabled:opacity-40">
                  Reset
                </button>
              </div>
              <AdjustPanel draft={draft} original={grip.settings} onChange={onChange} />
              <p className="mt-4 text-xs text-neutral-400">● marks values changed from what was measured.</p>

              <div className="mt-6 space-y-3 border-t pt-4">
                <button onClick={onApprove} disabled={!canApprove}
                        className="w-full rounded-lg bg-emerald-600 px-3 py-2 text-sm font-medium text-white hover:bg-emerald-700 disabled:cursor-not-allowed disabled:opacity-40">
                  {approving ? "Approving…"
                    : !edited && grip.approvedSettings ? "Approved ✓"
                    : grip.approvedSettings ? "Approve changes" : "Approve design"}
                </button>
                {!canApprove && !approving && (pending || problems.length > 0) && (
                  <p className="text-xs text-neutral-500">
                    {pending ? "Waiting for the preview…" : "Fix the problems above before approving."}
                  </p>
                )}
                {approveMessage && (
                  <p className={`text-xs ${approveMessage.ok ? "text-emerald-600" : "text-red-600"}`}>{approveMessage.text}</p>
                )}
                <div className="flex flex-col gap-1.5 text-sm">
                  {grip.approvedStlURL && (
                    <a href={fileURL(grip.approvedStlURL) + approvedVersion} className="font-medium text-emerald-700 hover:underline dark:text-emerald-400">
                      ↓ Download approved STL
                    </a>
                  )}
                  {grip.stlURL && (
                    <a href={fileURL(grip.stlURL)} className="text-neutral-500 hover:underline">
                      ↓ Download original (as measured)
                    </a>
                  )}
                </div>
              </div>
            </aside>
          </div>
        </>
      )}
    </main>
  );
}
