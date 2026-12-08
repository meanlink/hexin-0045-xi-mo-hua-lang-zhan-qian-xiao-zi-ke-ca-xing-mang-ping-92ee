"""标定范围（calibration ranges）。

一个范围是一批共同样条标定记录的不可变版本：

* ``CAL-BASELINE`` 是初始基线，承接种子共同样条；
* 晚到的共同样条补录按 ``batch_key`` 幂等创建 ``supplement`` 范围，
  重试同一补录（相同 batch_key 或相同记录内容）只会回读原范围，不会产生第二套；
* 判定时采用当时最新的范围，拟合语料为该范围及其之前引入的全部标定记录
  （``range_id <= locked range``，未归属记录视为基线）；
* 牌面表面（matte 消光 / laminate 覆膜 / coated 涂层）必须在语料中有可说明的
  同表面标定依据，否则判定留 ``recheck``；
* 每次判定写入 ``case_calibration_locks``，结论（概率与评委偏置）按范围版本保存。
"""

import hashlib
import json

from core.errors import DomainError

BASELINE_CODE = "CAL-BASELINE"
BASELINE_KEY = "baseline"

SURFACES = ("matte", "laminate", "coated")
MEDIUMS = ("chalk", "dry")
ORDINALS = (1, 2, 3, 4)
PASSES = (1, 2, 3, 4, 5)

# 同表面标定依据的存在门槛：语料中至少有一条该表面的共同样条记录即算有依据；
# 样本是否足以拟合由有序模型的收敛结果兜底（不收敛仍留重评）。
MIN_SURFACE_RECORDS = 1

SURFACE_BASIS_REASONS = {
    "missing_surface_basis": "{surface}_calibration_basis_missing",
    "insufficient_surface_history": "{surface}_calibration_basis_insufficient",
}


def canonical_record(row):
    return {
        "reference": str(row["reference"]),
        "surface": row["surface"],
        "medium": row["medium"],
        "passes": int(row["passes"]),
        "judge": row["judge"],
        "ordinal": int(row["ordinal"]),
    }


def canonical_rows(rows):
    return sorted((canonical_record(row) for row in rows), key=lambda item: item["reference"])


