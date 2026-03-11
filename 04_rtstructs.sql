SET search_path TO flathr, public;

-- ============================================================
-- RTSTRUCT
-- ============================================================

-- ----------------------------
-- RTSTRUCT (Structure Set)
-- ----------------------------
CREATE TABLE IF NOT EXISTS flathr."RTSTRUCT" (
    "SOPInstanceUID" TEXT PRIMARY KEY,
    "SeriesInstanceUID" TEXT REFERENCES flathr."Series"("SeriesInstanceUID"),
    "StudyInstanceUID" TEXT,

    "SOPClassUID" TEXT,
    "StructureSetLabel" TEXT,
    "StructureSetName" TEXT,
    "StructureSetDescription" TEXT,

    "StructureSetDate" DATE,
    "StructureSetTime" TIME,

    "FrameOfReferenceUID" TEXT,

    "ReviewDate" DATE,
    "ReviewTime" TIME,
    "ReviewerName" TEXT
);

-- ----------------------------
-- StructureSetROISequence
-- ----------------------------
CREATE TABLE IF NOT EXISTS flathr."StructureSetROISequence" (
    "StructureSetROISequenceID" BIGSERIAL PRIMARY KEY,
    "SOPInstanceUID" TEXT REFERENCES flathr."RTSTRUCT"("SOPInstanceUID"),

    "ROINumber" INT,
    "ROIName" TEXT,
    "ROIGenerationAlgorithm" TEXT,
    "ReferencedFrameOfReferenceUID" TEXT
);

-- ----------------------------
-- ROIContourSequence
-- ----------------------------
CREATE TABLE IF NOT EXISTS flathr."ROIContourSequence" (
    "ROIContourSequenceID" BIGSERIAL PRIMARY KEY,
    "SOPInstanceUID" TEXT REFERENCES flathr."RTSTRUCT"("SOPInstanceUID"),

    "ReferencedROINumber" INT,
    "ROIDisplayColor" TEXT
);

-- ----------------------------
-- RTROIObservationsSequence
-- ----------------------------
CREATE TABLE IF NOT EXISTS flathr."RTROIObservationsSequence" (
    "RTROIObservationsSequenceID" BIGSERIAL PRIMARY KEY,
    "SOPInstanceUID" TEXT REFERENCES flathr."RTSTRUCT"("SOPInstanceUID"),

    "ObservationNumber" INT,
    "ReferencedROINumber" INT,
    "RTROIInterpretedType" TEXT,

    "CodeValue" TEXT,
    "CodeMeaning" TEXT,
    "CodingSchemeDesignator" TEXT,
    "CodingSchemeVersion" TEXT,
    "ContextUID" TEXT,
    "MappingResource" TEXT
);

-- ----------------------------
-- ContourImageSequence
-- ----------------------------
CREATE TABLE IF NOT EXISTS flathr."ContourImageSequence" (
    "ContourImageSequenceID" BIGSERIAL PRIMARY KEY,
    "SOPInstanceUID" TEXT REFERENCES flathr."RTSTRUCT"("SOPInstanceUID"),

    "ReferencedSOPClassUID" TEXT,
    "ReferencedSOPInstanceUID" TEXT,
    "SeriesInstanceUID" TEXT
);

-- ----------------------------
-- ContourSequence
-- ----------------------------
CREATE TABLE IF NOT EXISTS flathr."ContourSequence" (
    "ContourSequenceID" BIGSERIAL PRIMARY KEY,
    "SOPInstanceUID" TEXT REFERENCES flathr."RTSTRUCT"("SOPInstanceUID"),

    "ROINumber" INT,
    "ContourGeometricType" TEXT,
    "NumberOfContourPoints" INT,
    "ContourData" TEXT
);

-- ============================================================
-- RTSTRUCT LOADER
-- ============================================================

