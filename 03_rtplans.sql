SET search_path TO flathr, public;

-- ============================================================
-- RTPLAN
-- ============================================================

-- ----------------------------
-- RTPlan
-- ----------------------------
CREATE TABLE IF NOT EXISTS flathr."RTPlan" (
    "SOPInstanceUID" TEXT PRIMARY KEY,
    "SeriesInstanceUID" TEXT REFERENCES flathr."Series"("SeriesInstanceUID"),

    "SOPClassUID" TEXT,
    "RTPlanLabel" TEXT,
    "RTPlanName" TEXT,
    "RTPlanDescription" TEXT,
    "ApprovalStatus" TEXT,
    "PlanIntent" TEXT,
    "RTPlanGeometry" TEXT,
    "PositionReferenceIndicator" TEXT,

    "RTPlanDate" DATE,
    "RTPlanTime" TIME,
    "ReviewDate" DATE,
    "ReviewTime" TIME,
    "ReviewerName" TEXT
);

-- ----------------------------
-- BeamSequence
-- ----------------------------
CREATE TABLE IF NOT EXISTS flathr."BeamSequence" (
    "BeamSequenceID" BIGSERIAL PRIMARY KEY,
    "SOPInstanceUID" TEXT REFERENCES flathr."RTPlan"("SOPInstanceUID"),

    "BeamNumber" INT,
    "BeamName" TEXT,
    "BeamType" TEXT,
    "BeamDescription" TEXT,
    "RadiationType" TEXT,
    "TreatmentMachineName" TEXT,
    "PrimaryDosimeterUnit" TEXT,
    "HighDoseTechniqueType" TEXT,

    "FinalCumulativeMetersetWeight" FLOAT,

    "NumberOfBlocks" INT,
    "NumberOfBoli" INT,
    "NumberOfCompensators" INT,
    "NumberOfControlPoints" INT,
    "NumberOfWedges" INT
);

-- ----------------------------
-- ControlPointSequence
-- ----------------------------
CREATE TABLE IF NOT EXISTS flathr."ControlPointSequence" (
    "ControlPointSequenceID" BIGSERIAL PRIMARY KEY,
    "BeamSequenceID" BIGINT REFERENCES flathr."BeamSequence"("BeamSequenceID"),

    "ControlPointIndex" INT,
    "CumulativeMetersetWeight" FLOAT,
    "DoseRateSet" FLOAT,

    "GantryAngle" FLOAT,
    "GantryRotationDirection" TEXT,

    "PatientSupportAngle" FLOAT,
    "PatientSupportRotationDirection" TEXT,

    "IsocenterPosition" TEXT,

    "NominalBeamEnergy" FLOAT,
    "SourceToSurfaceDistance" FLOAT,

    "TableTopVerticalPosition" FLOAT,
    "TableTopLongitudinalPosition" FLOAT,
    "TableTopLateralPosition" FLOAT,

    "TableTopPitchAngle" FLOAT,
    "TableTopPitchRotationDirection" TEXT,

    "TableTopRollAngle" FLOAT,
    "TableTopRollRotationDirection" TEXT,

    "TableTopEccentricAngle" FLOAT,
    "TableTopEccentricRotationDirection" TEXT
);

-- ----------------------------
-- DoseReferenceSequence
-- ----------------------------
CREATE TABLE IF NOT EXISTS flathr."DoseReferenceSequence" (
    "DoseReferenceSequenceID" BIGSERIAL PRIMARY KEY,
    "SOPInstanceUID" TEXT REFERENCES flathr."RTPlan"("SOPInstanceUID"),

    "DoseReferenceUID" TEXT,
    "DoseReferenceDescription" TEXT,
    "DoseReferenceType" TEXT,
    "DoseReferenceStructureType" TEXT,
    "DoseReferencePointCoordinates" TEXT,

    "TargetPrescriptionDose" FLOAT,
    "TargetMaximumDose" FLOAT,
    "OrganAtRiskMaximumDose" FLOAT,
    "DeliveryMaximumDose" FLOAT
);

-- ----------------------------
-- FractionGroupSequence
-- ----------------------------
CREATE TABLE IF NOT EXISTS flathr."FractionGroupSequence" (
    "FractionGroupSequenceID" BIGSERIAL PRIMARY KEY,
    "SOPInstanceUID" TEXT REFERENCES flathr."RTPlan"("SOPInstanceUID"),

    "FractionGroupNumber" INT,
    "NumberOfFractionsPlanned" INT,
    "NumberOfBeams" INT,
    "NumberOfBrachyApplicationSetups" INT,

    "FractionPattern" TEXT,
    "NumberOfFractionPatternDigitsPerDay" INT,
    "RepeatFractionCycleLength" INT
);

