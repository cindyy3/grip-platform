// Talking to the grip backend (backend/main.py).
// Set NEXT_PUBLIC_API_URL in .env.local if the backend isn't on localhost:8000.

export const API_URL = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";

export type Method = "3d" | "2d" | "estimated";
export const FINGERS = ["Thumb", "Index", "Middle"] as const;

export type GripListItem = {
  id: string;
  kind: "capture" | "sweep";
  createdAt: string;
  methods: Record<string, Method> | null; // null for grips made before summaries existed
  gripLengthMM: number | null;
  problems: string[];
  approved: boolean;
  stlURL: string | null;
};

export type Groove = {
  height: number;
  angle: number;
  depth: number;
  width: number;
  length: number;
  tilt: number;
  enabled?: boolean;      // false = no groove for this finger (missing = on)
  _note?: string;
};

export type GripSettings = {
  pen_diameter: number;
  interference: number;   // how much smaller the hole is than the pen (mm); TPU stretches onto it
  outer_diameter: number;
  top_diameter: number | null;
  pen_taper_length?: number | null; // mm from the pen's point to where the barrel goes straight
  grooves: Groove[];
  _capture_notes?: string[];
  [key: string]: unknown;
};

/** Where things are on the built grip (the STL's coordinates: Z=0 at the grip's
 * bottom, along the pen, in mm). From the backend's fitted_shape(). */
export type FittedShape = {
  lengthMM: number;
  gripStartMM?: number;   // where the grip's bottom sits, mm from the pen's point
  shiftedUpMM?: number;   // how far all grooves moved up to clear the pen's nose cone
  outerDiameter: number;
  topDiameter: number;
  penDiameter: number;
  grooves: { height: number; angle: number; depth: number; width: number; length: number; tilt: number; enabled: boolean }[];
};

export type GripDetail = {
  id: string;
  createdAt: string;
  summary: {
    kind: string;
    methods: Record<string, Method>;
    notes: string[];
    problems: string[];
    gripLengthMM: number;
  } | null;
  settings: GripSettings;
  fitted: FittedShape;
  approvedSettings: GripSettings | null;
  approvedFitted: FittedShape | null;
  stlURL: string | null;
  approvedStlURL: string | null;
};

async function getJSON<T>(path: string): Promise<T> {
  const res = await fetch(`${API_URL}${path}`, { cache: "no-store" });
  if (!res.ok) throw new Error(`${res.status} ${res.statusText} from ${path}`);
  return res.json();
}

export type PreviewResult = {
  problems: string[];
  gripLengthMM: number;
  startFromTipMM: number;
  stlURL: string | null;      // null when the design fails the checks
  fitted: FittedShape;
  cached: boolean;
};

/** Check + build adjusted settings without saving them (backend caches by settings). */
export async function previewGrip(id: string, settings: GripSettings): Promise<PreviewResult> {
  const res = await fetch(`${API_URL}/grips/${id}/preview`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(settings),
  });
  if (!res.ok) {
    const body = await res.json().catch(() => null);
    throw new Error(typeof body?.detail === "string" ? body.detail : `${res.status} ${res.statusText}`);
  }
  return res.json();
}

/** Save settings as the grip's approved design (the backend builds its STL).
 * Fails with the problems listed if the design doesn't pass the checks. */
export async function approveGrip(id: string, settings: GripSettings): Promise<{ stlURL: string }> {
  const res = await fetch(`${API_URL}/grips/${id}/approve`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(settings),
  });
  if (!res.ok) {
    const body = await res.json().catch(() => null);
    const detail = body?.detail;
    throw new Error(Array.isArray(detail?.problems) ? detail.problems.join("; ")
      : typeof detail === "string" ? detail : `${res.status} ${res.statusText}`);
  }
  return res.json();
}

export const fetchGrips = () => getJSON<{ grips: GripListItem[] }>("/grips").then((r) => r.grips);
export const fetchGrip = (id: string) => getJSON<GripDetail>(`/grips/${id}`);
export const fileURL = (path: string) => `${API_URL}${path}`;
