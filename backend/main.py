"""
Grip backend: receives captures from the GripCapture app, turns them into
grip designs, and serves the STL files.

Run from the repo root (venv active):
    python -m backend.main
It prints the address to type into the app (your Mac's address on the Wi-Fi).
Then open http://localhost:8000/docs to try the API in a browser.

Everything is saved under backend/data/ (kept out of git):
    data/captures/<id>.json   what the app sent (quick 2D capture)
    data/sweeps/<id>.json     what the app sent (3D sweep)
    data/grips/<id>.json      grip settings made from it
    data/grips/<id>.stl       the 3D model

Note: this listens on your whole Wi-Fi network with no login. Fine for
development at home; a hosted version would need logins and https.
"""

from datetime import datetime, timezone
from pathlib import Path
import hashlib
import json
import os
import re
import socket
import subprocess
import sys
import uuid

from fastapi import Body, FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse

# The generator code lives in ../generator (not an installed package), so make it importable.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "generator"))

from capture_to_grip import (  # noqa: E402
    FINGER_ORDER, capture_to_params, grip_start_from_tip, to_settings_dict, validate_capture,
)
from grip_generator import check, fit_length, generate, params_from_dict, params_to_dict, placement  # noqa: E402
from sweep3d import SCHEMA as SWEEP_SCHEMA  # noqa: E402
from sweep_measure import sweep_to_capture  # noqa: E402

app = FastAPI(title="Grip backend")

# Let the web dashboard (Next.js dev server on port 3000) call this API from the browser.
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:3000", "http://127.0.0.1:3000"],
    allow_methods=["*"],
    allow_headers=["*"],
)


def data_dir() -> Path:
    """Where files are saved. Override with the GRIP_DATA_DIR environment variable (tests do)."""
    return Path(os.environ.get("GRIP_DATA_DIR", Path(__file__).resolve().parent / "data"))


def new_id() -> str:
    """Sortable, unique id like 20261120-153012-a1b2c3."""
    return datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:6]


@app.get("/health")
def health():
    return {"ok": True}


@app.post("/captures")
def upload_capture(capture: dict = Body(...),
                   pen_diameter: float | None = Query(None, gt=3, lt=40,
                                                      description="pen diameter in mm")):
    """Save a capture, convert it to a grip, build the STL, and return a summary.

    A plain `def` (not async): FastAPI runs it in a worker thread, so a slow
    STL build doesn't freeze the server for other requests.
    """
    # Save first, so a capture that fails to convert can still be inspected later.
    capture_id = new_id()
    captures_dir = data_dir() / "captures"
    captures_dir.mkdir(parents=True, exist_ok=True)
    (captures_dir / f"{capture_id}.json").write_text(json.dumps(capture, indent=2))

    try:
        validate_capture(capture, source="upload")
        params, notes = capture_to_params(capture, pen_diameter)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=f"{e} (saved as capture {capture_id})")
    return build_grip(capture_id, capture, params, notes, kind="capture")


@app.post("/sweeps")
def upload_sweep(sweep: dict = Body(...),
                 pen_diameter: float | None = Query(None, gt=3, lt=40,
                                                    description="pen diameter in mm")):
    """Save a 3D sweep (with pen taps), measure the fingers in 3D (falling back to
    2D, then defaults), build the grip, and return a summary."""
    sweep_id = new_id()
    sweeps_dir = data_dir() / "sweeps"
    sweeps_dir.mkdir(parents=True, exist_ok=True)
    (sweeps_dir / f"{sweep_id}.json").write_text(json.dumps(sweep))

    try:
        if not isinstance(sweep, dict) or sweep.get("schema") != SWEEP_SCHEMA:
            raise ValueError(f"expected schema '{SWEEP_SCHEMA}'. Is this a GripCapture sweep?")
        if not sweep.get("frames"):
            raise ValueError("the sweep has no frames")
        capture, sweep_notes = sweep_to_capture(sweep)
        params, notes = capture_to_params(capture, pen_diameter)
    except (ValueError, KeyError, IndexError) as e:
        raise HTTPException(status_code=422, detail=f"{e} (saved as sweep {sweep_id})")
    return build_grip(sweep_id, capture, params, sweep_notes + notes, kind="sweep")


