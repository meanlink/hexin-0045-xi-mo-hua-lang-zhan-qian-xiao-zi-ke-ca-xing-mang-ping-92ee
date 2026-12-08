from core.errors import DomainError


def case(conn, item, *, lock=False):
    query = "SELECT * FROM wipe_cases WHERE id=%s"
    if lock:
        query += " FOR UPDATE"
    row = conn.execute(query, (item,)).fetchone()
    if row is None:
        raise DomainError(404, "Wipe return review not found")
    return row


def _range_code(conn, range_id):
    row = conn.execute(
        "SELECT range_code FROM calibration_ranges WHERE id=%s", (range_id,)
    ).fetchone()
    return row["range_code"] if row else None


def detail(conn, item):
    row = case(conn, item)

    strip_rows = conn.execute(
        "SELECT s.strip_code,s.medium,s.passes,"
        "(SELECT count(*) FROM blind_marks m WHERE m.case_id=s.case_id AND m.strip_code=s.strip_code) AS marks "
        "FROM wipe_strips s WHERE s.case_id=%s ORDER BY s.strip_code",
        (item,),
    ).fetchall()
    estimates = conn.execute(
        "SELECT e.strip_code,e.neutral_probability,e.latent_quality,e.range_id,r.range_code "
        "FROM wipe_estimates e JOIN calibration_ranges r ON r.id=e.range_id "
        "WHERE e.case_id=%s ORDER BY e.range_id,e.strip_code",
        (item,),
    ).fetchall()
    offsets = conn.execute(
        "SELECT o.judge,o.offset_logit,o.range_id,r.range_code "
        "FROM reviewer_offsets o JOIN calibration_ranges r ON r.id=o.range_id "
        "WHERE o.case_id=%s ORDER BY o.range_id,o.judge",
        (item,),
    ).fetchall()

    # 当前结论取最近一个产生估计的范围；旧范围结论仍在 conclusions 中按原范围可查。
    latest_estimate_range = max((e["range_id"] for e in estimates), default=None)
    current_estimates = {
        e["strip_code"]: e for e in estimates if e["range_id"] == latest_estimate_range
    }
    row["strips"] = []
    for strip in strip_rows:
        estimate = current_estimates.get(strip["strip_code"])
        row["strips"].append({
            "strip_code": strip["strip_code"],
            "medium": strip["medium"],
            "passes": strip["passes"],
            "marks": strip["marks"],
            "neutral_probability": estimate["neutral_probability"] if estimate else None,
            "latent_quality": estimate["latent_quality"] if estimate else None,
            "range_id": estimate["range_id"] if estimate else None,
            "range_code": estimate["range_code"] if estimate else None,
        })

    latest_offset_range = max((o["range_id"] for o in offsets), default=None)
    row["reviewer_offsets"] = [
        {"judge": o["judge"], "offset_logit": o["offset_logit"],
         "range_id": o["range_id"], "range_code": o["range_code"]}
        for o in offsets if o["range_id"] == latest_offset_range
    ]

    locks = conn.execute(
        "SELECT l.id AS lock_id,l.case_id,l.range_id,l.job_id,l.face_surface,"
        "l.basis_status,l.result_state,l.reason,l.surface_records,l.corpus_records,"
        "l.corpus_digest,l.locked_at,"
        "r.range_code,r.kind AS range_kind,r.surfaces AS range_surfaces,"
        "r.record_count AS range_record_count,r.digest AS range_digest "
        "FROM case_calibration_locks l "
        "JOIN calibration_ranges r ON r.id=l.range_id "
        "WHERE l.case_id=%s ORDER BY l.id",
        (item,),
    ).fetchall()
    row["calibration_locks"] = [dict(lock) for lock in locks]

    # 回收单所依据过的全部范围（按锁定顺序去重），每一项带该次判定的依据状态。
    basis_ranges = []
    seen_ranges = set()
    for lock in locks:
        if lock["range_id"] in seen_ranges:
            continue
        seen_ranges.add(lock["range_id"])
        basis_ranges.append({
            "range_id": lock["range_id"],
            "id": lock["range_id"],
            "range_code": lock["range_code"],
            "code": lock["range_code"],
            "kind": lock["range_kind"],
            "surfaces": list(lock["range_surfaces"] or []),
            "record_count": lock["range_record_count"],
            "digest": lock["range_digest"],
            "corpus_digest": lock["corpus_digest"],
            "corpus_records": lock["corpus_records"],
            "surface_records": lock["surface_records"],
            "face_surface": lock["face_surface"],
            "basis_status": lock["basis_status"],
            "result_state": lock["result_state"],
            "reason": lock["reason"],
            "locked_at": lock["locked_at"],
            "lock_id": lock["lock_id"],
        })
    row["calibration_ranges"] = basis_ranges
    row["basis_ranges"] = basis_ranges
    row["calibration_range"] = basis_ranges[-1] if basis_ranges else None
    row["basis_range"] = row["calibration_range"]

    # 每个范围下的历史结论快照：先前结论照原范围可查，不被新范围覆盖。
    conclusion_ranges = sorted(
        {e["range_id"] for e in estimates} | {o["range_id"] for o in offsets}
    )
    conclusions = []
    for range_id in conclusion_ranges:
        conclusions.append({
            "range_id": range_id,
            "range_code": _range_code(conn, range_id),
            "strips": [
                {"strip_code": e["strip_code"],
                 "neutral_probability": e["neutral_probability"],
                 "latent_quality": e["latent_quality"]}
                for e in estimates if e["range_id"] == range_id
            ],
            "reviewer_offsets": [
                {"judge": o["judge"], "offset_logit": o["offset_logit"]}
                for o in offsets if o["range_id"] == range_id
            ],
        })
    row["conclusions"] = conclusions

    row["cabinet"] = conn.execute(
        "SELECT * FROM cabinet_receipts WHERE case_id=%s", (item,)
    ).fetchone()
    return row


def evidence(conn, item):
    strips = conn.execute("SELECT * FROM wipe_strips WHERE case_id=%s ORDER BY strip_code", (item,)).fetchall()
    marks = conn.execute(
        "SELECT strip_code,judge,ordinal FROM blind_marks WHERE case_id=%s ORDER BY strip_code,judge", (item,),
    ).fetchall()
    judges = [row["code"] for row in conn.execute("SELECT code FROM scoring_panels ORDER BY code")]
    return strips, marks, judges
