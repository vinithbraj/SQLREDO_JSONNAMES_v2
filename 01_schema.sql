SET search_path TO flathr, public;

-- ============================================================
-- CREATE SCHEMA
-- ============================================================
CREATE SCHEMA IF NOT EXISTS flathr;

-- ============================================================
-- CORE HIERARCHY TABLES
-- (JSON-exact table and column names)
-- ============================================================

-- ----------------------------
-- Patient
-- ----------------------------
CREATE TABLE IF NOT EXISTS flathr."Patient" (
    "PatientID" TEXT PRIMARY KEY,
    "PatientName" TEXT,
    "PatientSex" TEXT,
    "PatientBirthDate" DATE,
    "PatientBirthTime" TIME,
    "OtherPatientIDs" TEXT
);

-- ----------------------------
-- Study
-- ----------------------------
CREATE TABLE IF NOT EXISTS flathr."Study" (
    "StudyInstanceUID" TEXT PRIMARY KEY,
    "PatientID" TEXT REFERENCES flathr."Patient"("PatientID"),
    "StudyID" TEXT,
    "AccessionNumber" TEXT,
    "StudyDate" DATE,
    "StudyTime" TIME,
    "StudyDescription" TEXT,
    "ReferringPhysicianName" TEXT
);

-- ----------------------------
-- Series
-- ----------------------------
CREATE TABLE IF NOT EXISTS flathr."Series" (
    "SeriesInstanceUID" TEXT PRIMARY KEY,
    "StudyInstanceUID" TEXT REFERENCES flathr."Study"("StudyInstanceUID"),
    "SeriesNumber" TEXT,
    "SeriesDate" DATE,
    "SeriesTime" TIME,
    "SeriesDescription" TEXT,
    "Modality" TEXT
);

-- ----------------------------
-- Instance
-- ----------------------------
CREATE TABLE IF NOT EXISTS flathr."Instance" (
    "SOPInstanceUID" TEXT PRIMARY KEY,
    "SeriesInstanceUID" TEXT REFERENCES flathr."Series"("SeriesInstanceUID"),
    "SOPClassUID" TEXT,
    "InstanceNumber" TEXT,
    "InstanceCreationDate" DATE,
    "InstanceCreationTime" TIME,
    "ImageType" TEXT
);

-- Existing deployments may already have flathr."Instance" from an older
-- version of this script. Keep the migration non-destructive and idempotent.
ALTER TABLE IF EXISTS flathr."Instance"
ADD COLUMN IF NOT EXISTS "ImageType" TEXT;