def build_grip(capture_id: str, capture: dict, params, notes: list[str], kind: str) -> dict:
    """Shared by /captures and /sweeps: save settings, build the STL, summarize."""
    grips_dir = data_dir() / "grips"
    grips_dir.mkdir(parents=True, exist_ok=True)
    (grips_dir / f"{capture_id}.json").write_text(
        json.dumps(to_settings_dict(params, capture, notes), indent=2))

    fitted = fit_length(params)
    problems = check(fitted)
    stl_path = grips_dir / f"{capture_id}.stl"
    if not problems:
        generate(params, str(stl_path))

    fingers = {f["finger"]: f for f in capture["fingers"]}
    estimated = [n for n in FINGER_ORDER
                 if fingers[n]["source"] != "measured" or any(n + ": estimated" in x for x in notes)]
    summary = {
        "id": capture_id,
        "kind": kind,
        # how each finger was measured: "3d", "2d" or "estimated"
        "methods": {n: ("estimated" if n in estimated else fingers[n].get("method", "2d"))
                    for n in FINGER_ORDER},
        "measured": [n for n in FINGER_ORDER if n not in estimated],
        "estimated": estimated,
        "notes": notes,
        "problems": problems,
        "gripLengthMM": round(fitted.length, 1),
        "startFromTipMM": round(grip_start_from_tip(params), 1) + 0.0,
        "stlURL": f"/grips/{capture_id}.stl" if not problems else None,
    }
    # Saved so the dashboard can list grips without recomputing anything.
    (grips_dir / f"{capture_id}.summary.json").write_text(json.dumps(summary, indent=2))
    return summary


@app.get("/captures")
def list_captures(limit: int = 20):
    """Most recent capture ids, newest first."""
    folder = data_dir() / "captures"
    ids = sorted((p.stem for p in folder.glob("*.json")), reverse=True) if folder.exists() else []
    return {"captures": ids[:limit]}


# Ids look like 20261120-235204-ecff9d. Checking the exact shape means a request
# can never name some other file (like ../../secret).
GRIP_ID = re.compile(r"^\d{8}-\d{6}-[0-9a-f]{6}$")
PREVIEW_KEY = re.compile(r"^[0-9a-f]{16}$")


@app.get("/grips/{name}.stl")
def download_stl(name: str):
    """The original grip (<id>.stl) or the approved one (<id>.approved.stl)."""
    grip_id = name.removesuffix(".approved")
    if not GRIP_ID.match(grip_id):
        raise HTTPException(status_code=400, detail="bad id")
    path = data_dir() / "grips" / f"{name}.stl"
    if not path.exists():
        raise HTTPException(status_code=404, detail="no STL for that id")
    return FileResponse(path, media_type="model/stl", filename=f"grip-{name}.stl")


# ---------- Dashboard ----------
# The web dashboard (web/) lists grips, shows them in 3D, and lets a therapist
# adjust a design, preview it, and approve it. Approved designs are saved next
# to the original (<id>.approved.json / .stl); the original is never changed.

def _grip_dir_for(grip_id: str) -> Path:
    if not GRIP_ID.match(grip_id):
        raise HTTPException(status_code=400, detail="bad id")
    grips_dir = data_dir() / "grips"
    if not (grips_dir / f"{grip_id}.json").exists():
        raise HTTPException(status_code=404, detail="no grip with that id")
    return grips_dir


def _created_at(grip_id: str) -> str:
    return datetime.strptime(grip_id[:15], "%Y%m%d-%H%M%S").replace(tzinfo=timezone.utc).isoformat()


def _read_json(path: Path) -> dict | None:
    return json.loads(path.read_text()) if path.exists() else None


@app.get("/grips")
def list_grips():
    """All grips, newest first, with what the dashboard's list needs."""
    grips_dir = data_dir() / "grips"
    items = []
    if grips_dir.exists():
        ids = sorted((p.stem for p in grips_dir.glob("*.json") if GRIP_ID.match(p.stem)), reverse=True)
        for grip_id in ids:
            summary = _read_json(grips_dir / f"{grip_id}.summary.json") or {}
            items.append({
                "id": grip_id,
                "kind": summary.get("kind", "capture"),
                "createdAt": _created_at(grip_id),
                "methods": summary.get("methods"),
                "gripLengthMM": summary.get("gripLengthMM"),
                "problems": summary.get("problems", []),
                "approved": (grips_dir / f"{grip_id}.approved.json").exists(),
                "stlURL": f"/grips/{grip_id}.stl" if (grips_dir / f"{grip_id}.stl").exists() else None,
            })
    return {"grips": items}


@app.get("/grips/{grip_id}")
def get_grip(grip_id: str):
    """One grip: its settings (the sliders start from these), notes, and files."""
    grips_dir = _grip_dir_for(grip_id)
    approved = _read_json(grips_dir / f"{grip_id}.approved.json")
    settings = _read_json(grips_dir / f"{grip_id}.json")
    return {
        "id": grip_id,
        "createdAt": _created_at(grip_id),
        "summary": _read_json(grips_dir / f"{grip_id}.summary.json"),
        "settings": settings,
        "fitted": fitted_shape(settings),
        "approvedFitted": fitted_shape(approved) if approved else None,
        "approvedSettings": approved,
        "stlURL": f"/grips/{grip_id}.stl" if (grips_dir / f"{grip_id}.stl").exists() else None,
        "approvedStlURL": f"/grips/{grip_id}.approved.stl" if approved else None,
    }


