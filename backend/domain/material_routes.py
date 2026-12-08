from fastapi import APIRouter, Depends

from core.access import allow
from core.db import transaction
from core.errors import DomainError
from domain import cabinet, materials
from domain.contracts import FaceIn, PanelIn

router = APIRouter(tags=["Gallery labels and reuse cabinet"])


@router.get("/faces")
def faces(_user=Depends(allow())):
    with transaction() as conn:
        return materials.inventory(conn)


@router.post("/faces", status_code=201)
def create_face(body: FaceIn, _user=Depends(allow("operator", "admin"))):
    with transaction() as conn:
        exists = conn.execute(
            "SELECT 1 FROM gallery_faces WHERE code=%s", (body.code,)
        ).fetchone()
        if exists is not None:
            raise DomainError(409, "Gallery label face already exists")
        return conn.execute(
            "INSERT INTO gallery_faces(code,surface,label) VALUES (%s,%s,%s) RETURNING *",
            (body.code, body.surface, body.label),
        ).fetchone()


@router.get("/panel")
def panels(_user=Depends(allow())):
    with transaction() as conn:
        return conn.execute("SELECT * FROM scoring_panels ORDER BY code").fetchall()


@router.post("/panel", status_code=201)
def create_panel(body: PanelIn, _user=Depends(allow("operator", "admin"))):
    with transaction() as conn:
        exists = conn.execute(
            "SELECT 1 FROM scoring_panels WHERE code=%s", (body.code,)
        ).fetchone()
        if exists is not None:
            raise DomainError(409, "Scoring panel/workstation already exists")
        return conn.execute(
            "INSERT INTO scoring_panels(code,bench_label) VALUES (%s,%s) RETURNING *",
            (body.code, body.bench_label),
        ).fetchone()


# 复数路径别名，便于按资源习惯注册新工位/牌面。
router.add_api_route("/panels", create_panel, methods=["POST"], status_code=201)


@router.get("/cabinet")
def cabinet_contents(_user=Depends(allow())):
    with transaction() as conn:
        return cabinet.shelves(conn)
