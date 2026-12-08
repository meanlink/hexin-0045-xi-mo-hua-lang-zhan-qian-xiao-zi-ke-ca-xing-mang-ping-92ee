from domain import calibration, marks, materials, ordinal, reviews


def evaluate(conn, case_id):
    row = reviews.case(conn, case_id, lock=True)
    if row["state"] != "queued":
        return {"state": row["state"], "processed": False}
    strips, observations, judges = reviews.evidence(conn, case_id)
    coverage, reason = marks.coverage(strips, observations, judges)
    if reason:
        return recheck(conn, case_id, reason, coverage)

    # 每次判定锁定当时采用的标定范围；基线缺失时先补建（兼容直接入库的标定数据）。
    calibration.ensure_baseline(conn)
    surface = materials.face(conn, row["face_code"])["surface"]
    rng = calibration.current_range(conn)
    corpus = calibration.corpus_rows(conn, rng["id"])
    basis = calibration.assess_surface_basis(corpus, surface)
    range_info = calibration.range_summary(conn, rng, corpus=corpus, basis=basis)
    # 回收单当前锁定当时采用的标定范围（判定细节与历史见 case_calibration_locks）。
    conn.execute(
        "UPDATE wipe_cases SET calibration_range_id=%s WHERE id=%s", (rng["id"], case_id)
    )

    if basis["status"] != "ok":
        calibration.record_lock(
            conn, case_id=case_id, job_id=row["job_id"], rng=rng, surface=surface,
            corpus=corpus, basis_status=basis["status"], result_state="recheck",
            reason=basis["reason"],
        )
        return recheck(
            conn, case_id, basis["reason"], coverage,
            calibration_range=range_info,
        )

    try:
        beta, limits, digest = ordinal.learn(corpus, judges)
    except ValueError as error:
        calibration.record_lock(
            conn, case_id=case_id, job_id=row["job_id"], rng=rng, surface=surface,
            corpus=corpus, basis_status="fit_failed", result_state="recheck",
            reason=str(error),
        )
        return recheck(
            conn, case_id, str(error), coverage,
            calibration_range=range_info,
        )

    estimates = []
    for strip in strips:
        relevant = [mark for mark in observations if mark["strip_code"] == strip["strip_code"]]
        quality, probability = ordinal.estimate({**strip, "surface": surface}, relevant, judges, beta, limits)
        estimates.append((case_id, strip["strip_code"], probability, quality, rng["id"]))
    offsets = {judge: round(float(beta[index + 4]), 6) for index, judge in enumerate(judges)}
    with conn.cursor() as cursor:
        cursor.executemany(
            "INSERT INTO wipe_estimates(case_id,strip_code,neutral_probability,latent_quality,range_id) "
            "VALUES (%s,%s,%s,%s,%s) "
            "ON CONFLICT (case_id,strip_code,range_id) DO UPDATE SET "
            "neutral_probability=EXCLUDED.neutral_probability,latent_quality=EXCLUDED.latent_quality",
            estimates,
        )
        cursor.executemany(
            "INSERT INTO reviewer_offsets(case_id,judge,offset_logit,range_id) "
            "VALUES (%s,%s,%s,%s) "
            "ON CONFLICT (case_id,judge,range_id) DO UPDATE SET offset_logit=EXCLUDED.offset_logit",
            [(case_id, judge, value, rng["id"]) for judge, value in offsets.items()],
        )
    state = "reusable" if all(item[2] >= 0.65 for item in estimates) else "rejected"
    conn.execute("UPDATE wipe_cases SET state=%s,model_digest=%s WHERE id=%s", (state, digest, case_id))
    lock = calibration.record_lock(
        conn, case_id=case_id, job_id=row["job_id"], rng=rng, surface=surface,
        corpus=corpus, basis_status="ok", result_state=state, reason=None,
    )
    return {
        "state": state,
        "digest": digest,
        "method": "Many-facet cumulative ordinal logistic model",
        "observations": len(corpus),
        "panel_coverage": coverage,
        "offsets": offsets,
        "strip_probabilities": {strip_code: probability for _, strip_code, probability, _, _ in estimates},
        "calibration_range": range_info,
        "range": range_info,
        "lock_id": lock["id"],
    }


def recheck(conn, case_id, reason, coverage, calibration_range=None):
    conn.execute("UPDATE wipe_cases SET state='recheck',hold_reason=%s WHERE id=%s", (reason, case_id))
    result = {"state": "recheck", "reason": reason, "panel_coverage": coverage}
    if calibration_range is not None:
        result["calibration_range"] = calibration_range
        result["range"] = calibration_range
    return result
