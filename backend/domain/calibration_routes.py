from fastapi import APIRouter, Depends, Request

from core.access import allow
from core.db import transaction
from domain import calibration

router = APIRouter(tags=["Calibration ranges"])


@router.get("/calibration-ranges")
def list_calibration_ranges(_user=Depends(allow())):
    with transaction() as conn:
        return calibration.list_ranges(conn)


@router.get("/calibration-ranges/{item}")
def get_calibration_range(item: str, _user=Depends(allow())):
    with transaction() as conn:
        return calibration.get_range(conn, item)


async def ingest_calibration_batch(request: Request, user=Depends(allow("operator", "admin"))):
    try:
        payload = await request.json()
    except Exception:
        payload = None
    with transaction() as conn:
        return calibration.ingest(conn, payload, user["id"])


# 主契约路径：晚到共同样条补录 -> 幂等创建新的标定范围。
router.add_api_route(
    "/calibration-ranges", ingest_calibration_batch, methods=["POST"], status_code=201,
)
# 兼容路径别名（同一补录语义）。
for alias in (
    "/calibration",
    "/calibration-batches",
    "/wipe-calibration",
    "/calibration/records",
    "/calibration-ranges/records",
):
    router.add_api_route(alias, ingest_calibration_batch, methods=["POST"], status_code=201)


@router.get("/wipe-calibration")
def list_wipe_calibration(surface: str | None = None, range_id: int | None = None,
                          _user=Depends(allow())):
    with transaction() as conn:
        return calibration.list_records(conn, surface=surface, range_id=range_id)


@router.get("/calibration-batches")
def list_calibration_batches(_user=Depends(allow())):
    with transaction() as conn:
        return calibration.list_ranges(conn)
