"""
Grip backend: receives captures from the GripCapture app, turns them into
grip designs, and serves the STL files.

Run from the repo root (venv active):
    python -m backend.main
It prints the address to type into the app (your Mac's address on the Wi-Fi).
Then open http://localhost:8000/docs to try the API in a browser.

Records live in Postgres (start it with: docker compose up -d; see backend/db.py):
    scans       what the app sent (quick 2D capture or 3D sweep)
    grips       grip settings made from it, plus the build summary
    approvals   every approved version of a design
STL files are saved under backend/data/ (kept out of git); rows store their paths.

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

from fastapi import Body, Depends, FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from sqlalchemy import exists, select
from sqlalchemy.orm import Session

from backend.db import Approval, Grip, Scan, make_session_factory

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
    """Where STL files are saved. Override with the GRIP_DATA_DIR environment variable (tests do)."""
    return Path(os.environ.get("GRIP_DATA_DIR", Path(__file__).resolve().parent / "data"))


_session_factory = None


def get_session():
    """One database session per request (FastAPI dependency; tests swap it out)."""
    global _session_factory
    if _session_factory is None:
        _session_factory = make_session_factory()
    with _session_factory() as session:
        yield session


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat()


def new_id() -> str:
    """Sortable, unique id like 20261120-153012-a1b2c3."""
    return datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:6]


@app.get("/health")
def health():
    return {"ok": True}


@app.post("/captures")
def upload_capture(capture: dict = Body(...),
                   pen_diameter: float | None = Query(None, gt=3, lt=40,
                                                      description="pen diameter in mm"),
                   db: Session = Depends(get_session)):
    """Save a capture, convert it to a grip, build the STL, and return a summary.

    A plain `def` (not async): FastAPI runs it in a worker thread, so a slow
    STL build doesn't freeze the server for other requests.
    """
    # Save first, so a capture that fails to convert can still be inspected later.
    capture_id = new_id()
    db.add(Scan(id=capture_id, kind="capture", data=capture))
    db.commit()

    try:
        validate_capture(capture, source="upload")
        params, notes = capture_to_params(capture, pen_diameter)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=f"{e} (saved as capture {capture_id})")
    return build_grip(db, capture_id, capture, params, notes, kind="capture")


@app.post("/sweeps")
def upload_sweep(sweep: dict = Body(...),
                 pen_diameter: float | None = Query(None, gt=3, lt=40,
                                                    description="pen diameter in mm"),
                 db: Session = Depends(get_session)):
    """Save a 3D sweep (with pen taps), measure the fingers in 3D (falling back to
    2D, then defaults), build the grip, and return a summary."""
    sweep_id = new_id()
    db.add(Scan(id=sweep_id, kind="sweep", data=sweep))
    db.commit()

    try:
        if sweep.get("schema") != SWEEP_SCHEMA:
            raise ValueError(f"expected schema '{SWEEP_SCHEMA}'. Is this a GripCapture sweep?")
        if not sweep.get("frames"):
            raise ValueError("the sweep has no frames")
        capture, sweep_notes = sweep_to_capture(sweep)
        params, notes = capture_to_params(capture, pen_diameter)
    except (ValueError, KeyError, IndexError) as e:
        raise HTTPException(status_code=422, detail=f"{e} (saved as sweep {sweep_id})")
    return build_grip(db, sweep_id, capture, params, sweep_notes + notes, kind="sweep")


def build_grip(db: Session, capture_id: str, capture: dict, params, notes: list[str], kind: str) -> dict:
    """Shared by /captures and /sweeps: build the STL, summarize, save the grip row.
    The grip has the same id as its scan."""
    grips_dir = data_dir() / "grips"
    grips_dir.mkdir(parents=True, exist_ok=True)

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
    # Summary saved so the dashboard can list grips without recomputing anything.
    db.add(Grip(id=capture_id, scan_id=capture_id,
                settings=to_settings_dict(params, capture, notes), summary=summary,
                stl_path=f"grips/{stl_path.name}" if not problems else None))
    db.commit()
    return summary


@app.get("/captures")
def list_captures(limit: int = 20, db: Session = Depends(get_session)):
    """Most recent quick-capture ids, newest first."""
    ids = db.scalars(select(Scan.id).where(Scan.kind == "capture")
                     .order_by(Scan.created_at.desc(), Scan.id.desc()).limit(limit)).all()
    return {"captures": list(ids)}


# Ids look like 20261120-235204-ecff9d. Checking the exact shape means a request
# can never name some other file (like ../../secret).
GRIP_ID = re.compile(r"^\d{8}-\d{6}-[0-9a-f]{6}$")
PREVIEW_KEY = re.compile(r"^[0-9a-f]{16}$")


@app.get("/grips/{name}.stl")
def download_stl(name: str, db: Session = Depends(get_session)):
    """The original grip (<id>.stl) or its latest approved version (<id>.approved.stl)."""
    grip_id = name.removesuffix(".approved")
    if not GRIP_ID.match(grip_id):
        raise HTTPException(status_code=400, detail="bad id")
    if name.endswith(".approved"):
        latest = _latest_approval(db, grip_id)
        rel = latest.stl_path if latest else None
    else:
        grip = db.get(Grip, grip_id)
        rel = grip.stl_path if grip else None
    path = data_dir() / rel if rel else None
    if path is None or not path.exists():
        raise HTTPException(status_code=404, detail="no STL for that id")
    return FileResponse(path, media_type="model/stl", filename=f"grip-{name}.stl")


# ---------- Dashboard ----------
# The web dashboard (web/) lists grips, shows them in 3D, and lets a therapist
# adjust a design, preview it, and approve it. Each approval is a new row (so
# earlier approvals stay as history); the original design is never changed.

def _grip_or_404(db: Session, grip_id: str) -> Grip:
    if not GRIP_ID.match(grip_id):
        raise HTTPException(status_code=400, detail="bad id")
    grip = db.get(Grip, grip_id)
    if grip is None:
        raise HTTPException(status_code=404, detail="no grip with that id")
    return grip


def _latest_approval(db: Session, grip_id: str) -> Approval | None:
    return db.scalars(select(Approval).where(Approval.grip_id == grip_id)
                      .order_by(Approval.approved_at.desc(), Approval.id.desc()).limit(1)).first()


def _approved_settings(a: Approval) -> dict:
    """Approved settings as the dashboard expects them (it uses _approved_at to
    know when the approved STL changed)."""
    return {**a.settings, "_approved_at": _iso(a.approved_at), "_based_on": a.grip_id}


def _stl_url(grip: Grip) -> str | None:
    return f"/grips/{grip.id}.stl" if grip.stl_path and (data_dir() / grip.stl_path).exists() else None


@app.get("/grips")
def list_grips(db: Session = Depends(get_session)):
    """All grips, newest first, with what the dashboard's list needs."""
    approved = exists().where(Approval.grip_id == Grip.id)
    rows = db.execute(select(Grip, Scan.kind, approved.label("approved"))
                      .join(Scan, Scan.id == Grip.scan_id)
                      .order_by(Grip.created_at.desc(), Grip.id.desc())).all()
    items = []
    for grip, kind, is_approved in rows:
        summary = grip.summary or {}
        items.append({
            "id": grip.id,
            "kind": kind,
            "createdAt": _iso(grip.created_at),
            "methods": summary.get("methods"),
            "gripLengthMM": summary.get("gripLengthMM"),
            "problems": summary.get("problems", []),
            "approved": bool(is_approved),
            "stlURL": _stl_url(grip),
        })
    return {"grips": items}


