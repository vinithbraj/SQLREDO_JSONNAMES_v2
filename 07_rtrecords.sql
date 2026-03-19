SET search_path TO flathr, public;

-- ============================================================
-- RTRECORD
-- ============================================================

CREATE TABLE flathr."RTRECORD" (
    "SOPInstanceUID" TEXT PRIMARY KEY,
    "SeriesInstanceUID" TEXT REFERENCES flathr."Series"("SeriesInstanceUID"),
    "StudyInstanceUID" TEXT,

    "SOPClassUID" TEXT,
    "TreatmentSessionUID" TEXT,
    "TreatmentDate" DATE,
    "TreatmentTime" TIME,
    "TreatmentDeliveryType" TEXT,

    "ReferencedRTPlanSOPInstanceUID" TEXT
);

-- ----------------------------
-- TreatmentMachineSequence
-- ----------------------------
CREATE TABLE IF NOT EXISTS flathr."TreatmentMachineSequence" (
    "TreatmentMachineSequenceID" BIGSERIAL PRIMARY KEY,
    "SOPInstanceUID" TEXT REFERENCES flathr."RTRECORD"("SOPInstanceUID"),

    "TreatmentMachineName" TEXT,
    "TreatmentMachineType" TEXT,
    "TreatmentDeliveryType" TEXT
);

-- ----------------------------
-- TreatmentSessionBeamSequence
-- ----------------------------
CREATE TABLE IF NOT EXISTS flathr."TreatmentSessionBeamSequence" (
    "TreatmentSessionBeamSequenceID" BIGSERIAL PRIMARY KEY,
    "SOPInstanceUID" TEXT REFERENCES flathr."RTRECORD"("SOPInstanceUID"),

    "BeamNumber" INT,
    "TreatmentDeliveryType" TEXT,
    "ReferencedBeamNumber" INT,
    "CurrentFractionNumber" INT,
    "TreatmentTerminationStatus" TEXT
);

ALTER TABLE flathr."TreatmentSessionBeamSequence"
    ADD COLUMN IF NOT EXISTS "ReferencedBeamNumber" INT,
    ADD COLUMN IF NOT EXISTS "CurrentFractionNumber" INT,
    ADD COLUMN IF NOT EXISTS "TreatmentTerminationStatus" TEXT;

-- ----------------------------
-- BeamLimitingDevicePositionSequence
-- ----------------------------
CREATE TABLE IF NOT EXISTS flathr."BeamLimitingDevicePositionSequence" (
    "BeamLimitingDevicePositionSequenceID" BIGSERIAL PRIMARY KEY,
    "TreatmentSessionBeamSequenceID" BIGINT
        REFERENCES flathr."TreatmentSessionBeamSequence"("TreatmentSessionBeamSequenceID"),

    "RTBeamLimitingDeviceType" TEXT,
    "LeafJawPositions" TEXT
);

-- ----------------------------
-- ControlPointDeliverySequence
-- ----------------------------
CREATE TABLE IF NOT EXISTS flathr."ControlPointDeliverySequence" (
    "ControlPointDeliverySequenceID" BIGSERIAL PRIMARY KEY,
    "TreatmentSessionBeamSequenceID" BIGINT
        REFERENCES flathr."TreatmentSessionBeamSequence"("TreatmentSessionBeamSequenceID"),

    "ControlPointIndex" INT,
    "DeliveredMeterset" FLOAT,
    "DoseRateDelivered" FLOAT
);

-- ----------------------------
-- ReferencedCalculatedDoseReferenceSequence
-- ----------------------------
CREATE TABLE IF NOT EXISTS flathr."ReferencedCalculatedDoseReferenceSequence" (
    "ReferencedCalculatedDoseReferenceSequenceID" BIGSERIAL PRIMARY KEY,
    "TreatmentSessionBeamSequenceID" BIGINT
        REFERENCES flathr."TreatmentSessionBeamSequence"("TreatmentSessionBeamSequenceID"),

    "DoseReferenceUID" TEXT,
    "ReferencedDoseReferenceNumber" INT
);

-- ============================================================
-- RTRECORD LOADER
-- ============================================================

CREATE OR REPLACE FUNCTION flathr.load_RTRECORD(js JSONB)
RETURNS VOID LANGUAGE plpgsql AS $$
DECLARE
    uid TEXT;
    beam JSONB;
    dev JSONB;
    cp JSONB;
    dr JSONB;

    pid TEXT;
    study_uid TEXT;
    series_uid TEXT;

    v_beam_id BIGINT;