-- ----------------------------
-- ReferencedBeamSequence
-- ----------------------------
CREATE TABLE IF NOT EXISTS flathr."ReferencedBeamSequence" (
    "ReferencedBeamSequenceID" BIGSERIAL PRIMARY KEY,
    "FractionGroupSequenceID" BIGINT
        REFERENCES flathr."FractionGroupSequence"("FractionGroupSequenceID"),

    "ReferencedBeamNumber" INT,
    "BeamDose" FLOAT,
    "BeamMeterset" FLOAT,
    "BeamDoseType" TEXT,
    "ReferencedDoseReferenceUID" TEXT
);

-- ----------------------------
-- PatientSetupSequence
-- ----------------------------
CREATE TABLE IF NOT EXISTS flathr."PatientSetupSequence" (
    "PatientSetupSequenceID" BIGSERIAL PRIMARY KEY,
    "SOPInstanceUID" TEXT REFERENCES flathr."RTPlan"("SOPInstanceUID"),

    "PatientSetupNumber" INT,
    "PatientPosition" TEXT,
    "SetupTechnique" TEXT,
    "SetupTechniqueDescription" TEXT,

    "TableTopVerticalSetupDisplacement" FLOAT,
    "TableTopLongitudinalSetupDisplacement" FLOAT,
    "TableTopLateralSetupDisplacement" FLOAT
);

-- ----------------------------
-- ToleranceTableSequence
-- ----------------------------
CREATE TABLE IF NOT EXISTS flathr."ToleranceTableSequence" (
    "ToleranceTableSequenceID" BIGSERIAL PRIMARY KEY,
    "SOPInstanceUID" TEXT REFERENCES flathr."RTPlan"("SOPInstanceUID"),

    "ToleranceTableNumber" INT,
    "ToleranceTableLabel" TEXT,

    "GantryAngleTolerance" FLOAT,
    "BeamLimitingDeviceAngleTolerance" FLOAT,
    "PatientSupportAngleTolerance" FLOAT,
    "TableTopVerticalPositionTolerance" FLOAT,
    "TableTopLongitudinalPositionTolerance" FLOAT,
    "TableTopLateralPositionTolerance" FLOAT
);

-- ============================================================
-- RTPLAN LOADER
-- ============================================================

CREATE OR REPLACE FUNCTION flathr.load_RTPlan(js JSONB)
RETURNS VOID LANGUAGE plpgsql AS $$
DECLARE
    pid TEXT;
    study_uid TEXT;
    series_uid TEXT;
    sop_uid TEXT;

    beam JSONB;
    cp JSONB;
    dr JSONB;
    fg JSONB;
    ref_beam JSONB;
    setup JSONB;
    tol JSONB;

    v_beam_id BIGINT;
    v_fraction_group_id BIGINT;