@app.get("/grips/{grip_id}")
def get_grip(grip_id: str, db: Session = Depends(get_session)):
    """One grip: its settings (the sliders start from these), notes, and files."""
    grip = _grip_or_404(db, grip_id)
    latest = _latest_approval(db, grip_id)
    approved = _approved_settings(latest) if latest else None
    return {
        "id": grip.id,
        "createdAt": _iso(grip.created_at),
        "summary": grip.summary,
        "settings": grip.settings,
        "fitted": fitted_shape(grip.settings),
        "approvedFitted": fitted_shape(approved) if approved else None,
        "approvedSettings": approved,
        "approvalCount": len(grip.approvals),
        "stlURL": _stl_url(grip),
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
def preview_grip(grip_id: str, settings: dict = Body(...), db: Session = Depends(get_session)):
    """Check and build adjusted settings without saving them as the grip's design.

    Previews are cached by a hash of the settings: dragging a slider back to a
    value you already tried returns instantly instead of rebuilding the STL.
    """
    _grip_or_404(db, grip_id)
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
def approve_grip(grip_id: str, settings: dict = Body(...), db: Session = Depends(get_session)):
    """Save adjusted settings as a new approved version and build its STL.
    Earlier approvals are kept. Refuses designs that fail the generator's checks."""
    _grip_or_404(db, grip_id)
    params = _params_or_422(settings)
    problems = check(fit_length(params))
    if problems:
        raise HTTPException(status_code=422, detail={"problems": problems})
    # Each version gets its own STL file, so history isn't overwritten.
    # The row is only saved once the STL exists.
    grips_dir = data_dir() / "grips"
    grips_dir.mkdir(parents=True, exist_ok=True)
    stl = grips_dir / f"{grip_id}.approved-{uuid.uuid4().hex[:8]}.stl"
    generate(params, str(stl))
    db.add(Approval(grip_id=grip_id, settings=params_to_dict(params), stl_path=f"grips/{stl.name}"))
    db.commit()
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
    print(f"STL files are saved in {data_dir()}; records in Postgres (docker compose up -d)\n")
    uvicorn.run(app, host="0.0.0.0", port=port)
