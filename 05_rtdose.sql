SET search_path TO flathr, public;

-- ============================================================
-- RTDOSE
-- ============================================================

CREATE TABLE IF NOT EXISTS flathr."RTDOSE" (
    "SOPInstanceUID" TEXT PRIMARY KEY,

    "SeriesInstanceUID" TEXT REFERENCES flathr."Series"("SeriesInstanceUID"),
    "StudyInstanceUID" TEXT,
    "SOPClassUID" TEXT,

    "DoseType" TEXT,
    "DoseUnits" TEXT,
    "DoseSummationType" TEXT,

    "Rows" INT,
    "Columns" INT,
    "NumberOfFrames" INT,

    "PixelSpacing" TEXT,
    "SliceThickness" TEXT,
    "ImageOrientationPatient" TEXT,
    "ImagePositionPatient" TEXT,

    "DoseGridScaling" FLOAT,

    "FrameOfReferenceUID" TEXT,
    "TissueHeterogeneityCorrection" TEXT,

    "InstanceCreationDate" DATE,
    "InstanceCreationTime" TIME,

    "ReferencedRTPlanUID" TEXT,
    "ReferencedFractionGroupNumber" INT,
    "ReferencedBeamNumber" INT
);

-- ============================================================
-- RTDOSE LOADER
-- ============================================================

CREATE OR REPLACE FUNCTION flathr.load_RTDOSE(js JSONB)
RETURNS VOID LANGUAGE plpgsql AS $$
DECLARE
    uid TEXT;
    ref JSONB;
    frac JSONB;
    beam JSONB;

    ref_plan_uid TEXT;
    ref_fraction_group INT;
    ref_beam_number INT;

    pid TEXT;
    study_uid TEXT;
    series_uid TEXT;
BEGIN
    uid := js->>'SOPInstanceUID';
    IF uid IS NULL THEN
        RETURN;
    END IF;

    pid := flathr.ensure_patient(js);
    study_uid := flathr.ensure_study(js, pid);
    series_uid := flathr.ensure_series(js, study_uid);
    PERFORM flathr.ensure_instance(js, series_uid);

    IF js ? 'ReferencedRTPlanSequence' THEN
        ref := js->'ReferencedRTPlanSequence'->0;
        ref_plan_uid := ref->>'ReferencedSOPInstanceUID';

        IF ref ? 'ReferencedFractionGroupSequence' THEN
            frac := ref->'ReferencedFractionGroupSequence'->0;
            ref_fraction_group :=
                NULLIF(frac->>'ReferencedFractionGroupNumber','')::INT;

            IF frac ? 'ReferencedBeamSequence' THEN
                beam := frac->'ReferencedBeamSequence'->0;
                ref_beam_number :=
                    NULLIF(beam->>'ReferencedBeamNumber','')::INT;
            END IF;
        END IF;
    END IF;

    INSERT INTO flathr."RTDOSE" (
        "SOPInstanceUID",
        "SeriesInstanceUID",
        "StudyInstanceUID",
        "SOPClassUID",

        "DoseType",
        "DoseUnits",
        "DoseSummationType",

        "Rows",
        "Columns",
        "NumberOfFrames",

        "PixelSpacing",
        "SliceThickness",
        "ImageOrientationPatient",
        "ImagePositionPatient",

        "DoseGridScaling",

        "FrameOfReferenceUID",
        "TissueHeterogeneityCorrection",

        "InstanceCreationDate",
        "InstanceCreationTime",

        "ReferencedRTPlanUID",
        "ReferencedFractionGroupNumber",
        "ReferencedBeamNumber"
    )
    VALUES (
        uid,
        js->>'SeriesInstanceUID',
        js->>'StudyInstanceUID',
        js->>'SOPClassUID',

        js->>'DoseType',
        js->>'DoseUnits',
        js->>'DoseSummationType',

        NULLIF(js->>'Rows','')::INT,
        NULLIF(js->>'Columns','')::INT,
        NULLIF(js->>'NumberOfFrames','')::INT,

        js->>'PixelSpacing',
        js->>'SliceThickness',
        js->>'ImageOrientationPatient',
        js->>'ImagePositionPatient',

        NULLIF(js->>'DoseGridScaling','')::FLOAT,

        js->>'FrameOfReferenceUID',
        js->>'TissueHeterogeneityCorrection',

        flathr.normalize_date(js->>'InstanceCreationDate'),
        flathr.normalize_time(js->>'InstanceCreationTime'),

        ref_plan_uid,
        ref_fraction_group,
        ref_beam_number
    )
    ON CONFLICT ("SOPInstanceUID") DO NOTHING;

END;
$$;