BEGIN
    pid := flathr.ensure_patient(js);
    study_uid := flathr.ensure_study(js, pid);
    series_uid := flathr.ensure_series(js, study_uid);
    sop_uid := flathr.ensure_instance(js, series_uid);

    INSERT INTO flathr."RTPlan" (
        "SOPInstanceUID",
        "SeriesInstanceUID",
        "SOPClassUID",
        "RTPlanLabel",
        "RTPlanName",
        "RTPlanDescription",
        "ApprovalStatus",
        "PlanIntent",
        "RTPlanGeometry",
        "PositionReferenceIndicator",
        "RTPlanDate",
        "RTPlanTime",
        "ReviewDate",
        "ReviewTime",
        "ReviewerName"
    )
    VALUES (
        sop_uid,
        series_uid,
        flathr.get_text(js,'SOPClassUID'),
        flathr.get_text(js,'RTPlanLabel'),
        flathr.get_text(js,'RTPlanName'),
        flathr.get_text(js,'RTPlanDescription'),
        flathr.get_text(js,'ApprovalStatus'),
        flathr.get_text(js,'PlanIntent'),
        flathr.get_text(js,'RTPlanGeometry'),
        flathr.get_text(js,'PositionReferenceIndicator'),
        flathr.normalize_date(flathr.get_text(js,'RTPlanDate')),
        flathr.normalize_time(flathr.get_text(js,'RTPlanTime')),
        flathr.normalize_date(flathr.get_text(js,'ReviewDate')),
        flathr.normalize_time(flathr.get_text(js,'ReviewTime')),
        flathr.get_text(js,'ReviewerName')
    )
    ON CONFLICT ("SOPInstanceUID") DO NOTHING;

    IF js ? 'BeamSequence' THEN
        FOR beam IN SELECT * FROM jsonb_array_elements(js->'BeamSequence')
        LOOP
            INSERT INTO flathr."BeamSequence" (
                "SOPInstanceUID",
                "BeamNumber",
                "BeamName",
                "BeamType",
                "BeamDescription",
                "RadiationType",
                "TreatmentMachineName",
                "PrimaryDosimeterUnit",
                "HighDoseTechniqueType",
                "FinalCumulativeMetersetWeight",
                "NumberOfBlocks",
                "NumberOfBoli",
                "NumberOfCompensators",
                "NumberOfControlPoints",
                "NumberOfWedges"
            )
            VALUES (
                sop_uid,
                flathr.get_int(beam,'BeamNumber'),
                flathr.get_text(beam,'BeamName'),
                flathr.get_text(beam,'BeamType'),
                flathr.get_text(beam,'BeamDescription'),
                flathr.get_text(beam,'RadiationType'),
                flathr.get_text(beam,'TreatmentMachineName'),
                flathr.get_text(beam,'PrimaryDosimeterUnit'),
                flathr.get_text(beam,'HighDoseTechniqueType'),
                flathr.get_float(beam,'FinalCumulativeMetersetWeight'),
                flathr.get_int(beam,'NumberOfBlocks'),
                flathr.get_int(beam,'NumberOfBoli'),
                flathr.get_int(beam,'NumberOfCompensators'),
                flathr.get_int(beam,'NumberOfControlPoints'),
                flathr.get_int(beam,'NumberOfWedges')
            )
            RETURNING "BeamSequenceID" INTO v_beam_id;

            IF beam ? 'ControlPointSequence' THEN
                FOR cp IN SELECT * FROM jsonb_array_elements(beam->'ControlPointSequence')
                LOOP
                    INSERT INTO flathr."ControlPointSequence" (
                        "BeamSequenceID",
                        "ControlPointIndex",
                        "CumulativeMetersetWeight",
                        "DoseRateSet",
                        "GantryAngle",
                        "GantryRotationDirection",
                        "PatientSupportAngle",
                        "PatientSupportRotationDirection",
                        "IsocenterPosition",
                        "NominalBeamEnergy",
                        "SourceToSurfaceDistance",
                        "TableTopVerticalPosition",
                        "TableTopLongitudinalPosition",
                        "TableTopLateralPosition",
                        "TableTopPitchAngle",
                        "TableTopPitchRotationDirection",
                        "TableTopRollAngle",
                        "TableTopRollRotationDirection",
                        "TableTopEccentricAngle",
                        "TableTopEccentricRotationDirection"
                    )
                    VALUES (
                        v_beam_id,
                        flathr.get_int(cp,'ControlPointIndex'),
                        flathr.get_float(cp,'CumulativeMetersetWeight'),
                        flathr.get_float(cp,'DoseRateSet'),
                        flathr.get_float(cp,'GantryAngle'),
                        flathr.get_text(cp,'GantryRotationDirection'),
                        flathr.get_float(cp,'PatientSupportAngle'),
                        flathr.get_text(cp,'PatientSupportRotationDirection'),
                        flathr.get_text(cp,'IsocenterPosition'),
                        flathr.get_float(cp,'NominalBeamEnergy'),
                        flathr.get_float(cp,'SourceToSurfaceDistance'),
                        flathr.get_float(cp,'TableTopVerticalPosition'),
                        flathr.get_float(cp,'TableTopLongitudinalPosition'),
                        flathr.get_float(cp,'TableTopLateralPosition'),
                        flathr.get_float(cp,'TableTopPitchAngle'),
                        flathr.get_text(cp,'TableTopPitchRotationDirection'),
                        flathr.get_float(cp,'TableTopRollAngle'),
                        flathr.get_text(cp,'TableTopRollRotationDirection'),
                        flathr.get_float(cp,'TableTopEccentricAngle'),
                        flathr.get_text(cp,'TableTopEccentricRotationDirection')
                    );
                END LOOP;
            END IF;
        END LOOP;
    END IF;

    IF js ? 'DoseReferenceSequence' THEN
        FOR dr IN SELECT * FROM jsonb_array_elements(js->'DoseReferenceSequence')
        LOOP
            INSERT INTO flathr."DoseReferenceSequence" (
                "SOPInstanceUID",
                "DoseReferenceUID",
                "DoseReferenceDescription",
                "DoseReferenceType",
                "DoseReferenceStructureType",
                "DoseReferencePointCoordinates",
                "TargetPrescriptionDose",
                "TargetMaximumDose",
                "OrganAtRiskMaximumDose",
                "DeliveryMaximumDose"
            )
            VALUES (
                sop_uid,
                flathr.get_text(dr,'DoseReferenceUID'),
                flathr.get_text(dr,'DoseReferenceDescription'),
                flathr.get_text(dr,'DoseReferenceType'),
                flathr.get_text(dr,'DoseReferenceStructureType'),
                flathr.get_text(dr,'DoseReferencePointCoordinates'),
                flathr.get_float(dr,'TargetPrescriptionDose'),
                flathr.get_float(dr,'TargetMaximumDose'),
                flathr.get_float(dr,'OrganAtRiskMaximumDose'),
                flathr.get_float(dr,'DeliveryMaximumDose')
            );
        END LOOP;
    END IF;

    IF js ? 'FractionGroupSequence' THEN
        FOR fg IN SELECT * FROM jsonb_array_elements(js->'FractionGroupSequence')
        LOOP
            INSERT INTO flathr."FractionGroupSequence" (
                "SOPInstanceUID",
                "FractionGroupNumber",
                "NumberOfFractionsPlanned",
                "NumberOfBeams",
                "NumberOfBrachyApplicationSetups",
                "FractionPattern",
                "NumberOfFractionPatternDigitsPerDay",
                "RepeatFractionCycleLength"
            )
            VALUES (
                sop_uid,
                flathr.get_int(fg,'FractionGroupNumber'),
                flathr.get_int(fg,'NumberOfFractionsPlanned'),
                flathr.get_int(fg,'NumberOfBeams'),
                flathr.get_int(fg,'NumberOfBrachyApplicationSetups'),
                flathr.get_text(fg,'FractionPattern'),
                flathr.get_int(fg,'NumberOfFractionPatternDigitsPerDay'),
                flathr.get_int(fg,'RepeatFractionCycleLength')
            )
            RETURNING "FractionGroupSequenceID" INTO v_fraction_group_id;

            IF fg ? 'ReferencedBeamSequence' THEN
                FOR ref_beam IN SELECT * FROM jsonb_array_elements(fg->'ReferencedBeamSequence')
                LOOP
                    INSERT INTO flathr."ReferencedBeamSequence" (
                        "FractionGroupSequenceID",
                        "ReferencedBeamNumber",
                        "BeamDose",
                        "BeamMeterset",
                        "BeamDoseType",
                        "ReferencedDoseReferenceUID"
                    )
                    VALUES (
                        v_fraction_group_id,
                        flathr.get_int(ref_beam,'ReferencedBeamNumber'),
                        flathr.get_float(ref_beam,'BeamDose'),
                        flathr.get_float(ref_beam,'BeamMeterset'),
                        flathr.get_text(ref_beam,'BeamDoseType'),
                        flathr.get_text(ref_beam,'ReferencedDoseReferenceUID')
                    );
                END LOOP;
            END IF;
        END LOOP;
    END IF;

    IF js ? 'PatientSetupSequence' THEN
        FOR setup IN SELECT * FROM jsonb_array_elements(js->'PatientSetupSequence')
        LOOP
            INSERT INTO flathr."PatientSetupSequence" (
                "SOPInstanceUID",
                "PatientSetupNumber",
                "PatientPosition",
                "SetupTechnique",
                "SetupTechniqueDescription",
                "TableTopVerticalSetupDisplacement",
                "TableTopLongitudinalSetupDisplacement",
                "TableTopLateralSetupDisplacement"
            )
            VALUES (
                sop_uid,
                flathr.get_int(setup,'PatientSetupNumber'),
                flathr.get_text(setup,'PatientPosition'),
                flathr.get_text(setup,'SetupTechnique'),
                flathr.get_text(setup,'SetupTechniqueDescription'),
                flathr.get_float(setup,'TableTopVerticalSetupDisplacement'),
                flathr.get_float(setup,'TableTopLongitudinalSetupDisplacement'),
                flathr.get_float(setup,'TableTopLateralSetupDisplacement')
            );
        END LOOP;
    END IF;

    IF js ? 'ToleranceTableSequence' THEN
        FOR tol IN SELECT * FROM jsonb_array_elements(js->'ToleranceTableSequence')
        LOOP
            INSERT INTO flathr."ToleranceTableSequence" (
                "SOPInstanceUID",
                "ToleranceTableNumber",
                "ToleranceTableLabel",
                "GantryAngleTolerance",
                "BeamLimitingDeviceAngleTolerance",
                "PatientSupportAngleTolerance",
                "TableTopVerticalPositionTolerance",
                "TableTopLongitudinalPositionTolerance",
                "TableTopLateralPositionTolerance"
            )
            VALUES (
                sop_uid,
                flathr.get_int(tol,'ToleranceTableNumber'),
                flathr.get_text(tol,'ToleranceTableLabel'),
                flathr.get_float(tol,'GantryAngleTolerance'),
                flathr.get_float(tol,'BeamLimitingDeviceAngleTolerance'),
                flathr.get_float(tol,'PatientSupportAngleTolerance'),
                flathr.get_float(tol,'TableTopVerticalPositionTolerance'),
                flathr.get_float(tol,'TableTopLongitudinalPositionTolerance'),
                flathr.get_float(tol,'TableTopLateralPositionTolerance')
            );
        END LOOP;
    END IF;

END;
$$;
