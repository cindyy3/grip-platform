// Small pieces shared by the dashboard pages.
import type { Method } from "@/lib/api";

const METHOD_STYLE: Record<Method, string> = {
  "3d": "bg-emerald-100 text-emerald-800 dark:bg-emerald-900/50 dark:text-emerald-200",
  "2d": "bg-sky-100 text-sky-800 dark:bg-sky-900/50 dark:text-sky-200",
  estimated: "bg-amber-100 text-amber-800 dark:bg-amber-900/50 dark:text-amber-200",
};

const METHOD_LABEL: Record<Method, string> = { "3d": "3D", "2d": "2D", estimated: "estimated" };

/** "Thumb · 3D" chip, colored by how the finger was measured. */
export function MethodChip({ finger, method }: { finger: string; method: Method }) {
  return (
    <span className={`rounded-full px-2 py-0.5 text-xs font-medium ${METHOD_STYLE[method]}`}>
      {finger} · {METHOD_LABEL[method]}
    </span>
  );
}

export function formatDate(iso: string) {
  return new Date(iso).toLocaleString(undefined, {
    month: "short", day: "numeric", hour: "numeric", minute: "2-digit",
  });
}