CREATE OR REPLACE FUNCTION flathr.load_RTSTRUCT(js JSONB)
RETURNS VOID LANGUAGE plpgsql AS $$
DECLARE
    uid TEXT;
    roi JSONB;
    obs JSONB;
    ctr JSONB;
    img JSONB;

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

    INSERT INTO flathr."RTSTRUCT" (
        "SOPInstanceUID",
        "SeriesInstanceUID",
        "StudyInstanceUID",
        "SOPClassUID",
        "StructureSetLabel",
        "StructureSetName",
        "StructureSetDescription",
        "StructureSetDate",
        "StructureSetTime",
        "FrameOfReferenceUID",
        "ReviewDate",
        "ReviewTime",
        "ReviewerName"
    )
    VALUES (
        uid,
        js->>'SeriesInstanceUID',
        js->>'StudyInstanceUID',
        js->>'SOPClassUID',
        js->>'StructureSetLabel',
        js->>'StructureSetName',
        js->>'StructureSetDescription',
        flathr.to_date_safe(js->>'StructureSetDate'),
        flathr.to_time_safe(js->>'StructureSetTime'),
        js->>'FrameOfReferenceUID',
        flathr.to_date_safe(js->>'ReviewDate'),
        flathr.to_time_safe(js->>'ReviewTime'),
        js->>'ReviewerName'
    )
    ON CONFLICT ("SOPInstanceUID") DO NOTHING;

    IF js ? 'StructureSetROISequence' THEN
        FOR roi IN SELECT * FROM jsonb_array_elements(js->'StructureSetROISequence')
        LOOP
            INSERT INTO flathr."StructureSetROISequence" (
                "SOPInstanceUID",
                "ROINumber",
                "ROIName",
                "ROIGenerationAlgorithm",
                "ReferencedFrameOfReferenceUID"
            )
            VALUES (
                uid,
                flathr.get_int(roi,'ROINumber'),
                flathr.get_text(roi,'ROIName'),
                flathr.get_text(roi,'ROIGenerationAlgorithm'),
                flathr.get_text(roi,'ReferencedFrameOfReferenceUID')
            );
        END LOOP;
    END IF;

    IF js ? 'RTROIObservationsSequence' THEN
        FOR obs IN SELECT * FROM jsonb_array_elements(js->'RTROIObservationsSequence')
        LOOP
            INSERT INTO flathr."RTROIObservationsSequence" (
                "SOPInstanceUID",
                "ObservationNumber",
                "ReferencedROINumber",
                "RTROIInterpretedType",
                "CodeValue",
                "CodeMeaning",
                "CodingSchemeDesignator",
                "CodingSchemeVersion",
                "ContextUID",
                "MappingResource"
            )
            VALUES (
                uid,
                flathr.get_int(obs,'ObservationNumber'),
                flathr.get_int(obs,'ReferencedROINumber'),
                flathr.get_text(obs,'RTROIInterpretedType'),
                flathr.get_text(obs,'CodeValue'),
                flathr.get_text(obs,'CodeMeaning'),
                flathr.get_text(obs,'CodingSchemeDesignator'),
                flathr.get_text(obs,'CodingSchemeVersion'),
                flathr.get_text(obs,'ContextUID'),
                flathr.get_text(obs,'MappingResource')
            );
        END LOOP;
    END IF;

    IF js ? 'ROIContourSequence' THEN
        FOR ctr IN SELECT * FROM jsonb_array_elements(js->'ROIContourSequence')
        LOOP
            INSERT INTO flathr."ROIContourSequence" (
                "SOPInstanceUID",
                "ReferencedROINumber",
                "ROIDisplayColor"
            )
            VALUES (
                uid,
                flathr.get_int(ctr,'ReferencedROINumber'),
                flathr.get_text(ctr,'ROIDisplayColor')
            );

            IF ctr ? 'ContourImageSequence' THEN
                FOR img IN SELECT * FROM jsonb_array_elements(ctr->'ContourImageSequence')
                LOOP
                    INSERT INTO flathr."ContourImageSequence" (
                        "SOPInstanceUID",
                        "ReferencedSOPClassUID",
                        "ReferencedSOPInstanceUID",
                        "SeriesInstanceUID"
                    )
                    VALUES (
                        uid,
                        flathr.get_text(img,'ReferencedSOPClassUID'),
                        flathr.get_text(img,'ReferencedSOPInstanceUID'),
                        js->>'SeriesInstanceUID'
                    );
                END LOOP;
            END IF;

            IF ctr ? 'ContourSequence' THEN
                FOR img IN SELECT * FROM jsonb_array_elements(ctr->'ContourSequence')
                LOOP
                    INSERT INTO flathr."ContourSequence" (
                        "SOPInstanceUID",
                        "ROINumber",
                        "ContourGeometricType",
                        "NumberOfContourPoints",
                        "ContourData"
                    )
                    VALUES (
                        uid,
                        flathr.get_int(ctr,'ReferencedROINumber'),
                        flathr.get_text(img,'ContourGeometricType'),
                        flathr.get_int(img,'NumberOfContourPoints'),
                        flathr.get_text(img,'ContourData')
                    );
                END LOOP;
            END IF;
        END LOOP;
    END IF;

END;
$$;