def fitted_shape(settings: dict) -> dict:
    """Where things end up on the built grip (the STL's own coordinates: Z=0 at
    the grip's bottom, along the pen). The viewer uses this to place the groove
    markers on the 3D model."""
    params = params_from_dict(settings)
    fitted = fit_length(params)
    start, shift = placement(params) if params.length is None else (0.0, 0.0)
    return {
        "lengthMM": round(fitted.length, 2),
        "gripStartMM": round(start, 2),      # where the grip's bottom sits, mm from the pen's point
        "shiftedUpMM": round(shift, 2),      # how far all grooves moved up to clear the nose cone
        "outerDiameter": fitted.outer_diameter,
        "topDiameter": fitted.top_diameter or fitted.outer_diameter,
        "penDiameter": fitted.pen_diameter,
        "grooves": [{"height": round(g.height, 2), "angle": g.angle, "depth": g.depth,
                     "width": g.width, "length": g.length, "tilt": g.tilt, "enabled": g.enabled}
                    for g in fitted.grooves],
    }


def _params_or_422(settings: dict):
    try:
        return params_from_dict(settings)
    except (ValueError, TypeError) as e:
        raise HTTPException(status_code=422, detail=f"bad settings: {e}")


@app.post("/grips/{grip_id}/preview")
def preview_grip(grip_id: str, settings: dict = Body(...)):
    """Check and build adjusted settings without saving them as the grip's design.

    Previews are cached by a hash of the settings: dragging a slider back to a
    value you already tried returns instantly instead of rebuilding the STL.
    """
    _grip_dir_for(grip_id)
    params = _params_or_422(settings)
    fitted = fit_length(params)
    problems = check(fitted)
    key = hashlib.sha1(json.dumps(params_to_dict(params), sort_keys=True).encode()).hexdigest()[:16]
    previews = data_dir() / "previews"
    previews.mkdir(parents=True, exist_ok=True)
    stl = previews / f"{key}.stl"
    cached = stl.exists()
    if not problems and not cached:
        generate(params, str(stl))
    return {
        "problems": problems,
        "gripLengthMM": round(fitted.length, 1),
        "startFromTipMM": round(grip_start_from_tip(params), 1) + 0.0,
        "stlURL": f"/previews/{key}.stl" if not problems else None,
        "fitted": fitted_shape(settings),
        "cached": cached,
    }


@app.get("/previews/{key}.stl")
def download_preview(key: str):
    if not PREVIEW_KEY.match(key):
        raise HTTPException(status_code=400, detail="bad preview key")
    path = data_dir() / "previews" / f"{key}.stl"
    if not path.exists():
        raise HTTPException(status_code=404, detail="no such preview")
    return FileResponse(path, media_type="model/stl", filename=f"preview-{key}.stl")


@app.post("/grips/{grip_id}/approve")
def approve_grip(grip_id: str, settings: dict = Body(...)):
    """Save adjusted settings as the approved design and build its STL.
    Refuses designs that fail the generator's checks."""
    grips_dir = _grip_dir_for(grip_id)
    params = _params_or_422(settings)
    problems = check(fit_length(params))
    if problems:
        raise HTTPException(status_code=422, detail={"problems": problems})
    approved = params_to_dict(params)
    approved["_approved_at"] = datetime.now(timezone.utc).isoformat()
    approved["_based_on"] = grip_id
    (grips_dir / f"{grip_id}.approved.json").write_text(json.dumps(approved, indent=2))
    generate(params, str(grips_dir / f"{grip_id}.approved.stl"))
    return {"stlURL": f"/grips/{grip_id}.approved.stl"}


# ---------- Running it ----------

def lan_addresses() -> list[str]:
    """Addresses the phone can use to reach this computer on the same Wi-Fi."""
    found = []
    try:
        # Connecting a UDP socket sends nothing; it just picks the outgoing network interface.
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("8.8.8.8", 80))
            found.append(s.getsockname()[0])
    except OSError:
        pass
    try:
        # macOS Bonjour name, e.g. Cindys-MacBook-Air.local (stays the same when the IP changes)
        name = subprocess.run(["scutil", "--get", "LocalHostName"],
                              capture_output=True, text=True, timeout=2).stdout.strip()
        if name:
            found.append(f"{name}.local")
    except (OSError, subprocess.SubprocessError):
        pass
    return found


if __name__ == "__main__":
    import uvicorn

    port = int(os.environ.get("PORT", 8000))
    print("\nIn the GripCapture app, use one of these as the Mac address:")
    for addr in lan_addresses() or ["(couldn't detect, check System Settings > Wi-Fi > Details)"]:
        print(f"   {addr}:{port}")
    print(f"Files are saved in {data_dir()}\n")
    uvicorn.run(app, host="0.0.0.0", port=port)