BEGIN
    uid := js->>'SOPInstanceUID';
    IF uid IS NULL THEN
        RETURN;
    END IF;

    pid := flathr.ensure_patient(js);
    study_uid := flathr.ensure_study(js, pid);
    series_uid := flathr.ensure_series(js, study_uid);
    PERFORM flathr.ensure_instance(js, series_uid);

    INSERT INTO flathr."RTRECORD" (
        "SOPInstanceUID",
        "SeriesInstanceUID",
        "StudyInstanceUID",
        "SOPClassUID",
        "TreatmentSessionUID",
        "TreatmentDate",
        "TreatmentTime",
        "TreatmentDeliveryType",
        "ReferencedRTPlanSOPInstanceUID"
    )
    VALUES (
        uid,
        js->>'SeriesInstanceUID',
        js->>'StudyInstanceUID',
        js->>'SOPClassUID',
        js->>'TreatmentSessionUID',
        flathr.normalize_date(js->>'TreatmentDate'),
        flathr.normalize_time(js->>'TreatmentTime'),
        js->>'TreatmentDeliveryType',
        js->'ReferencedRTPlanSequence'->0->>'ReferencedSOPInstanceUID'
    )
    ON CONFLICT ("SOPInstanceUID") DO NOTHING;


    IF js ? 'TreatmentMachineSequence' THEN
        FOR beam IN SELECT * FROM jsonb_array_elements(js->'TreatmentMachineSequence')
        LOOP
            INSERT INTO flathr."TreatmentMachineSequence" (
                "SOPInstanceUID",
                "TreatmentMachineName",
                "TreatmentMachineType",
                "TreatmentDeliveryType"
            )
            VALUES (
                uid,
                flathr.get_text(beam,'TreatmentMachineName'),
                flathr.get_text(beam,'TreatmentMachineType'),
                flathr.get_text(beam,'TreatmentDeliveryType')
            );
        END LOOP;
    END IF;

    IF js ? 'TreatmentSessionBeamSequence' THEN
        FOR beam IN SELECT * FROM jsonb_array_elements(js->'TreatmentSessionBeamSequence')
        LOOP
            INSERT INTO flathr."TreatmentSessionBeamSequence" (
                "SOPInstanceUID",
                "BeamNumber",
                "TreatmentDeliveryType",
                "ReferencedBeamNumber",
                "CurrentFractionNumber",
                "TreatmentTerminationStatus"
            )
            VALUES (
                uid,
                flathr.get_int(beam,'BeamNumber'),
                flathr.get_text(beam,'TreatmentDeliveryType'),
                flathr.get_int(beam,'ReferencedBeamNumber'),
                flathr.get_int(beam,'CurrentFractionNumber'),
                flathr.get_text(beam,'TreatmentTerminationStatus')
            )
            RETURNING "TreatmentSessionBeamSequenceID" INTO v_beam_id;

            IF beam ? 'BeamLimitingDevicePositionSequence' THEN
                FOR dev IN SELECT * FROM jsonb_array_elements(beam->'BeamLimitingDevicePositionSequence')
                LOOP
                    INSERT INTO flathr."BeamLimitingDevicePositionSequence" (
                        "TreatmentSessionBeamSequenceID",
                        "RTBeamLimitingDeviceType",
                        "LeafJawPositions"
                    )
                    VALUES (
                        v_beam_id,
                        flathr.get_text(dev,'RTBeamLimitingDeviceType'),
                        flathr.get_text(dev,'LeafJawPositions')
                    );
                END LOOP;
            END IF;

            IF beam ? 'ControlPointDeliverySequence' THEN
                FOR cp IN SELECT * FROM jsonb_array_elements(beam->'ControlPointDeliverySequence')
                LOOP
                    INSERT INTO flathr."ControlPointDeliverySequence" (
                        "TreatmentSessionBeamSequenceID",
                        "ControlPointIndex",
                        "DeliveredMeterset",
                        "DoseRateDelivered"
                    )
                    VALUES (
                        v_beam_id,
                        flathr.get_int(cp,'ControlPointIndex'),
                        flathr.get_float(cp,'DeliveredMeterset'),
                        flathr.get_float(cp,'DoseRateDelivered')
                    );
                END LOOP;
            END IF;

            IF beam ? 'ReferencedCalculatedDoseReferenceSequence' THEN
                FOR dr IN SELECT * FROM jsonb_array_elements(beam->'ReferencedCalculatedDoseReferenceSequence')
                LOOP
                    INSERT INTO flathr."ReferencedCalculatedDoseReferenceSequence" (
                        "TreatmentSessionBeamSequenceID",
                        "DoseReferenceUID",
                        "ReferencedDoseReferenceNumber"
                    )
                    VALUES (
                        v_beam_id,
                        flathr.get_text(dr,'DoseReferenceUID'),
                        flathr.get_int(dr,'ReferencedDoseReferenceNumber')
                    );
                END LOOP;
            END IF;
        END LOOP;
    END IF;

END;
$$;
