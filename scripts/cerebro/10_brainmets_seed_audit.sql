SET search_path TO flathr, public;

-- Optional audit tables for scripts/cerebro/seed_cerebro_from_brainmets.py.
-- The importer works without these tables; if they exist, committed runs
-- record CSV rows, resolved studies, and copy counts here.

CREATE TABLE IF NOT EXISTS flathr."BrainMetsSeedImportRun" (
    "ImportRunID" BIGSERIAL PRIMARY KEY,
    "StartedAt" TIMESTAMPTZ NOT NULL DEFAULT now(),
    "CompletedAt" TIMESTAMPTZ,
    "SourceDatabase" TEXT NOT NULL,
    "TargetDatabase" TEXT NOT NULL,
    "CsvPath" TEXT NOT NULL,
    "CommitMode" BOOLEAN NOT NULL DEFAULT FALSE,
    "Status" TEXT NOT NULL,
    "ReportDir" TEXT,
    "SeedPlanCount" INT,
    "ResolvedStudyCount" INT,
    "MissingPlanCount" INT,
    "ErrorMessage" TEXT
);

CREATE TABLE IF NOT EXISTS flathr."BrainMetsSeedCsvRow" (
    "ImportRunID" BIGINT NOT NULL
        REFERENCES flathr."BrainMetsSeedImportRun"("ImportRunID")
        ON DELETE CASCADE,
    "CsvRowNumber" INT NOT NULL,
    "RTPlanSOPInstanceUID" TEXT NOT NULL,
    "PatientMRN" TEXT,
    "RTPlanLabel" TEXT,
    "SeriesDescription" TEXT,
    "StudyDescription" TEXT,
    "PrescriptionDose" DOUBLE PRECISION,
    "PrescriptionFx" INT,
    "DeliveredDose" DOUBLE PRECISION,
    "DeliveredFx" INT,
    "RawRow" JSONB NOT NULL,
    "Status" TEXT NOT NULL,
    PRIMARY KEY ("ImportRunID", "CsvRowNumber")
);

CREATE TABLE IF NOT EXISTS flathr."BrainMetsSeedResolvedStudy" (
    "ImportRunID" BIGINT NOT NULL
        REFERENCES flathr."BrainMetsSeedImportRun"("ImportRunID")
        ON DELETE CASCADE,
    "StudyInstanceUID" TEXT NOT NULL,
    "RTPlanSOPInstanceUID" TEXT NOT NULL,
    "Status" TEXT NOT NULL,
    "Message" TEXT,
    PRIMARY KEY ("ImportRunID", "StudyInstanceUID", "RTPlanSOPInstanceUID")
);

CREATE TABLE IF NOT EXISTS flathr."BrainMetsSeedCopyCount" (
    "ImportRunID" BIGINT NOT NULL
        REFERENCES flathr."BrainMetsSeedImportRun"("ImportRunID")
        ON DELETE CASCADE,
    "TableName" TEXT NOT NULL,
    "Metric" TEXT NOT NULL,
    "RowCount" BIGINT NOT NULL,
    PRIMARY KEY ("ImportRunID", "TableName", "Metric")
);

CREATE INDEX IF NOT EXISTS "idx_BrainMetsSeedCsvRow_RTPlanSOPInstanceUID"
    ON flathr."BrainMetsSeedCsvRow" ("RTPlanSOPInstanceUID");

CREATE INDEX IF NOT EXISTS "idx_BrainMetsSeedResolvedStudy_StudyInstanceUID"
    ON flathr."BrainMetsSeedResolvedStudy" ("StudyInstanceUID");
