SET search_path TO flathr, public;

-- ============================================================
-- Utility helpers (unchanged logic, schema rename only)
-- ============================================================

-- ----------------------------
-- Safe text accessor
-- ----------------------------
CREATE OR REPLACE FUNCTION flathr.get_text(js JSONB, key TEXT)
RETURNS TEXT LANGUAGE sql IMMUTABLE AS $$
    SELECT NULLIF(js->>key, '');
$$;

-- ----------------------------
-- Safe integer accessor
-- ----------------------------
CREATE OR REPLACE FUNCTION flathr.get_int(js JSONB, key TEXT)
RETURNS INT LANGUAGE sql IMMUTABLE AS $$
    SELECT NULLIF(js->>key, '')::INT;
$$;

-- ----------------------------
-- Safe float accessor
-- ----------------------------
CREATE OR REPLACE FUNCTION flathr.get_float(js JSONB, key TEXT)
RETURNS FLOAT LANGUAGE sql IMMUTABLE AS $$
    SELECT NULLIF(js->>key, '')::FLOAT;
$$;

-- ----------------------------
-- Normalize DICOM date (YYYYMMDD)
-- ----------------------------
CREATE OR REPLACE FUNCTION flathr.normalize_date(val TEXT)
RETURNS DATE LANGUAGE sql IMMUTABLE AS $$
    SELECT CASE
        WHEN val IS NULL OR val = '' THEN NULL
        ELSE to_date(val, 'YYYYMMDD')
    END;
$$;

-- ----------------------------
-- Normalize DICOM time (HHMMSS.frac)
-- ----------------------------
CREATE OR REPLACE FUNCTION flathr.normalize_time(val TEXT)
RETURNS TIME LANGUAGE sql IMMUTABLE AS $$
    SELECT CASE
        WHEN val IS NULL OR val = '' THEN NULL
        ELSE substring(val FROM 1 FOR 6)::TIME
    END;
$$;

-- ----------------------------
-- Alternate safe date
-- ----------------------------
CREATE OR REPLACE FUNCTION flathr.to_date_safe(val TEXT)
RETURNS DATE LANGUAGE sql IMMUTABLE AS $$
    SELECT CASE
        WHEN val IS NULL OR val = '' THEN NULL
        ELSE to_date(val, 'YYYYMMDD')
    END;
$$;

-- ----------------------------
-- Alternate safe time
-- ----------------------------
CREATE OR REPLACE FUNCTION flathr.to_time_safe(val TEXT)
RETURNS TIME LANGUAGE sql IMMUTABLE AS $$
    SELECT CASE
        WHEN val IS NULL OR val = '' THEN NULL
        ELSE substring(val FROM 1 FOR 6)::TIME
    END;
$$;

-- ============================================================
-- Hierarchy ensure helpers (unchanged logic)
-- ============================================================

CREATE OR REPLACE FUNCTION flathr.ensure_patient(js JSONB)
RETURNS TEXT LANGUAGE plpgsql AS $$
DECLARE
    pid TEXT := js->>'PatientID';
BEGIN
    IF pid IS NULL THEN
        RETURN NULL;
    END IF;

    INSERT INTO flathr."Patient" (
        "PatientID",
        "PatientName",
        "PatientSex",
        "PatientBirthDate",
        "PatientBirthTime",
        "OtherPatientIDs"
    )
    VALUES (
        pid,
        js->>'PatientName',
        js->>'PatientSex',
        flathr.normalize_date(js->>'PatientBirthDate'),
        flathr.normalize_time(js->>'PatientBirthTime'),
        js->>'OtherPatientIDs'
    )
    ON CONFLICT ("PatientID") DO NOTHING;

    RETURN pid;
END;
$$;

CREATE OR REPLACE FUNCTION flathr.ensure_study(js JSONB, pid TEXT)
RETURNS TEXT LANGUAGE plpgsql AS $$
DECLARE
    uid TEXT := js->>'StudyInstanceUID';
BEGIN
    IF uid IS NULL THEN
        RETURN NULL;
    END IF;

    INSERT INTO flathr."Study" (
        "StudyInstanceUID",
        "PatientID",
        "StudyID",
        "AccessionNumber",
        "StudyDate",
        "StudyTime",
        "StudyDescription",
        "ReferringPhysicianName"
    )
    VALUES (
        uid,
        pid,
        js->>'StudyID',
        js->>'AccessionNumber',
        flathr.normalize_date(js->>'StudyDate'),
        flathr.normalize_time(js->>'StudyTime'),
        js->>'StudyDescription',
        js->>'ReferringPhysicianName'
    )
    ON CONFLICT ("StudyInstanceUID") DO NOTHING;

    RETURN uid;
END;
$$;

CREATE OR REPLACE FUNCTION flathr.ensure_series(js JSONB, study_uid TEXT)
RETURNS TEXT LANGUAGE plpgsql AS $$
DECLARE
    uid TEXT := js->>'SeriesInstanceUID';
BEGIN
    IF uid IS NULL THEN
        RETURN NULL;
    END IF;

    INSERT INTO flathr."Series" (
        "SeriesInstanceUID",
        "StudyInstanceUID",
        "SeriesNumber",
        "SeriesDate",
        "SeriesTime",
        "SeriesDescription",
        "Modality"
    )
    VALUES (
        uid,
        study_uid,
        js->>'SeriesNumber',
        flathr.normalize_date(js->>'SeriesDate'),
        flathr.normalize_time(js->>'SeriesTime'),
        js->>'SeriesDescription',
        js->>'Modality'
    )
    ON CONFLICT ("SeriesInstanceUID") DO NOTHING;

    RETURN uid;
END;
$$;

CREATE OR REPLACE FUNCTION flathr.ensure_instance(js JSONB, series_uid TEXT)
RETURNS TEXT LANGUAGE plpgsql AS $$
DECLARE
    uid TEXT := js->>'SOPInstanceUID';
BEGIN
    IF uid IS NULL THEN
        RETURN NULL;
    END IF;

    INSERT INTO flathr."Instance" AS inst (
        "SOPInstanceUID",
        "SeriesInstanceUID",
        "SOPClassUID",
        "InstanceNumber",
        "InstanceCreationDate",
        "InstanceCreationTime",
        "ImageType"
    )
    VALUES (
        uid,
        series_uid,
        js->>'SOPClassUID',
        js->>'InstanceNumber',
        flathr.normalize_date(js->>'InstanceCreationDate'),
        flathr.normalize_time(js->>'InstanceCreationTime'),
        js->>'ImageType'
    )
    ON CONFLICT ("SOPInstanceUID") DO UPDATE
    SET "ImageType" = COALESCE(EXCLUDED."ImageType", inst."ImageType");

    RETURN uid;
END;
$$;
