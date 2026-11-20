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
import json
import os
import socket
import subprocess
import sys
import uuid

from fastapi import Body, FastAPI, HTTPException, Query
from fastapi.responses import FileResponse

# The generator code lives in ../generator (not an installed package), so make it importable.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "generator"))

from capture_to_grip import (  # noqa: E402
    FINGER_ORDER, capture_to_params, grip_start_from_tip, to_settings_dict, validate_capture,
)
from grip_generator import check, fit_length, generate  # noqa: E402
from sweep3d import SCHEMA as SWEEP_SCHEMA  # noqa: E402
from sweep_measure import sweep_to_capture  # noqa: E402

app = FastAPI(title="Grip backend")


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
    return build_grip(capture_id, capture, params, notes)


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
    return build_grip(sweep_id, capture, params, sweep_notes + notes)


def build_grip(capture_id: str, capture: dict, params, notes: list[str]) -> dict:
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
    return {
        "id": capture_id,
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


@app.get("/captures")
def list_captures(limit: int = 20):
    """Most recent capture ids, newest first."""
    folder = data_dir() / "captures"
    ids = sorted((p.stem for p in folder.glob("*.json")), reverse=True) if folder.exists() else []
    return {"captures": ids[:limit]}


@app.get("/grips/{capture_id}.stl")
def download_stl(capture_id: str):
    # Only allow ids we generate (letters, digits, dashes) so nobody can ask for ../../secret
    if not all(c.isalnum() or c == "-" for c in capture_id):
        raise HTTPException(status_code=400, detail="bad id")
    path = data_dir() / "grips" / f"{capture_id}.stl"
    if not path.exists():
        raise HTTPException(status_code=404, detail="no STL for that id")
    return FileResponse(path, media_type="model/stl", filename=f"grip-{capture_id}.stl")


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
