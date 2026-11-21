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
  _note?: string;
};

export type GripSettings = {
  pen_diameter: number;
  outer_diameter: number;
  top_diameter: number | null;
  grooves: Groove[];
  _capture_notes?: string[];
  [key: string]: unknown;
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
  approvedSettings: GripSettings | null;
  stlURL: string | null;
  approvedStlURL: string | null;
};

async function getJSON<T>(path: string): Promise<T> {
  const res = await fetch(`${API_URL}${path}`, { cache: "no-store" });
  if (!res.ok) throw new Error(`${res.status} ${res.statusText} from ${path}`);
  return res.json();
}

export const fetchGrips = () => getJSON<{ grips: GripListItem[] }>("/grips").then((r) => r.grips);
export const fetchGrip = (id: string) => getJSON<GripDetail>(`/grips/${id}`);
export const fileURL = (path: string) => `${API_URL}${path}`;