def digest_rows(rows):
    """对一批标定记录做稳定指纹；重试补录据此判断是否同一批。"""
    payload = json.dumps(
        canonical_rows(rows), ensure_ascii=False, sort_keys=True, separators=(",", ":")
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def baseline_range(conn):
    return conn.execute(
        "SELECT * FROM calibration_ranges WHERE batch_key=%s", (BASELINE_KEY,)
    ).fetchone()


def ensure_baseline(conn):
    """确保基线范围存在，并把尚未归属范围的初始标定记录归入基线、刷新基线指纹。"""
    row = baseline_range(conn)
    if row is None:
        conn.execute(
            "INSERT INTO calibration_ranges "
            "(range_code,batch_key,kind,surfaces,record_count,digest,note) "
            "VALUES (%s,%s,'baseline','{}',0,'','初始共同样条标定范围（基线）') "
            "ON CONFLICT (batch_key) DO NOTHING",
            (BASELINE_CODE, BASELINE_KEY),
        )
        row = baseline_range(conn)
    conn.execute(
        "UPDATE wipe_calibration SET range_id=%s WHERE range_id IS NULL", (row["id"],)
    )
    rows = conn.execute(
        "SELECT reference,surface,medium,passes,judge,ordinal "
        "FROM wipe_calibration WHERE range_id=%s ORDER BY reference",
        (row["id"],),
    ).fetchall()
    surfaces = sorted({item["surface"] for item in rows})
    conn.execute(
        "UPDATE calibration_ranges SET surfaces=%s, record_count=%s, digest=%s WHERE id=%s",
        (surfaces, len(rows), digest_rows(rows), row["id"]),
    )
    return conn.execute("SELECT * FROM calibration_ranges WHERE id=%s", (row["id"],)).fetchone()


def current_range(conn):
    """当时采用的标定范围 = 最新发布的范围版本。"""
    row = conn.execute(
        "SELECT * FROM calibration_ranges ORDER BY id DESC LIMIT 1"
    ).fetchone()
    if row is None:
        row = ensure_baseline(conn)
    return row


def corpus_rows(conn, range_id):
    """某范围版本可见的全部标定记录（该版本及更早引入；未归属记录按基线处理）。"""
    return conn.execute(
        "SELECT reference,surface,medium,passes,judge,ordinal,range_id "
        "FROM wipe_calibration "
        "WHERE range_id IS NULL OR range_id <= %s ORDER BY reference",
        (range_id,),
    ).fetchall()


def assess_surface_basis(corpus, surface):
    """返回该表面在当前范围语料中的标定依据评估。"""
    surface_rows = [row for row in corpus if row["surface"] == surface]
    count = len(surface_rows)
    judges = sorted({row["judge"] for row in surface_rows})
    if count == 0:
        status = "missing_surface_basis"
    elif count < MIN_SURFACE_RECORDS:
        status = "insufficient_surface_history"
    else:
        status = "ok"
    reason = None if status == "ok" else SURFACE_BASIS_REASONS[status].format(surface=surface)
    return {
        "status": status,
        "reason": reason,
        "surface": surface,
        "records": count,
        "required_records": MIN_SURFACE_RECORDS,
        "judges": judges,
    }


def _iso(value):
    return value.isoformat() if hasattr(value, "isoformat") else value


def range_summary(conn, rng, *, corpus=None, basis=None):
    summary = {
        "range_id": rng["id"],
        "id": rng["id"],
        "range_code": rng["range_code"],
        "code": rng["range_code"],
        "batch_key": rng["batch_key"],
        "kind": rng["kind"],
        "surfaces": list(rng["surfaces"] or []),
        "record_count": rng["record_count"],
        "digest": rng["digest"],
        "note": rng["note"],
        "created_at": _iso(rng["created_at"]),
    }
    if corpus is not None:
        summary["corpus_record_count"] = len(corpus)
        summary["corpus_digest"] = digest_rows(corpus)
        summary["surface_counts"] = {
            surface: sum(1 for row in corpus if row["surface"] == surface)
            for surface in SURFACES
        }
    if basis is not None:
        summary["surface_basis"] = basis
    return summary


def list_ranges(conn):
    ranges = conn.execute("SELECT * FROM calibration_ranges ORDER BY id").fetchall()
    result = []
    for rng in ranges:
        corpus = corpus_rows(conn, rng["id"])
        result.append(range_summary(conn, rng, corpus=corpus))
    return result


def get_range(conn, item):
    rng = None
    if str(item).isdigit():
        rng = conn.execute(
            "SELECT * FROM calibration_ranges WHERE id=%s", (int(item),)
        ).fetchone()
    if rng is None:
        rng = conn.execute(
            "SELECT * FROM calibration_ranges WHERE range_code=%s OR batch_key=%s",
            (str(item), str(item)),
        ).fetchone()
    if rng is None:
        raise DomainError(404, "Calibration range not found")
    payload = range_summary(conn, rng, corpus=corpus_rows(conn, rng["id"]))
    payload["records"] = [
        canonical_record(row)
        for row in conn.execute(
            "SELECT reference,surface,medium,passes,judge,ordinal FROM wipe_calibration "
            "WHERE range_id=%s ORDER BY reference",
            (rng["id"],),
        ).fetchall()
    ]
    payload["locked_cases"] = conn.execute(
        "SELECT l.case_id, l.basis_status, l.result_state, l.reason, l.locked_at, c.case_ref "
        "FROM case_calibration_locks l JOIN wipe_cases c ON c.id=l.case_id "
        "WHERE l.range_id=%s ORDER BY l.id",
        (rng["id"],),
    ).fetchall()
    return payload


def list_records(conn, surface=None, range_id=None):
    query = (
        "SELECT c.reference,c.surface,c.medium,c.passes,c.judge,c.ordinal,c.range_id,"
        "r.range_code FROM wipe_calibration c "
        "LEFT JOIN calibration_ranges r ON r.id=c.range_id WHERE 1=1"
    )
    params = []
    if surface:
        query += " AND c.surface=%s"
        params.append(surface)
    if range_id is not None:
        query += " AND c.range_id=%s"
        params.append(range_id)
    query += " ORDER BY c.reference"
    return conn.execute(query, params).fetchall()


def _normalize_batch(payload):
    """把多种常见请求形态归一为 (batch_key, range_code, note, raw_records)。"""
    if isinstance(payload, list):
        return None, None, None, payload
    if isinstance(payload, dict):
        raw_records = (
            payload.get("records")
            or payload.get("calibration_records")
            or payload.get("items")
            or payload.get("rows")
            or payload.get("samples")
        )
        if raw_records is None and all(key in payload for key in ("reference", "surface")):
            raw_records = [payload]
        batch_key = payload.get("batch_key") or payload.get("idempotency_key") or payload.get("key")
        range_code = payload.get("range_code") or payload.get("code") or payload.get("range_ref")
        note = payload.get("note") or payload.get("description")
        return batch_key, range_code, note, raw_records
    raise DomainError(400, "Calibration batch must be a JSON object with records or a record list")


def _coerce_record(raw, index):
    if not isinstance(raw, dict):
        raise DomainError(400, f"Calibration record {index + 1} must be an object")

    def pick(*names):
        for name in names:
            if name in raw and raw[name] is not None:
                return raw[name]
        return None

    record = {
        "reference": pick("reference", "ref", "strip_reference", "sample_ref"),
        "surface": pick("surface", "material_surface"),
        "medium": pick("medium"),
        "passes": pick("passes", "pass_count"),
        "judge": pick("judge", "panel", "bench"),
        "ordinal": pick("ordinal", "mark", "score", "grade"),
    }
    if not record["reference"] or not isinstance(record["reference"], str):
        raise DomainError(400, f"Calibration record {index + 1} needs a reference")
    if record["surface"] not in SURFACES:
        raise DomainError(400, f"Calibration record {index + 1} has invalid surface")
    if record["medium"] not in MEDIUMS:
        raise DomainError(400, f"Calibration record {index + 1} has invalid medium")
    try:
        record["passes"] = int(record["passes"])
        record["ordinal"] = int(record["ordinal"])
    except (TypeError, ValueError):
        raise DomainError(400, f"Calibration record {index + 1} has numeric passes/ordinal") from None
    if record["passes"] not in PASSES:
        raise DomainError(400, f"Calibration record {index + 1} passes must be between 1 and 5")
    if record["ordinal"] not in ORDINALS:
        raise DomainError(400, f"Calibration record {index + 1} ordinal must be between 1 and 4")
    if not record["judge"] or not isinstance(record["judge"], str):
        raise DomainError(400, f"Calibration record {index + 1} needs a judge")
    return record


def ingest(conn, payload, actor):
    """登记一批晚到共同样条，幂等创建（或回读）一个 supplement 标定范围。"""
    ensure_baseline(conn)
    batch_key, range_code, note, raw_records = _normalize_batch(payload)
    if not isinstance(raw_records, list) or not raw_records:
        raise DomainError(400, "Calibration batch requires at least one record")
    if len(raw_records) > 500:
        raise DomainError(400, "Calibration batch too large (max 500 records)")

    records = [_coerce_record(raw, index) for index, raw in enumerate(raw_records)]
    references = [item["reference"] for item in records]
    if len(set(references)) != len(references):
        raise DomainError(409, "Duplicate calibration reference within the batch")

    for judge in sorted({item["judge"] for item in records}):
        found = conn.execute("SELECT 1 FROM scoring_panels WHERE code=%s", (judge,)).fetchone()
        if found is None:
            raise DomainError(400, f"Unknown scoring panel/judge: {judge}")

    digest = digest_rows(records)
    if not batch_key:
        # 未给幂等键时按内容寻址：同批记录重试不会新增第二套范围。
        batch_key = f"content-{digest[:24]}"
    batch_key = str(batch_key)[:80]
    if range_code is not None:
        range_code = str(range_code)[:40]
    note = (str(note)[:160] if note else None)

    existing = conn.execute(
        "SELECT * FROM calibration_ranges WHERE batch_key=%s", (batch_key,)
    ).fetchone()
    if existing is not None:
        if existing["digest"] != digest:
            raise DomainError(
                409, "batch_key was already used for a different calibration batch"
            )
        return _replay_range(conn, existing)

    # 内容寻址兜底：同一批记录即使不带键、或换了幂等键重试，也只回读原范围，
    # 不会因重复样条引用而新增第二套范围。
    same_content = conn.execute(
        "SELECT * FROM calibration_ranges WHERE digest=%s ORDER BY id LIMIT 1",
        (digest,),
    ).fetchone()
    if same_content is not None:
        return _replay_range(conn, same_content)

    if range_code:
        clash = conn.execute(
            "SELECT 1 FROM calibration_ranges WHERE range_code=%s", (range_code,)
        ).fetchone()
        if clash is not None:
            raise DomainError(409, "Calibration range code already exists")
    else:
        seq = conn.execute(
            "SELECT nextval('calibration_range_code_seq') AS seq"
        ).fetchone()["seq"]
        range_code = f"CAL-R{int(seq):04d}"

    surfaces = sorted({item["surface"] for item in records})
    rng = conn.execute(
        "INSERT INTO calibration_ranges "
        "(range_code,batch_key,kind,surfaces,record_count,digest,note,created_by) "
        "VALUES (%s,%s,'supplement',%s,%s,%s,%s,%s) RETURNING *",
        (range_code, batch_key, surfaces, len(records), digest, note, actor),
    ).fetchone()
    with conn.cursor() as cursor:
        cursor.executemany(
            "INSERT INTO wipe_calibration "
            "(reference,surface,medium,passes,judge,ordinal,range_id) "
            "VALUES (%(reference)s,%(surface)s,%(medium)s,%(passes)s,%(judge)s,%(ordinal)s,%(range_id)s)",
            [{**item, "range_id": rng["id"]} for item in records],
        )

    result = range_summary(conn, rng, corpus=corpus_rows(conn, rng["id"]))
    result["replayed"] = False
    result["records"] = canonical_rows(records)
    return result


def _replay_range(conn, existing):
    result = range_summary(conn, existing, corpus=corpus_rows(conn, existing["id"]))
    result["replayed"] = True
    result["records"] = canonical_rows(
        conn.execute(
            "SELECT reference,surface,medium,passes,judge,ordinal FROM wipe_calibration "
            "WHERE range_id=%s ORDER BY reference",
            (existing["id"],),
        ).fetchall()
    )
    return result


def record_lock(conn, *, case_id, job_id, rng, surface, corpus, basis_status,
                result_state, reason):
    surface_records = sum(1 for row in corpus if row["surface"] == surface)
    return conn.execute(
        "INSERT INTO case_calibration_locks "
        "(case_id,range_id,job_id,face_surface,basis_status,result_state,reason,"
        "surface_records,corpus_records,corpus_digest) "
        "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *",
        (case_id, rng["id"], job_id, surface, basis_status, result_state, reason,
         surface_records, len(corpus), digest_rows(corpus)),
    ).fetchone()
