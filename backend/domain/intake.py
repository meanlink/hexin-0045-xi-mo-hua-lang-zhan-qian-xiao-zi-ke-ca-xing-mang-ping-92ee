from core.errors import DomainError
from core.jobs import enqueue
from domain import materials
from domain.contracts import CaseIn


def open_case(conn, body: CaseIn, actor):
    materials.face(conn, body.face_code)
    result = conn.execute(
        "INSERT INTO wipe_cases(case_ref,face_code,started_by) VALUES (%s,%s,%s) RETURNING *",
        (body.case_ref, body.face_code, actor),
    ).fetchone()
    with conn.cursor() as cursor:
        cursor.executemany(
            "INSERT INTO wipe_strips(case_id,strip_code,medium,passes) VALUES (%s,%s,%s,%s)",
            [(result["id"], row.strip_code, row.medium, row.passes) for row in body.strips],
        )
    return result


def submit(conn, row):
    # 未入柜（未 stock/issue）的回收单都可以在新标定范围到位后重新判定；
    # collecting 为首判，recheck 为补录/依据不足后的重判，
    # reusable/rejected 为按旧范围出过结论后、随新范围再判（旧结论按原范围保留）。
    if row["state"] not in {"collecting", "recheck", "reusable", "rejected"}:
        raise DomainError(
            409,
            "Only a case that has not entered the cabinet can run blind scoring",
        )
    job = enqueue(conn, "adjust_blind_wipe_marks", {"case_id": row["id"]})
    conn.execute(
        "UPDATE wipe_cases SET state='queued',job_id=%s,hold_reason=NULL WHERE id=%s", (job["id"], row["id"]),
    )
    return {"case_id": row["id"], "job_id": job["id"]}
