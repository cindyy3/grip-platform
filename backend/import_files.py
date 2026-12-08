"""Copy existing JSON/STL files from backend/data/ into Postgres.

    python -m backend.import_files            # import from backend/data
    python -m backend.import_files --dry-run  # show what would be imported

Safe to run more than once: anything already in the database is skipped.
The files themselves are left alone. STLs stay on disk; rows store their paths
relative to the data folder (e.g. "grips/<id>.stl").
"""
import argparse
import json
import sys
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.db import Approval, Grip, Scan, make_session_factory

# Keys the backend adds to approved settings; not part of the generator settings.
APPROVAL_META = ("_approved_at", "_based_on")


@dataclass
class ImportReport:
    scans: int = 0
    grips: int = 0
    approvals: int = 0
    skipped: int = 0
    warnings: list[str] = field(default_factory=list)

    def __str__(self) -> str:
        lines = [f"Imported {self.scans} scans, {self.grips} grips, {self.approvals} approvals "
                 f"({self.skipped} already in the database)."]
        lines += [f"  warning: {w}" for w in self.warnings]
        return "\n".join(lines)


def time_from_id(item_id: str) -> datetime:
    """Ids start with their UTC creation time: 20261124-001934-18c709."""
    return datetime.strptime(item_id[:15], "%Y%m%d-%H%M%S").replace(tzinfo=timezone.utc)


def _load(path: Path) -> dict:
    return json.loads(path.read_text())


def import_files(session: Session, data_dir: Path) -> ImportReport:
    """Add rows for every scan, grip and approval file under data_dir.
    Doesn't commit: the caller decides (so a dry run or a test can roll back)."""
    report = ImportReport()

    # 1. Scans: captures/<id>.json and sweeps/<id>.json
    existing_scans = set(session.scalars(select(Scan.id)))
    for kind, folder in (("capture", "captures"), ("sweep", "sweeps")):
        for path in sorted((data_dir / folder).glob("*.json")):
            if path.stem in existing_scans:
                report.skipped += 1
                continue
            session.add(Scan(id=path.stem, kind=kind, created_at=time_from_id(path.stem), data=_load(path)))
            existing_scans.add(path.stem)
            report.scans += 1
    session.flush()

    # 2. Grips: grips/<id>.json (+ .summary.json, .stl). A grip's id is its scan's id.
    grips_dir = data_dir / "grips"
    existing_grips = set(session.scalars(select(Grip.id)))
    for path in sorted(grips_dir.glob("*.json")):
        grip_id = path.stem
        if "." in grip_id:                 # <id>.summary.json / <id>.approved.json
            continue
        if grip_id in existing_grips:
            report.skipped += 1
            continue
        if grip_id not in existing_scans:
            report.warnings.append(f"grip {grip_id} has no scan file; skipped")
            continue
        summary_path = grips_dir / f"{grip_id}.summary.json"
        stl = grips_dir / f"{grip_id}.stl"
        session.add(Grip(id=grip_id, scan_id=grip_id, created_at=time_from_id(grip_id),
                         settings=_load(path),
                         summary=_load(summary_path) if summary_path.exists() else None,
                         stl_path=f"grips/{stl.name}" if stl.exists() else None))
        existing_grips.add(grip_id)
        report.grips += 1
    session.flush()

    # 3. Approvals: grips/<id>.approved.json (+ .approved.stl). Files only ever held the latest.
    for path in sorted(grips_dir.glob("*.approved.json")):
        grip_id = path.name.removesuffix(".approved.json")
        if grip_id not in existing_grips:
            report.warnings.append(f"approval for {grip_id} has no grip; skipped")
            continue
        approved = _load(path)
        settings = {k: v for k, v in approved.items() if k not in APPROVAL_META}
        approved_at = (datetime.fromisoformat(approved["_approved_at"]) if "_approved_at" in approved
                       else datetime.fromtimestamp(path.stat().st_mtime, timezone.utc))
        already = session.scalar(select(Approval.id).where(Approval.grip_id == grip_id,
                                                          Approval.approved_at == approved_at))
        if already:
            report.skipped += 1
            continue
        stl = grips_dir / f"{grip_id}.approved.stl"
        if not stl.exists():
            report.warnings.append(f"approval for {grip_id} has no STL; skipped")
            continue
        session.add(Approval(grip_id=grip_id, approved_at=approved_at, settings=settings,
                             stl_path=f"grips/{stl.name}"))
        report.approvals += 1
    session.flush()
    return report


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Copy backend/data files into Postgres.")
    ap.add_argument("--data-dir", type=Path, default=Path(__file__).resolve().parent / "data")
    ap.add_argument("--dry-run", action="store_true", help="show what would be imported, change nothing")
    args = ap.parse_args(argv)
    if not args.data_dir.exists():
        print(f"No data folder at {args.data_dir}", file=sys.stderr)
        return 1
    with make_session_factory()() as session:
        report = import_files(session, args.data_dir)
        if args.dry_run:
            session.rollback()
            print("(dry run, nothing saved)")
        else:
            session.commit()
    print(report)
    return 0


if __name__ == "__main__":
    sys.exit(main())
