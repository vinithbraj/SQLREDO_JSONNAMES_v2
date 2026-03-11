SET search_path TO flathr, public;

-- ============================================================
-- REG (Registration)
-- ============================================================

CREATE TABLE IF NOT EXISTS flathr."REG" (
    "SOPInstanceUID" TEXT PRIMARY KEY,
    "SeriesInstanceUID" TEXT REFERENCES flathr."Series"("SeriesInstanceUID"),
    "StudyInstanceUID" TEXT,

    "SOPClassUID" TEXT,
    "RegistrationType" TEXT,
    "FrameOfReferenceUID" TEXT,
    "ReferencedFrameOfReferenceUID" TEXT,

    "ContentDate" DATE,
    "ContentTime" TIME
);

-- ----------------------------
-- RegistrationSequence
-- ----------------------------
CREATE TABLE IF NOT EXISTS flathr."RegistrationSequence" (
    "RegistrationSequenceID" BIGSERIAL PRIMARY KEY,
    "SOPInstanceUID" TEXT REFERENCES flathr."REG"("SOPInstanceUID"),

    "FrameOfReferenceUID" TEXT,
    "ReferencedFrameOfReferenceUID" TEXT
);

-- ----------------------------
-- MatrixRegistrationSequence
-- ----------------------------
CREATE TABLE IF NOT EXISTS flathr."MatrixRegistrationSequence" (
    "MatrixRegistrationSequenceID" BIGSERIAL PRIMARY KEY,
    "RegistrationSequenceID" BIGINT
        REFERENCES flathr."RegistrationSequence"("RegistrationSequenceID"),

    "FrameOfReferenceTransformationMatrix" TEXT
);

-- ----------------------------
-- ReferencedSeriesSequence
-- ----------------------------
CREATE TABLE IF NOT EXISTS flathr."ReferencedSeriesSequence" (
    "ReferencedSeriesSequenceID" BIGSERIAL PRIMARY KEY,
    "RegistrationSequenceID" BIGINT
        REFERENCES flathr."RegistrationSequence"("RegistrationSequenceID"),

    "SeriesInstanceUID" TEXT
);

-- ============================================================
-- REG LOADER
-- ============================================================

CREATE OR REPLACE FUNCTION flathr.load_REG(js JSONB)
RETURNS VOID LANGUAGE plpgsql AS $$
DECLARE
    uid TEXT;
    reg JSONB;
    mat JSONB;
    ref JSONB;

    pid TEXT;
    study_uid TEXT;
    series_uid TEXT;

    v_reg_id BIGINT;
BEGIN
    uid := js->>'SOPInstanceUID';
    IF uid IS NULL THEN
        RETURN;
    END IF;

    pid := flathr.ensure_patient(js);
    study_uid := flathr.ensure_study(js, pid);
    series_uid := flathr.ensure_series(js, study_uid);
    PERFORM flathr.ensure_instance(js, series_uid);

    INSERT INTO flathr."REG" (
        "SOPInstanceUID",
        "SeriesInstanceUID",
        "StudyInstanceUID",
        "SOPClassUID",
        "RegistrationType",
        "FrameOfReferenceUID",
        "ReferencedFrameOfReferenceUID",
        "ContentDate",
        "ContentTime"
    )
    VALUES (
        uid,
        js->>'SeriesInstanceUID',
        js->>'StudyInstanceUID',
        js->>'SOPClassUID',
        js->>'RegistrationType',
        js->>'FrameOfReferenceUID',
        js->>'ReferencedFrameOfReferenceUID',
        flathr.normalize_date(js->>'ContentDate'),
        flathr.normalize_time(js->>'ContentTime')
    )
    ON CONFLICT ("SOPInstanceUID") DO NOTHING;

    IF js ? 'RegistrationSequence' THEN
        FOR reg IN SELECT * FROM jsonb_array_elements(js->'RegistrationSequence')
        LOOP
            INSERT INTO flathr."RegistrationSequence" (
                "SOPInstanceUID",
                "FrameOfReferenceUID",
                "ReferencedFrameOfReferenceUID"
            )
            VALUES (
                uid,
                flathr.get_text(reg,'FrameOfReferenceUID'),
                flathr.get_text(reg,'ReferencedFrameOfReferenceUID')
            )
            RETURNING "RegistrationSequenceID" INTO v_reg_id;

            IF reg ? 'MatrixRegistrationSequence' THEN
                FOR mat IN SELECT * FROM jsonb_array_elements(reg->'MatrixRegistrationSequence')
                LOOP
                    INSERT INTO flathr."MatrixRegistrationSequence" (
                        "RegistrationSequenceID",
                        "FrameOfReferenceTransformationMatrix"
                    )
                    VALUES (
                        v_reg_id,
                        flathr.get_text(mat,'FrameOfReferenceTransformationMatrix')
                    );
                END LOOP;
            END IF;

            IF reg ? 'ReferencedSeriesSequence' THEN
                FOR ref IN SELECT * FROM jsonb_array_elements(reg->'ReferencedSeriesSequence')
                LOOP
                    INSERT INTO flathr."ReferencedSeriesSequence" (
                        "RegistrationSequenceID",
                        "SeriesInstanceUID"
                    )
                    VALUES (
                        v_reg_id,
                        flathr.get_text(ref,'SeriesInstanceUID')
                    );
                END LOOP;
            END IF;
        END LOOP;
    END IF;

END;
$$;
