from fastapi import APIRouter, Depends

from core.access import allow
from core.db import transaction
from domain import cabinet, intake, marks, reviews
from domain.contracts import CaseIn, IssueIn, MarkIn, StockIn

router = APIRouter(prefix="/wipe-cases", tags=["Blind wipe assessment"])


@router.post("", status_code=201)
def open_case(body: CaseIn, user=Depends(allow("operator"))):
    with transaction() as conn:
        return intake.open_case(conn, body, user["id"])


@router.get("")
def list_cases(_user=Depends(allow())):
    with transaction() as conn:
        return conn.execute(
            "SELECT id,case_ref,face_code,state,hold_reason,model_digest,"
            "started_by,job_id,calibration_range_id "
            "FROM wipe_cases ORDER BY id DESC"
        ).fetchall()


@router.get("/{item}")
def detail(item: int, _user=Depends(allow())):
    with transaction() as conn:
        return reviews.detail(conn, item)


@router.get("/{item}/calibration-ranges")
def case_calibration_ranges(item: int, _user=Depends(allow())):
    """回收单回读：本单每次判定所锁定的标定范围及各范围下的结论。"""
    with transaction() as conn:
        detail_row = reviews.detail(conn, item)
        return {
            "case_id": item,
            "case_ref": detail_row.get("case_ref"),
            "state": detail_row.get("state"),
            "calibration_range_id": detail_row.get("calibration_range_id"),
            "calibration_ranges": detail_row["calibration_ranges"],
            "basis_range": detail_row["calibration_range"],
            "conclusions": detail_row["conclusions"],
        }


@router.get("/{item}/calibration-range")
def case_calibration_range(item: int, _user=Depends(allow())):
    with transaction() as conn:
        detail_row = reviews.detail(conn, item)
        return detail_row["calibration_range"]


@router.post("/{item}/strips/{strip}/marks", status_code=201)
def mark(item: int, strip: str, body: MarkIn, _user=Depends(allow("operator"))):
    with transaction() as conn:
        return marks.record(conn, reviews.case(conn, item, lock=True), strip, body)


@router.post("/{item}/score", status_code=202)
def score(item: int, _user=Depends(allow("operator"))):
    with transaction() as conn:
        return intake.submit(conn, reviews.case(conn, item, lock=True))


@router.post("/{item}/stock")
def stock(item: int, body: StockIn, user=Depends(allow("admin"))):
    with transaction() as conn:
        return cabinet.stock(conn, reviews.case(conn, item, lock=True), body, user["id"])


@router.post("/{item}/issue")
def issue(item: int, body: IssueIn, user=Depends(allow("operator"))):
    with transaction() as conn:
        return cabinet.issue(conn, reviews.case(conn, item, lock=True), body.display_ref, user["id"])
