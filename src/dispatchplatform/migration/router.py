"""Migration endpoints: dry run, run, rollback and list runs.

Dry run and list runs need dispatcher or admin. Run and
rollback need admin only. Every run and rollback writes an
audit row. File uploads use multipart form with a CSV file
field named file. A file that is missing, not a CSV, or has
no header row returns 422.
"""

import csv
import io

from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile
from sqlalchemy.orm import Session

from dispatchplatform.auth import (
    get_client_ip,
    require_admin,
    require_dispatcher,
)
from dispatchplatform.db import get_session
from dispatchplatform.migration.plan import (
    dry_run,
    list_runs,
    rollback_run,
    run_migration,
)
from dispatchplatform.models import User

router = APIRouter(prefix="/migration", tags=["migration"])


def _parse_csv(content):
    """Parse CSV bytes into a list of row dicts.

    Lines that start with a hash are comments and are skipped.
    Raises HTTPException 422 when the file is not a CSV, has
    no header row, or cannot be decoded as UTF8 text.
    """
    try:
        text = content.decode("utf-8")
    except UnicodeDecodeError:
        raise HTTPException(status_code=422, detail="File must be UTF8 text")
    lines = []
    for line in text.splitlines():
        if line.lstrip().startswith("#"):
            continue
        if line.strip() == "":
            continue
        lines.append(line)
    reader = csv.DictReader(io.StringIO("\n".join(lines)))
    if reader.fieldnames is None:
        raise HTTPException(status_code=422, detail="CSV file has no header row")
    fieldnames = [name.strip() for name in reader.fieldnames if name is not None]
    if "legacy_id" not in fieldnames or "record_type" not in fieldnames:
        raise HTTPException(status_code=422, detail="CSV file has no header row")
    rows = []
    for raw in reader:
        if raw is None:
            continue
        row = {}
        for key, value in raw.items():
            if key is None:
                continue
            row[key.strip()] = value.strip() if isinstance(value, str) else value
        if all(value is None or value == "" for value in row.values()):
            continue
        rows.append(row)
    return rows


async def _read_csv_file(file):
    """Read an uploaded file and parse it as CSV rows."""
    if file is None or not file.filename:
        raise HTTPException(status_code=422, detail="CSV file is required")
    if not file.filename.lower().endswith(".csv"):
        raise HTTPException(status_code=422, detail="File must be a CSV file")
    content = await file.read()
    if not content:
        raise HTTPException(status_code=422, detail="CSV file is empty")
    return _parse_csv(content)


@router.post("/dry-run")
async def dry_run_endpoint(
    request: Request,
    file: UploadFile = File(...),
    user: User = Depends(require_dispatcher),
    db: Session = Depends(get_session),
):
    """Dry run a migration CSV. Dispatcher or admin only.

    Validates the rows and checks referential integrity
    without writing anything to the database.
    """
    rows = await _read_csv_file(file)
    return dry_run(db, rows)


@router.post("/run")
async def run_endpoint(
    request: Request,
    file: UploadFile = File(...),
    user: User = Depends(require_admin),
    db: Session = Depends(get_session),
):
    """Run a migration CSV. Admin only.

    Validation failure returns 422 with the error count and
    the first 10 errors, and writes nothing.
    """
    rows = await _read_csv_file(file)
    try:
        return run_migration(
            db, rows, user_id=user.id, ip=get_client_ip(request)
        )
    except ValueError as exc:
        check = dry_run(db, rows)
        raise HTTPException(
            status_code=422,
            detail={
                "message": str(exc),
                "error_count": len(check["errors"]),
                "errors": check["errors"][:10],
            },
        )


@router.post("/rollback/{run_id}")
def rollback_endpoint(
    run_id: str,
    request: Request,
    user: User = Depends(require_admin),
    db: Session = Depends(get_session),
):
    """Roll back a migration run. Admin only.

    Unknown run id returns 404. A run that was already
    rolled back returns 422.
    """
    try:
        return rollback_run(
            db, run_id, user_id=user.id, ip=get_client_ip(request)
        )
    except LookupError:
        raise HTTPException(status_code=404, detail="Migration run not found")
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))


@router.get("/runs")
def list_runs_endpoint(
    request: Request,
    user: User = Depends(require_dispatcher),
    db: Session = Depends(get_session),
):
    """List past migration runs, newest first. Dispatcher or admin only."""
    runs = list_runs()
    return {"total": len(runs), "runs": runs}
