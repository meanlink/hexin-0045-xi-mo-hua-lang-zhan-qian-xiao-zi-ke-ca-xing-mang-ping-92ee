-- 标定范围（calibration range）：共同样条标定记录按补录批次形成不可变范围版本。
-- 每次判定锁定当时采用的范围；晚到的共同样条补录产生新的 supplement 范围，
-- 已入柜回收单不回溯，先前结论按原范围保留可查。

CREATE TABLE calibration_ranges (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    range_code text NOT NULL UNIQUE,
    batch_key text NOT NULL UNIQUE,
    kind text NOT NULL CHECK (kind IN ('baseline', 'supplement')),
    surfaces text[] NOT NULL DEFAULT '{}',
    record_count integer NOT NULL CHECK (record_count >= 0),
    digest text NOT NULL,
    note text,
    created_by bigint REFERENCES users(id),
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE SEQUENCE calibration_range_code_seq START 1;

-- 基线范围承接初始共同样条（种子固定的 216 条）；迁移时先建行以便历史结论回填。
INSERT INTO calibration_ranges (range_code, batch_key, kind, surfaces, record_count, digest, note)
VALUES ('CAL-BASELINE', 'baseline', 'baseline', '{}', 0, '', '初始共同样条标定范围（覆膜/消光/涂层基线）');

ALTER TABLE wipe_calibration ADD COLUMN range_id bigint REFERENCES calibration_ranges(id);
CREATE INDEX idx_wipe_calibration_range ON wipe_calibration(range_id);

-- 每次评分判定锁定一条范围依据（含因表面依据不足而留重评的判定）。
CREATE TABLE case_calibration_locks (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    case_id bigint NOT NULL REFERENCES wipe_cases,
    range_id bigint NOT NULL REFERENCES calibration_ranges,
    job_id bigint REFERENCES jobs(id),
    face_surface text NOT NULL CHECK (face_surface IN ('matte', 'laminate', 'coated')),
    basis_status text NOT NULL CHECK (basis_status IN (
        'ok', 'missing_surface_basis', 'insufficient_surface_history', 'fit_failed')),
    result_state text NOT NULL,
    reason text,
    surface_records integer NOT NULL DEFAULT 0 CHECK (surface_records >= 0),
    corpus_records integer NOT NULL DEFAULT 0 CHECK (corpus_records >= 0),
    corpus_digest text NOT NULL,
    locked_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (case_id, job_id)
);
CREATE INDEX idx_case_calibration_locks_case ON case_calibration_locks(case_id, id);

-- 回收单当前判定锁定的标定范围（每次评分刷新；完整历史见 case_calibration_locks）。
ALTER TABLE wipe_cases ADD COLUMN calibration_range_id bigint REFERENCES calibration_ranges(id);

-- 评分结论按范围版本保存：同一回收单在不同范围下的结论互不覆盖，可按原范围回读。
ALTER TABLE wipe_estimates ADD COLUMN range_id bigint REFERENCES calibration_ranges(id);
UPDATE wipe_estimates
SET range_id = (SELECT id FROM calibration_ranges WHERE batch_key = 'baseline')
WHERE range_id IS NULL;
ALTER TABLE wipe_estimates DROP CONSTRAINT wipe_estimates_pkey;
ALTER TABLE wipe_estimates ALTER COLUMN range_id SET NOT NULL;
ALTER TABLE wipe_estimates ADD CONSTRAINT wipe_estimates_pkey PRIMARY KEY (case_id, strip_code, range_id);

ALTER TABLE reviewer_offsets ADD COLUMN range_id bigint REFERENCES calibration_ranges(id);
UPDATE reviewer_offsets
SET range_id = (SELECT id FROM calibration_ranges WHERE batch_key = 'baseline')
WHERE range_id IS NULL;
ALTER TABLE reviewer_offsets DROP CONSTRAINT reviewer_offsets_pkey;
ALTER TABLE reviewer_offsets ALTER COLUMN range_id SET NOT NULL;
ALTER TABLE reviewer_offsets ADD CONSTRAINT reviewer_offsets_pkey PRIMARY KEY (case_id, judge, range_id);
