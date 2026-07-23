#!/usr/bin/env python3
"""Seed CEREBRO_v1.flathr from BRAINMETS_v4.flathr using RT Plan UIDs in a CSV.

Embedded README / ELI5:

Imagine BRAINMETS_v4 and CANONICAL_v1 are full toy boxes and CEREBRO_v1 is
a new toy box. Your CSV is a little shopping list that says which RT Plans you
care about. This script reads that list, finds each plan in BRAINMETS_v4 first
and CANONICAL_v1 second, then copies the whole matching study family into
CEREBRO_v1.

It copies the patient, study, series, instances, RT Plan data, dose data,
structure data, registration data, treatment record data, and the child rows
that belong to those records.

By default it only pretends. That is called a dry run. A dry run tells you what
would happen and writes reports, but it does not change CEREBRO_v1.

Run it like this:

    python3 scripts/cerebro/seed_cerebro_from_brainmets.py input.csv

If the reports look good, do the real copy:

    python3 scripts/cerebro/seed_cerebro_from_brainmets.py input.csv --commit

Try one study first:

    python3 scripts/cerebro/seed_cerebro_from_brainmets.py input.csv --limit-studies 1
    python3 scripts/cerebro/seed_cerebro_from_brainmets.py input.csv --limit-studies 1 --commit

The CSV must have this column:

    rtplan_sop_instance_uid

Alternate exports with rtplan_suid or uid are accepted too. Other CSV columns,
like patient_mrn/mrn, rtplan_label, prescription_dose, exact_dose, or
delivered_dose, are used only for checking and reporting. The database rows from
BRAINMETS_v4 are treated as the real source of truth.

Reports are written here:

    reports/brainmets_seed/<timestamp>/

Progress messages print to the terminal while the script works. Use --quiet if
you only want the final summary.

    Important report files:

    csv_seen_unique.csv       Unique patient_mrn + rtplan_suid pairs seen in the CSV.
    csv_added_unique.csv      Unique CSV pairs successfully added in --commit mode.
    csv_would_add_unique.csv  Unique CSV pairs that would add in dry-run mode.
    missing_in_source.csv       Plans in the CSV that were not found in either source DB.
    csv_source_mismatches.csv  CSV values that differ from the source DB row.
    missing_patients.csv      PatientIDs referenced by studies but missing in Patient.
    failed_chunks.csv          Studies that could not be copied.
    copy_counts.json           Counts of rows selected, copied, deleted, or overwritten.
    dry_run_summary.txt        Friendly dry-run summary.

Safety rules:

    - No --commit means no CEREBRO_v1 changes.
    - --commit means write to CEREBRO_v1.
    - Source databases are opened as read-only sessions.
    - BRAINMETS_v4 is always checked before CANONICAL_v1 when both are configured.
    - Existing CEREBRO_v1 rows with the same natural IDs are overwritten.
    - Child rows with serial IDs are deleted/reinserted with fresh IDs so their
      relationships stay correct in CEREBRO_v1.

Optional audit tables:

    Apply scripts/cerebro/10_brainmets_seed_audit.sql if you want committed
    runs recorded in the database. The script still works if those audit tables
    do not exist.
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import re
import sys
import traceback
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, time, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

import psycopg2
from psycopg2 import sql
from psycopg2.extras import Json, RealDictCursor, execute_values


DEFAULT_CONN = {
    "host": "10.44.102.204",
    "port": 9501,
    "user": "dicomAdmin",
    "password": "1368774a-a729-412e-ad64-9649d5c6c157",
}
DEFAULT_SOURCE_DB = "BRAINMETS_v4"
DEFAULT_FALLBACK_SOURCE_DB = "CANONICAL_v1"
DEFAULT_TARGET_DB = "CEREBRO_v1"
DEFAULT_SCHEMA = "flathr"
SOURCE_DB_PRECEDENCE = {
    DEFAULT_SOURCE_DB.lower(): 0,
    DEFAULT_FALLBACK_SOURCE_DB.lower(): 1,
}

SCRIPT_README = __doc__

REQUIRED_RTPLAN_UID_HEADER = "rtplan_sop_instance_uid"

CSV_HEADER_ALIASES = {
    "uid": REQUIRED_RTPLAN_UID_HEADER,
    "rtplan_suid": REQUIRED_RTPLAN_UID_HEADER,
    "rtplan_uid": REQUIRED_RTPLAN_UID_HEADER,
    "rtplan_sop_uid": REQUIRED_RTPLAN_UID_HEADER,
    "rt_plan_suid": REQUIRED_RTPLAN_UID_HEADER,
    "rt_plan_uid": REQUIRED_RTPLAN_UID_HEADER,
    "rt_plan_sop_uid": REQUIRED_RTPLAN_UID_HEADER,
    "sop_instance_uid": REQUIRED_RTPLAN_UID_HEADER,
    "mrn": "patient_mrn",
    "patient_id": "patient_mrn",
    "patientid": "patient_mrn",
    "plan_label": "rtplan_label",
    "rt_plan_label": "rtplan_label",
}

CSV_HEADER_ALIAS_PRIORITY = {
    "uid": 10,
    "rtplan_suid": 90,
    "rtplan_uid": 90,
    "rtplan_sop_uid": 90,
    "rt_plan_suid": 90,
    "rt_plan_uid": 90,
    "rt_plan_sop_uid": 90,
    "sop_instance_uid": 80,
    "mrn": 90,
    "patient_id": 80,
    "patientid": 80,
    "plan_label": 90,
    "rt_plan_label": 90,
}

CSV_DIALECT_DELIMITERS = ",\t;|"

NATURAL_TABLE_PK = {
    "Patient": ("PatientID",),
    "Study": ("StudyInstanceUID",),
    "Series": ("SeriesInstanceUID",),
    "Instance": ("SOPInstanceUID",),
    "RTPlan": ("SOPInstanceUID",),
    "RTSTRUCT": ("SOPInstanceUID",),
    "RTDOSE": ("SOPInstanceUID",),
    "REG": ("SOPInstanceUID",),
    "RTRECORD": ("SOPInstanceUID",),
}

SERIAL_TABLE_PK = {
    "BeamSequence": "BeamSequenceID",
    "ControlPointSequence": "ControlPointSequenceID",
    "DoseReferenceSequence": "DoseReferenceSequenceID",
    "FractionGroupSequence": "FractionGroupSequenceID",
    "ReferencedBeamSequence": "ReferencedBeamSequenceID",
    "PatientSetupSequence": "PatientSetupSequenceID",
    "ToleranceTableSequence": "ToleranceTableSequenceID",
    "StructureSetROISequence": "StructureSetROISequenceID",
    "ROIContourSequence": "ROIContourSequenceID",
    "RTROIObservationsSequence": "RTROIObservationsSequenceID",
    "ContourImageSequence": "ContourImageSequenceID",
    "ContourSequence": "ContourSequenceID",
    "RegistrationSequence": "RegistrationSequenceID",
    "MatrixRegistrationSequence": "MatrixRegistrationSequenceID",
    "ReferencedSeriesSequence": "ReferencedSeriesSequenceID",
    "TreatmentMachineSequence": "TreatmentMachineSequenceID",
    "TreatmentSessionBeamSequence": "TreatmentSessionBeamSequenceID",
    "BeamLimitingDevicePositionSequence": "BeamLimitingDevicePositionSequenceID",
    "ControlPointDeliverySequence": "ControlPointDeliverySequenceID",
    "ReferencedCalculatedDoseReferenceSequence": "ReferencedCalculatedDoseReferenceSequenceID",
}

REQUIRED_COLUMNS = {
    "Patient": ("PatientID",),
    "Study": ("StudyInstanceUID", "PatientID", "StudyDescription"),
    "Series": ("SeriesInstanceUID", "StudyInstanceUID", "SeriesDescription"),
    "Instance": ("SOPInstanceUID", "SeriesInstanceUID"),
    "RTPlan": ("SOPInstanceUID", "SeriesInstanceUID", "RTPlanLabel"),
    "BeamSequence": ("BeamSequenceID", "SOPInstanceUID"),
    "ControlPointSequence": ("ControlPointSequenceID", "BeamSequenceID"),
    "DoseReferenceSequence": (
        "DoseReferenceSequenceID",
        "SOPInstanceUID",
        "TargetPrescriptionDose",
    ),
    "FractionGroupSequence": (
        "FractionGroupSequenceID",
        "SOPInstanceUID",
        "NumberOfFractionsPlanned",
    ),
    "ReferencedBeamSequence": ("ReferencedBeamSequenceID", "FractionGroupSequenceID"),
    "PatientSetupSequence": ("PatientSetupSequenceID", "SOPInstanceUID"),
    "ToleranceTableSequence": ("ToleranceTableSequenceID", "SOPInstanceUID"),
    "RTSTRUCT": ("SOPInstanceUID", "SeriesInstanceUID", "StudyInstanceUID"),
    "StructureSetROISequence": ("StructureSetROISequenceID", "SOPInstanceUID"),
    "ROIContourSequence": ("ROIContourSequenceID", "SOPInstanceUID"),
    "RTROIObservationsSequence": ("RTROIObservationsSequenceID", "SOPInstanceUID"),
    "ContourImageSequence": ("ContourImageSequenceID", "SOPInstanceUID"),
    "ContourSequence": ("ContourSequenceID", "SOPInstanceUID"),
    "RTDOSE": ("SOPInstanceUID", "SeriesInstanceUID", "StudyInstanceUID"),
    "REG": ("SOPInstanceUID", "SeriesInstanceUID", "StudyInstanceUID"),
    "RegistrationSequence": ("RegistrationSequenceID", "SOPInstanceUID"),
    "MatrixRegistrationSequence": (
        "MatrixRegistrationSequenceID",
        "RegistrationSequenceID",
    ),
    "ReferencedSeriesSequence": ("ReferencedSeriesSequenceID", "RegistrationSequenceID"),
    "RTRECORD": ("SOPInstanceUID", "SeriesInstanceUID", "StudyInstanceUID"),
    "TreatmentMachineSequence": ("TreatmentMachineSequenceID", "SOPInstanceUID"),
    "TreatmentSessionBeamSequence": (
        "TreatmentSessionBeamSequenceID",
        "SOPInstanceUID",
    ),
    "BeamLimitingDevicePositionSequence": (
        "BeamLimitingDevicePositionSequenceID",
        "TreatmentSessionBeamSequenceID",
    ),
    "ControlPointDeliverySequence": (
        "ControlPointDeliverySequenceID",
        "TreatmentSessionBeamSequenceID",
    ),
    "ReferencedCalculatedDoseReferenceSequence": (
        "ReferencedCalculatedDoseReferenceSequenceID",
        "TreatmentSessionBeamSequenceID",
    ),
}

REQUIRED_TABLES = tuple(REQUIRED_COLUMNS)

SIMPLE_PLAN_CHILDREN = (
    ("DoseReferenceSequence", "SOPInstanceUID"),
    ("PatientSetupSequence", "SOPInstanceUID"),
    ("ToleranceTableSequence", "SOPInstanceUID"),
)
SIMPLE_STRUCT_CHILDREN = (
    ("StructureSetROISequence", "SOPInstanceUID"),
    ("ROIContourSequence", "SOPInstanceUID"),
    ("RTROIObservationsSequence", "SOPInstanceUID"),
    ("ContourImageSequence", "SOPInstanceUID"),
    ("ContourSequence", "SOPInstanceUID"),
)


@dataclass(frozen=True)
class SeedRow:
    row_number: int
    rtplan_uid: str
    normalized: dict[str, str]
    raw: dict[str, str]


@dataclass(frozen=True)
class ChildSpec:
    table: str
    fk_col: str


@dataclass
class StudyGraph:
    study_uid: str
    seed_plan_uids: list[str]
    patient_ids: list[str]
    series_uids: list[str]
    instance_sops: list[str]
    rtplan_sops: list[str]
    rtstruct_sops: list[str]
    rtdose_sops: list[str]
    reg_sops: list[str]
    rtrecord_sops: list[str]


class CopyStats:
    def __init__(self) -> None:
        self._data: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))

    def add(self, table: str, key: str, value: int) -> None:
        self._data[table][key] += int(value or 0)

    def as_dict(self) -> dict[str, dict[str, int]]:
        return {table: dict(values) for table, values in sorted(self._data.items())}


class DbMeta:
    def __init__(self, schema: str, source_columns: Mapping[str, list[str]], target_columns: Mapping[str, list[str]]) -> None:
        self.schema = schema
        self.source_columns = dict(source_columns)
        self.target_columns = dict(target_columns)

    def copy_columns(self, table: str) -> list[str]:
        target = set(self.target_columns[table])
        return [col for col in self.source_columns[table] if col in target]


def natural_key_tuple(row: Mapping[str, Any], pk_cols: Sequence[str]) -> tuple[Any, ...]:
    return tuple(row.get(pk_col) for pk_col in pk_cols)


def single_col_key(value: Any) -> tuple[Any, ...]:
    return (value,)


def normalize_header(header: str) -> str:
    normalized = header.strip().lstrip("\ufeff").lower()
    normalized = re.sub(r"[^a-z0-9]+", "_", normalized)
    return normalized.strip("_")


def canonical_csv_header(header: str) -> str:
    normalized = normalize_header(header)
    return CSV_HEADER_ALIASES.get(normalized, normalized)


def canonical_csv_header_priority(header: str) -> int:
    normalized = normalize_header(header)
    canonical = CSV_HEADER_ALIASES.get(normalized, normalized)
    if normalized == canonical:
        return 100
    return CSV_HEADER_ALIAS_PRIORITY.get(normalized, 50)


def sniff_seed_csv_dialect(sample: str) -> type[csv.Dialect] | csv.Dialect:
    try:
        return csv.Sniffer().sniff(sample, delimiters=CSV_DIALECT_DELIMITERS)
    except csv.Error:
        first_line = sample.splitlines()[0] if sample else ""
        delimiter_counts = {
            delimiter: first_line.count(delimiter)
            for delimiter in CSV_DIALECT_DELIMITERS
        }
        delimiter, count = max(delimiter_counts.items(), key=lambda item: item[1])
        if count:
            return type("SeedCsvDialect", (csv.excel,), {"delimiter": delimiter})
        return csv.get_dialect("excel")


def split_loose_table_line(line: str) -> list[str]:
    return [part.strip() for part in re.split(r"\t+| {2,}", line.strip()) if part.strip()]


def loose_value_looks_like_header(header: str, value: str) -> bool:
    normalized = normalize_header(header)
    value = clean_text(value).lower()
    if normalized == "image_url":
        return value.startswith(("http://", "https://", "/images/", "images/")) or value.endswith(
            (".png", ".jpg", ".jpeg")
        )
    if normalized == "source_base_dir":
        return value.startswith(("/", "~"))
    return False


def repair_loose_table_values(fieldnames: Sequence[str], values: Sequence[str]) -> list[str]:
    repaired = list(values)
    optional_fields = {"flag_reason"}
    while len(repaired) < len(fieldnames):
        inserted = False
        for index, fieldname in enumerate(fieldnames[:-1]):
            if normalize_header(fieldname) not in optional_fields:
                continue
            if index >= len(repaired):
                continue
            next_header = fieldnames[index + 1]
            if loose_value_looks_like_header(next_header, repaired[index]):
                repaired.insert(index, "")
                inserted = True
                break
        if not inserted:
            break
    return repaired


def read_loose_table_rows(text: str) -> tuple[list[str], list[dict[str, str]]]:
    lines = [line for line in text.splitlines() if line.strip()]
    if not lines:
        return [], []

    fieldnames = split_loose_table_line(lines[0])
    if len(fieldnames) <= 1:
        return fieldnames, []

    raw_rows = []
    for line in lines[1:]:
        values = split_loose_table_line(line)
        if not values:
            continue
        values = repair_loose_table_values(fieldnames, values)
        if len(values) < len(fieldnames):
            values.extend([""] * (len(fieldnames) - len(values)))
        elif len(values) > len(fieldnames):
            values = values[: len(fieldnames) - 1] + [" ".join(values[len(fieldnames) - 1 :])]
        raw_rows.append(dict(zip(fieldnames, values)))
    return fieldnames, raw_rows


def build_seed_csv_field_map(fieldnames: Sequence[str]) -> dict[str, tuple[str, int]]:
    return {
        field: (canonical_csv_header(field), canonical_csv_header_priority(field))
        for field in fieldnames
    }


def field_map_has_rtplan_uid(field_map: Mapping[str, tuple[str, int]]) -> bool:
    return REQUIRED_RTPLAN_UID_HEADER in {
        normalized_name for normalized_name, _priority in field_map.values()
    }


def collect_seed_csv_rows(
    raw_rows: Sequence[Mapping[str, Any]],
    field_map: Mapping[str, tuple[str, int]],
) -> tuple[list[SeedRow], list[dict[str, Any]], dict[str, int]]:
    rows: list[SeedRow] = []
    invalid_rows: list[dict[str, Any]] = []
    uid_counts: dict[str, int] = defaultdict(int)

    for row_number, raw_row in enumerate(raw_rows, start=2):
        normalized = normalize_seed_csv_row(raw_row, field_map)
        uid = clean_text(normalized.get(REQUIRED_RTPLAN_UID_HEADER))
        if not uid:
            invalid_rows.append(
                {
                    "csv_row_number": row_number,
                    "reason": f"blank {REQUIRED_RTPLAN_UID_HEADER}",
                    "raw_row": json.dumps(
                        {str(k): v for k, v in raw_row.items()},
                        sort_keys=True,
                    ),
                }
            )
            continue

        uid_counts[uid] += 1
        rows.append(
            SeedRow(
                row_number=row_number,
                rtplan_uid=uid,
                normalized=normalized,
                raw={str(k): clean_text(v) for k, v in raw_row.items()},
            )
        )

    return rows, invalid_rows, dict(uid_counts)


def unique_seed_patient_plan_pairs(
    seed_rows: Sequence[SeedRow],
    include_rtplan_uids: set[str] | None = None,
) -> list[dict[str, str]]:
    unique_pairs = {
        (
            clean_text(row.normalized.get("patient_mrn")),
            clean_text(row.rtplan_uid),
        )
        for row in seed_rows
        if clean_text(row.rtplan_uid)
        and (include_rtplan_uids is None or clean_text(row.rtplan_uid) in include_rtplan_uids)
    }
    return [
        {"patient_mrn": patient_mrn, "rtplan_suid": rtplan_suid}
        for patient_mrn, rtplan_suid in sorted(unique_pairs)
    ]


def normalize_seed_csv_row(raw_row: Mapping[str, Any], field_map: Mapping[str, tuple[str, int]]) -> dict[str, str]:
    normalized: dict[str, str] = {}
    priorities: dict[str, int] = {}
    for original_name, (normalized_name, priority) in field_map.items():
        value = clean_text(raw_row.get(original_name))
        if normalized_name not in normalized:
            normalized[normalized_name] = value
            priorities[normalized_name] = priority
            continue
        if value and (not normalized[normalized_name] or priority >= priorities[normalized_name]):
            normalized[normalized_name] = value
            priorities[normalized_name] = priority
    return normalized


def clean_text(value: Any) -> str:
    if value is None:
        return ""
    return str(value).strip()


def parse_decimal(value: str) -> Decimal | None:
    value = clean_text(value)
    if not value:
        return None
    try:
        return Decimal(value)
    except InvalidOperation:
        number_matches = re.findall(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)", value)
        if len(number_matches) != 1:
            return None
        try:
            return Decimal(number_matches[0])
        except InvalidOperation:
            return None


def parse_first_decimal(*values: Any) -> Decimal | None:
    for value in values:
        parsed = parse_decimal(clean_text(value))
        if parsed is not None:
            return parsed
    return None


def first_parseable_decimal_field(row: Mapping[str, str], fields: Sequence[str]) -> tuple[str, str]:
    for field in fields:
        value = clean_text(row.get(field))
        if value and parse_decimal(value) is not None:
            return field, value
    return "", ""


def parse_int(value: str) -> int | None:
    dec = parse_decimal(value)
    if dec is None:
        return None
    try:
        return int(dec)
    except (ValueError, OverflowError):
        return None


def decimal_matches(csv_value: str, source_values: Sequence[Any]) -> bool:
    csv_decimal = parse_decimal(csv_value)
    if csv_decimal is None:
        return True
    for source_value in source_values:
        if source_value is None:
            continue
        try:
            source_decimal = Decimal(str(source_value))
        except InvalidOperation:
            continue
        if abs(csv_decimal - source_decimal) <= Decimal("0.000001"):
            return True
    return False


def int_matches(csv_value: str, source_values: Sequence[Any]) -> bool:
    csv_int = parse_int(csv_value)
    if csv_int is None:
        return True
    return any(source_value is not None and int(source_value) == csv_int for source_value in source_values)


def read_seed_csv(path: Path) -> tuple[list[SeedRow], list[dict[str, Any]], dict[str, int]]:
    with path.open("r", encoding="utf-8-sig", newline="") as f:
        sample = f.read(8192)
        f.seek(0)
        reader = csv.DictReader(f, dialect=sniff_seed_csv_dialect(sample))
        if not reader.fieldnames:
            raise ValueError(f"{path} has no header row")

        field_map = build_seed_csv_field_map(reader.fieldnames)
        if not field_map_has_rtplan_uid(field_map):
            f.seek(0)
            loose_fieldnames, loose_raw_rows = read_loose_table_rows(f.read())
            loose_field_map = build_seed_csv_field_map(loose_fieldnames)
            if field_map_has_rtplan_uid(loose_field_map):
                return collect_seed_csv_rows(loose_raw_rows, loose_field_map)

            found_headers = {normalize_header(field) for field in reader.fieldnames}
            raise ValueError(
                "CSV must contain a rtplan_sop_instance_uid column "
                "or one of these aliases: rtplan_suid, rtplan_uid, uid "
                f"(found: {', '.join(sorted(found_headers))}). "
                "For fixed-width or pasted table input, separate columns with tabs "
                "or at least two spaces."
            )

        return collect_seed_csv_rows(list(reader), field_map)


def table_ref(schema: str, table: str) -> sql.Composed:
    return sql.SQL("{}.{}").format(sql.Identifier(schema), sql.Identifier(table))


def column_list(columns: Sequence[str]) -> sql.Composed:
    return sql.SQL(", ").join(sql.Identifier(col) for col in columns)


def connect_db(conn_info: Mapping[str, Any]):
    return psycopg2.connect(**conn_info)


def make_source_session_read_only(conn) -> None:
    with conn.cursor() as cur:
        cur.execute("SET default_transaction_read_only = on")


def fetch_table_columns(conn, schema: str, table: str) -> list[str]:
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT column_name
            FROM information_schema.columns
            WHERE table_schema = %s
              AND table_name = %s
            ORDER BY ordinal_position
            """,
            (schema, table),
        )
        return [row[0] for row in cur.fetchall()]


def preflight(source_conn, target_conn, schema: str) -> DbMeta:
    source_columns: dict[str, list[str]] = {}
    target_columns: dict[str, list[str]] = {}
    errors: list[str] = []

    for table in REQUIRED_TABLES:
        src_cols = fetch_table_columns(source_conn, schema, table)
        tgt_cols = fetch_table_columns(target_conn, schema, table)
        source_columns[table] = src_cols
        target_columns[table] = tgt_cols

        if not src_cols:
            errors.append(f"source missing {schema}.{table}")
            continue
        if not tgt_cols:
            errors.append(f"target missing {schema}.{table}")
            continue

        for col in REQUIRED_COLUMNS[table]:
            if col not in src_cols:
                errors.append(f"source missing {schema}.{table}.{col}")
            if col not in tgt_cols:
                errors.append(f"target missing {schema}.{table}.{col}")

    if errors:
        raise RuntimeError("Preflight failed:\n- " + "\n- ".join(errors))

    return DbMeta(schema, source_columns, target_columns)


def fetch_rows(
    conn,
    schema: str,
    table: str,
    columns: Sequence[str],
    where_sql: sql.SQL | sql.Composed,
    params: Sequence[Any],
) -> list[dict[str, Any]]:
    if not columns:
        return []
    query = sql.SQL("SELECT {cols} FROM {table} WHERE {where}").format(
        cols=column_list(columns),
        table=table_ref(schema, table),
        where=where_sql,
    )
    with conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(query, params)
        return [dict(row) for row in cur.fetchall()]


def fetch_by_values(
    conn,
    schema: str,
    table: str,
    columns: Sequence[str],
    value_col: str,
    values: Sequence[Any],
) -> list[dict[str, Any]]:
    values = [value for value in values if value is not None]
    if not values:
        return []
    return fetch_rows(
        conn,
        schema,
        table,
        columns,
        sql.SQL("{} = ANY(%s)").format(sql.Identifier(value_col)),
        (list(values),),
    )


def fetch_one_column_by_values(
    conn,
    schema: str,
    table: str,
    column: str,
    value_col: str,
    values: Sequence[Any],
) -> list[Any]:
    rows = fetch_by_values(conn, schema, table, (column,), value_col, values)
    return [row[column] for row in rows if row.get(column) is not None]


def fetch_sops_for_study_table(
    conn,
    schema: str,
    table: str,
    series_uids: Sequence[str],
    study_uid: str,
) -> list[str]:
    if series_uids:
        where_sql = sql.SQL("{} = %s OR {} = ANY(%s)").format(
            sql.Identifier("StudyInstanceUID"),
            sql.Identifier("SeriesInstanceUID"),
        )
        params: Sequence[Any] = (study_uid, list(series_uids))
    else:
        where_sql = sql.SQL("{} = %s").format(sql.Identifier("StudyInstanceUID"))
        params = (study_uid,)
    rows = fetch_rows(
        conn,
        schema,
        table,
        ("SOPInstanceUID",),
        where_sql,
        params,
    )
    return sorted({row["SOPInstanceUID"] for row in rows if row.get("SOPInstanceUID")})


def count_by_values(conn, schema: str, table: str, value_col: str, values: Sequence[Any]) -> int:
    values = [value for value in values if value is not None]
    if not values:
        return 0
    query = sql.SQL("SELECT COUNT(*) FROM {table} WHERE {col} = ANY(%s)").format(
        table=table_ref(schema, table),
        col=sql.Identifier(value_col),
    )
    with conn.cursor() as cur:
        cur.execute(query, (list(values),))
        return int(cur.fetchone()[0])


def delete_by_values(conn, schema: str, table: str, value_col: str, values: Sequence[Any]) -> int:
    values = [value for value in values if value is not None]
    if not values:
        return 0
    query = sql.SQL("DELETE FROM {table} WHERE {col} = ANY(%s)").format(
        table=table_ref(schema, table),
        col=sql.Identifier(value_col),
    )
    with conn.cursor() as cur:
        cur.execute(query, (list(values),))
        return int(cur.rowcount)


def find_owned_sequence_name(conn, schema: str, table: str, pk_col: str) -> str | None:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT pg_get_serial_sequence(format('%I.%I', %s, %s), %s)",
            (schema, table, pk_col),
        )
        row = cur.fetchone()
        sequence_name = row[0] if row else None
        if sequence_name:
            return sequence_name

        cur.execute(
            """
            SELECT format('%I.%I', seq_ns.nspname, seq.relname)
            FROM pg_class tbl
            JOIN pg_namespace tbl_ns
              ON tbl_ns.oid = tbl.relnamespace
            JOIN pg_attribute attr
              ON attr.attrelid = tbl.oid
            JOIN pg_depend dep
              ON dep.refobjid = tbl.oid
             AND dep.refobjsubid = attr.attnum
             AND dep.deptype IN ('a', 'i')
            JOIN pg_class seq
              ON seq.oid = dep.objid
             AND seq.relkind = 'S'
            JOIN pg_namespace seq_ns
              ON seq_ns.oid = seq.relnamespace
            WHERE tbl_ns.nspname = %s
              AND tbl.relname = %s
              AND attr.attname = %s
            ORDER BY dep.deptype DESC
            LIMIT 1
            """,
            (schema, table, pk_col),
        )
        row = cur.fetchone()
        return row[0] if row else None


def ensure_sequence_at_max(conn, schema: str, table: str, pk_col: str) -> None:
    sequence_name = find_owned_sequence_name(conn, schema, table, pk_col)
    if not sequence_name:
        return

    with conn.cursor() as cur:
        max_query = sql.SQL("SELECT MAX({pk}) FROM {table}").format(
            pk=sql.Identifier(pk_col),
            table=table_ref(schema, table),
        )
        cur.execute(max_query)
        max_value = cur.fetchone()[0]
        if max_value is None:
            cur.execute("SELECT setval(%s::regclass, %s, %s)", (sequence_name, 1, False))
        else:
            cur.execute("SELECT setval(%s::regclass, %s, %s)", (sequence_name, int(max_value), True))


def existing_natural_count(
    conn,
    schema: str,
    table: str,
    pk_cols: Sequence[str],
    rows: Sequence[Mapping[str, Any]],
) -> int:
    if len(pk_cols) != 1:
        raise NotImplementedError(f"Composite natural keys are not supported for {table}")
    pk = pk_cols[0]
    values = [row.get(pk) for row in rows if row.get(pk) is not None]
    return count_by_values(conn, schema, table, pk, values)


def upsert_rows(
    conn,
    schema: str,
    table: str,
    pk_cols: Sequence[str],
    rows: Sequence[Mapping[str, Any]],
    columns: Sequence[str],
    dry_run: bool,
    stats: CopyStats,
    protected_keys: set[tuple[Any, ...]] | None = None,
) -> None:
    usable_rows = [
        row
        for row in rows
        if all(row.get(pk_col) is not None for pk_col in pk_cols)
    ]
    stats.add(table, "selected", len(usable_rows))
    if not usable_rows:
        return

    protected_keys = protected_keys or set()
    if protected_keys:
        unprotected_rows = []
        protected_count = 0
        for row in usable_rows:
            if natural_key_tuple(row, pk_cols) in protected_keys:
                protected_count += 1
            else:
                unprotected_rows.append(row)
        stats.add(
            table,
            "protected_from_lower_source" if not dry_run else "would_protect_from_lower_source",
            protected_count,
        )
        usable_rows = unprotected_rows
        if not usable_rows:
            return

    existing = existing_natural_count(conn, schema, table, pk_cols, usable_rows)
    stats.add(table, "overwritten" if not dry_run else "would_overwrite", existing)
    stats.add(table, "upserted" if not dry_run else "would_upsert", len(usable_rows))
    if dry_run:
        return

    update_cols = [col for col in columns if col not in pk_cols]
    if update_cols:
        conflict_action = sql.SQL("DO UPDATE SET {assignments}").format(
            assignments=sql.SQL(", ").join(
                sql.SQL("{col} = EXCLUDED.{col}").format(col=sql.Identifier(col))
                for col in update_cols
            )
        )
    else:
        conflict_action = sql.SQL("DO NOTHING")

    query = sql.SQL(
        "INSERT INTO {table} ({cols}) VALUES %s "
        "ON CONFLICT ({pk_cols}) {conflict_action}"
    ).format(
        table=table_ref(schema, table),
        cols=column_list(columns),
        pk_cols=column_list(pk_cols),
        conflict_action=conflict_action,
    )
    values = [[row.get(col) for col in columns] for row in usable_rows]
    with conn.cursor() as cur:
        execute_values(cur, query.as_string(cur), values)


def insert_serial_rows(
    conn,
    schema: str,
    table: str,
    pk_col: str,
    rows: Sequence[Mapping[str, Any]],
    columns: Sequence[str],
    dry_run: bool,
    stats: CopyStats,
    transform: Callable[[Mapping[str, Any], str], Any] | None = None,
) -> None:
    stats.add(table, "inserted" if not dry_run else "would_insert", len(rows))
    if dry_run or not rows:
        return

    insert_cols = [col for col in columns if col != pk_col]
    if not insert_cols:
        return

    ensure_sequence_at_max(conn, schema, table, pk_col)
    values = [
        [
            transform(row, col) if transform is not None else row.get(col)
            for col in insert_cols
        ]
        for row in rows
    ]
    query = sql.SQL("INSERT INTO {table} ({cols}) VALUES %s").format(
        table=table_ref(schema, table),
        cols=column_list(insert_cols),
    )
    with conn.cursor() as cur:
        execute_values(cur, query.as_string(cur), values)


def insert_serial_rows_with_map(
    conn,
    schema: str,
    table: str,
    pk_col: str,
    rows: Sequence[Mapping[str, Any]],
    columns: Sequence[str],
    dry_run: bool,
    stats: CopyStats,
) -> dict[Any, Any]:
    stats.add(table, "inserted" if not dry_run else "would_insert", len(rows))
    if dry_run or not rows:
        return {}

    insert_cols = [col for col in columns if col != pk_col]
    if not insert_cols:
        return {}

    ensure_sequence_at_max(conn, schema, table, pk_col)
    query = sql.SQL(
        "INSERT INTO {table} ({cols}) VALUES ({placeholders}) RETURNING {pk}"
    ).format(
        table=table_ref(schema, table),
        cols=column_list(insert_cols),
        placeholders=sql.SQL(", ").join(sql.Placeholder() for _ in insert_cols),
        pk=sql.Identifier(pk_col),
    )
    id_map: dict[Any, Any] = {}
    with conn.cursor() as cur:
        for row in rows:
            old_id = row.get(pk_col)
            cur.execute(query, [row.get(col) for col in insert_cols])
            id_map[old_id] = cur.fetchone()[0]
    return id_map


def replace_simple_serial_table(
    source_conn,
    target_conn,
    meta: DbMeta,
    table: str,
    parent_col: str,
    parent_values: Sequence[Any],
    dry_run: bool,
    stats: CopyStats,
) -> None:
    pk_col = SERIAL_TABLE_PK[table]
    columns = meta.copy_columns(table)
    source_rows = fetch_by_values(source_conn, meta.schema, table, columns, parent_col, parent_values)
    stats.add(table, "selected", len(source_rows))

    delete_count = count_by_values(target_conn, meta.schema, table, parent_col, parent_values)
    stats.add(table, "deleted" if not dry_run else "would_delete", delete_count)
    if not dry_run:
        delete_by_values(target_conn, meta.schema, table, parent_col, parent_values)

    insert_serial_rows(target_conn, meta.schema, table, pk_col, source_rows, columns, dry_run, stats)


def replace_serial_parent_with_children(
    source_conn,
    target_conn,
    meta: DbMeta,
    parent_table: str,
    parent_pk: str,
    parent_filter_col: str,
    parent_filter_values: Sequence[Any],
    child_specs: Sequence[ChildSpec],
    dry_run: bool,
    stats: CopyStats,
) -> None:
    parent_columns = meta.copy_columns(parent_table)
    parent_rows = fetch_by_values(
        source_conn,
        meta.schema,
        parent_table,
        parent_columns,
        parent_filter_col,
        parent_filter_values,
    )
    stats.add(parent_table, "selected", len(parent_rows))

    source_parent_ids = [row[parent_pk] for row in parent_rows if row.get(parent_pk) is not None]
    target_parent_ids = fetch_one_column_by_values(
        target_conn,
        meta.schema,
        parent_table,
        parent_pk,
        parent_filter_col,
        parent_filter_values,
    )

    source_child_rows: dict[str, list[dict[str, Any]]] = {}
    for child in child_specs:
        child_columns = meta.copy_columns(child.table)
        rows = fetch_by_values(
            source_conn,
            meta.schema,
            child.table,
            child_columns,
            child.fk_col,
            source_parent_ids,
        )
        source_child_rows[child.table] = rows
        stats.add(child.table, "selected", len(rows))

        delete_count = count_by_values(
            target_conn,
            meta.schema,
            child.table,
            child.fk_col,
            target_parent_ids,
        )
        stats.add(child.table, "deleted" if not dry_run else "would_delete", delete_count)
        if not dry_run:
            delete_by_values(target_conn, meta.schema, child.table, child.fk_col, target_parent_ids)

    parent_delete_count = count_by_values(
        target_conn,
        meta.schema,
        parent_table,
        parent_filter_col,
        parent_filter_values,
    )
    stats.add(parent_table, "deleted" if not dry_run else "would_delete", parent_delete_count)
    if not dry_run:
        delete_by_values(target_conn, meta.schema, parent_table, parent_filter_col, parent_filter_values)

    parent_id_map = insert_serial_rows_with_map(
        target_conn,
        meta.schema,
        parent_table,
        parent_pk,
        parent_rows,
        parent_columns,
        dry_run,
        stats,
    )

    for child in child_specs:
        child_pk = SERIAL_TABLE_PK[child.table]
        child_columns = meta.copy_columns(child.table)
        rows = source_child_rows[child.table]

        def transform(row: Mapping[str, Any], col: str, *, fk_col: str = child.fk_col) -> Any:
            if col == fk_col:
                return parent_id_map.get(row.get(fk_col))
            return row.get(col)

        insert_serial_rows(
            target_conn,
            meta.schema,
            child.table,
            child_pk,
            rows,
            child_columns,
            dry_run,
            stats,
            transform=transform,
        )


def resolve_seed_plans(source_conn, schema: str, seed_uids: Sequence[str]) -> dict[str, dict[str, Any]]:
    if not seed_uids:
        return {}

    query = sql.SQL(
        """
        SELECT
            p."SOPInstanceUID",
            p."RTPlanLabel",
            p."SeriesInstanceUID",
            se."SeriesDescription",
            st."StudyInstanceUID",
            st."StudyDescription",
            st."PatientID"
        FROM {rtplan} p
        LEFT JOIN {series} se
            ON se."SeriesInstanceUID" = p."SeriesInstanceUID"
        LEFT JOIN {study} st
            ON st."StudyInstanceUID" = se."StudyInstanceUID"
        WHERE p."SOPInstanceUID" = ANY(%s)
        """
    ).format(
        rtplan=table_ref(schema, "RTPlan"),
        series=table_ref(schema, "Series"),
        study=table_ref(schema, "Study"),
    )
    with source_conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(query, (list(seed_uids),))
        rows = {row["SOPInstanceUID"]: dict(row) for row in cur.fetchall()}

    dose_query = sql.SQL(
        """
        SELECT
            "SOPInstanceUID",
            ARRAY_AGG(DISTINCT "TargetPrescriptionDose")
                FILTER (WHERE "TargetPrescriptionDose" IS NOT NULL)
                AS values
        FROM {table}
        WHERE "SOPInstanceUID" = ANY(%s)
        GROUP BY "SOPInstanceUID"
        """
    ).format(table=table_ref(schema, "DoseReferenceSequence"))
    fx_query = sql.SQL(
        """
        SELECT
            "SOPInstanceUID",
            ARRAY_AGG(DISTINCT "NumberOfFractionsPlanned")
                FILTER (WHERE "NumberOfFractionsPlanned" IS NOT NULL)
                AS values
        FROM {table}
        WHERE "SOPInstanceUID" = ANY(%s)
        GROUP BY "SOPInstanceUID"
        """
    ).format(table=table_ref(schema, "FractionGroupSequence"))

    for query, key in ((dose_query, "TargetPrescriptionDoseValues"), (fx_query, "PrescriptionFxValues")):
        with source_conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(query, (list(seed_uids),))
            for row in cur.fetchall():
                if row["SOPInstanceUID"] in rows:
                    rows[row["SOPInstanceUID"]][key] = row["values"] or []

    for row in rows.values():
        row.setdefault("TargetPrescriptionDoseValues", [])
        row.setdefault("PrescriptionFxValues", [])

    return rows


def csv_source_mismatches(
    seed_rows: Sequence[SeedRow],
    source_plans: Mapping[str, Mapping[str, Any]],
) -> list[dict[str, Any]]:
    mismatches: list[dict[str, Any]] = []
    text_comparisons = (
        ("patient_mrn", "PatientID"),
        ("rtplan_label", "RTPlanLabel"),
        ("series_description", "SeriesDescription"),
        ("study_description", "StudyDescription"),
    )
    for row in seed_rows:
        source = source_plans.get(row.rtplan_uid)
        if not source:
            continue

        for csv_col, source_col in text_comparisons:
            csv_value = clean_text(row.normalized.get(csv_col))
            source_value = clean_text(source.get(source_col))
            if csv_value and source_value and csv_value != source_value:
                mismatches.append(
                    {
                        "csv_row_number": row.row_number,
                        "rtplan_sop_instance_uid": row.rtplan_uid,
                        "source_database": source.get("_source_db", ""),
                        "field": csv_col,
                        "csv_value": csv_value,
                        "source_value": source_value,
                    }
                )

        prescription_dose_field, prescription_dose = first_parseable_decimal_field(
            row.normalized,
            ("prescription_dose", "exact_dose"),
        )
        source_doses = source.get("TargetPrescriptionDoseValues") or []
        if prescription_dose and source_doses and not decimal_matches(prescription_dose, source_doses):
            mismatches.append(
                {
                    "csv_row_number": row.row_number,
                    "rtplan_sop_instance_uid": row.rtplan_uid,
                    "source_database": source.get("_source_db", ""),
                    "field": prescription_dose_field,
                    "csv_value": prescription_dose,
                    "source_value": ";".join(clean_text(v) for v in source_doses),
                }
            )

        prescription_fx = clean_text(row.normalized.get("prescription_fx"))
        source_fxs = source.get("PrescriptionFxValues") or []
        if prescription_fx and source_fxs and not int_matches(prescription_fx, source_fxs):
            mismatches.append(
                {
                    "csv_row_number": row.row_number,
                    "rtplan_sop_instance_uid": row.rtplan_uid,
                    "source_database": source.get("_source_db", ""),
                    "field": "prescription_fx",
                    "csv_value": prescription_fx,
                    "source_value": ";".join(clean_text(v) for v in source_fxs),
                }
            )

    return mismatches


def gather_study_graph(
    source_conn,
    meta: DbMeta,
    study_uid: str,
    seed_plan_uids: Sequence[str],
) -> StudyGraph:
    study_rows = fetch_by_values(
        source_conn,
        meta.schema,
        "Study",
        ("PatientID",),
        "StudyInstanceUID",
        (study_uid,),
    )
    patient_ids = sorted({row["PatientID"] for row in study_rows if row.get("PatientID")})

    series_uids = fetch_one_column_by_values(
        source_conn,
        meta.schema,
        "Series",
        "SeriesInstanceUID",
        "StudyInstanceUID",
        (study_uid,),
    )
    series_uids = sorted(set(series_uids))

    instance_sops = fetch_one_column_by_values(
        source_conn,
        meta.schema,
        "Instance",
        "SOPInstanceUID",
        "SeriesInstanceUID",
        series_uids,
    )
    rtplan_sops = fetch_one_column_by_values(
        source_conn,
        meta.schema,
        "RTPlan",
        "SOPInstanceUID",
        "SeriesInstanceUID",
        series_uids,
    )

    return StudyGraph(
        study_uid=study_uid,
        seed_plan_uids=sorted(set(seed_plan_uids)),
        patient_ids=patient_ids,
        series_uids=series_uids,
        instance_sops=sorted(set(instance_sops)),
        rtplan_sops=sorted(set(rtplan_sops)),
        rtstruct_sops=fetch_sops_for_study_table(source_conn, meta.schema, "RTSTRUCT", series_uids, study_uid),
        rtdose_sops=fetch_sops_for_study_table(source_conn, meta.schema, "RTDOSE", series_uids, study_uid),
        reg_sops=fetch_sops_for_study_table(source_conn, meta.schema, "REG", series_uids, study_uid),
        rtrecord_sops=fetch_sops_for_study_table(source_conn, meta.schema, "RTRECORD", series_uids, study_uid),
    )


def graph_natural_keys(graph: StudyGraph) -> dict[str, set[tuple[Any, ...]]]:
    return {
        "Patient": {single_col_key(value) for value in graph.patient_ids},
        "Study": {single_col_key(graph.study_uid)} if graph.study_uid else set(),
        "Series": {single_col_key(value) for value in graph.series_uids},
        "Instance": {single_col_key(value) for value in graph.instance_sops},
        "RTPlan": {single_col_key(value) for value in graph.rtplan_sops},
        "RTSTRUCT": {single_col_key(value) for value in graph.rtstruct_sops},
        "RTDOSE": {single_col_key(value) for value in graph.rtdose_sops},
        "REG": {single_col_key(value) for value in graph.reg_sops},
        "RTRECORD": {single_col_key(value) for value in graph.rtrecord_sops},
    }


def protected_natural_keys_for_source(
    copied_natural_key_ranks: Mapping[str, Mapping[tuple[Any, ...], int]],
    table: str,
    source_rank: int,
) -> set[tuple[Any, ...]]:
    return {
        key
        for key, copied_rank in copied_natural_key_ranks.get(table, {}).items()
        if copied_rank < source_rank
    }


def unprotected_natural_values(
    values: Sequence[Any],
    protected_keys: set[tuple[Any, ...]],
) -> list[Any]:
    if not protected_keys:
        return list(values)
    return [value for value in values if single_col_key(value) not in protected_keys]


def record_graph_natural_key_ranks(
    copied_natural_key_ranks: dict[str, dict[tuple[Any, ...], int]],
    graph: StudyGraph,
    source_rank: int,
) -> None:
    for table, keys in graph_natural_keys(graph).items():
        table_ranks = copied_natural_key_ranks.setdefault(table, {})
        for key in keys:
            existing_rank = table_ranks.get(key)
            if existing_rank is None or source_rank < existing_rank:
                table_ranks[key] = source_rank


def find_missing_source_patients(source_conn, meta: DbMeta, patient_ids: Sequence[str]) -> list[str]:
    requested = sorted({clean_text(patient_id) for patient_id in patient_ids if clean_text(patient_id)})
    if not requested:
        return []

    rows = fetch_by_values(
        source_conn,
        meta.schema,
        "Patient",
        ("PatientID",),
        "PatientID",
        requested,
    )
    found = {clean_text(row.get("PatientID")) for row in rows if clean_text(row.get("PatientID"))}
    return [patient_id for patient_id in requested if patient_id not in found]


def copy_natural_table_by_values(
    source_conn,
    target_conn,
    meta: DbMeta,
    table: str,
    filter_col: str,
    values: Sequence[Any],
    dry_run: bool,
    stats: CopyStats,
    protected_keys: set[tuple[Any, ...]] | None = None,
) -> None:
    rows = fetch_by_values(source_conn, meta.schema, table, meta.copy_columns(table), filter_col, values)
    upsert_rows(
        target_conn,
        meta.schema,
        table,
        NATURAL_TABLE_PK[table],
        rows,
        meta.copy_columns(table),
        dry_run,
        stats,
        protected_keys=protected_keys,
    )


def copy_study_graph(
    source_conn,
    target_conn,
    meta: DbMeta,
    graph: StudyGraph,
    dry_run: bool,
    stats: CopyStats,
    protected_natural_keys: Mapping[str, set[tuple[Any, ...]]] | None = None,
    progress_callback: Callable[[str], None] | None = None,
) -> None:
    emit = progress_callback or (lambda _message: None)
    protected_natural_keys = protected_natural_keys or {}

    emit("copying Patient/Study/Series/Instance rows")
    copy_natural_table_by_values(
        source_conn,
        target_conn,
        meta,
        "Patient",
        "PatientID",
        graph.patient_ids,
        dry_run,
        stats,
        protected_keys=protected_natural_keys.get("Patient"),
    )
    copy_natural_table_by_values(
        source_conn,
        target_conn,
        meta,
        "Study",
        "StudyInstanceUID",
        (graph.study_uid,),
        dry_run,
        stats,
        protected_keys=protected_natural_keys.get("Study"),
    )
    copy_natural_table_by_values(
        source_conn,
        target_conn,
        meta,
        "Series",
        "SeriesInstanceUID",
        graph.series_uids,
        dry_run,
        stats,
        protected_keys=protected_natural_keys.get("Series"),
    )
    copy_natural_table_by_values(
        source_conn,
        target_conn,
        meta,
        "Instance",
        "SOPInstanceUID",
        graph.instance_sops,
        dry_run,
        stats,
        protected_keys=protected_natural_keys.get("Instance"),
    )

    emit("copying RT modality parent rows")
    for table, values in (
        ("RTPlan", graph.rtplan_sops),
        ("RTSTRUCT", graph.rtstruct_sops),
        ("RTDOSE", graph.rtdose_sops),
        ("REG", graph.reg_sops),
        ("RTRECORD", graph.rtrecord_sops),
    ):
        copy_natural_table_by_values(
            source_conn,
            target_conn,
            meta,
            table,
            "SOPInstanceUID",
            values,
            dry_run,
            stats,
            protected_keys=protected_natural_keys.get(table),
        )

    rtplan_sops = unprotected_natural_values(
        graph.rtplan_sops,
        protected_natural_keys.get("RTPlan", set()),
    )
    rtstruct_sops = unprotected_natural_values(
        graph.rtstruct_sops,
        protected_natural_keys.get("RTSTRUCT", set()),
    )
    reg_sops = unprotected_natural_values(
        graph.reg_sops,
        protected_natural_keys.get("REG", set()),
    )
    rtrecord_sops = unprotected_natural_values(
        graph.rtrecord_sops,
        protected_natural_keys.get("RTRECORD", set()),
    )

    emit("copying RTPlan sequence rows")
    replace_serial_parent_with_children(
        source_conn,
        target_conn,
        meta,
        parent_table="BeamSequence",
        parent_pk="BeamSequenceID",
        parent_filter_col="SOPInstanceUID",
        parent_filter_values=rtplan_sops,
        child_specs=(ChildSpec("ControlPointSequence", "BeamSequenceID"),),
        dry_run=dry_run,
        stats=stats,
    )
    replace_serial_parent_with_children(
        source_conn,
        target_conn,
        meta,
        parent_table="FractionGroupSequence",
        parent_pk="FractionGroupSequenceID",
        parent_filter_col="SOPInstanceUID",
        parent_filter_values=rtplan_sops,
        child_specs=(ChildSpec("ReferencedBeamSequence", "FractionGroupSequenceID"),),
        dry_run=dry_run,
        stats=stats,
    )
    for table, parent_col in SIMPLE_PLAN_CHILDREN:
        replace_simple_serial_table(
            source_conn,
            target_conn,
            meta,
            table,
            parent_col,
            rtplan_sops,
            dry_run,
            stats,
        )

    emit("copying RTSTRUCT sequence rows")
    for table, parent_col in SIMPLE_STRUCT_CHILDREN:
        replace_simple_serial_table(
            source_conn,
            target_conn,
            meta,
            table,
            parent_col,
            rtstruct_sops,
            dry_run,
            stats,
        )

    emit("copying REG sequence rows")
    replace_serial_parent_with_children(
        source_conn,
        target_conn,
        meta,
        parent_table="RegistrationSequence",
        parent_pk="RegistrationSequenceID",
        parent_filter_col="SOPInstanceUID",
        parent_filter_values=reg_sops,
        child_specs=(
            ChildSpec("MatrixRegistrationSequence", "RegistrationSequenceID"),
            ChildSpec("ReferencedSeriesSequence", "RegistrationSequenceID"),
        ),
        dry_run=dry_run,
        stats=stats,
    )

    emit("copying RTRECORD sequence rows")
    replace_simple_serial_table(
        source_conn,
        target_conn,
        meta,
        "TreatmentMachineSequence",
        "SOPInstanceUID",
        rtrecord_sops,
        dry_run,
        stats,
    )
    replace_serial_parent_with_children(
        source_conn,
        target_conn,
        meta,
        parent_table="TreatmentSessionBeamSequence",
        parent_pk="TreatmentSessionBeamSequenceID",
        parent_filter_col="SOPInstanceUID",
        parent_filter_values=rtrecord_sops,
        child_specs=(
            ChildSpec("BeamLimitingDevicePositionSequence", "TreatmentSessionBeamSequenceID"),
            ChildSpec("ControlPointDeliverySequence", "TreatmentSessionBeamSequenceID"),
            ChildSpec(
                "ReferencedCalculatedDoseReferenceSequence",
                "TreatmentSessionBeamSequenceID",
            ),
        ),
        dry_run=dry_run,
        stats=stats,
    )


def table_exists(conn, schema: str, table: str) -> bool:
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT EXISTS (
                SELECT 1
                FROM information_schema.tables
                WHERE table_schema = %s
                  AND table_name = %s
            )
            """,
            (schema, table),
        )
        return bool(cur.fetchone()[0])


def audit_available(conn, schema: str) -> bool:
    return all(
        table_exists(conn, schema, table)
        for table in (
            "BrainMetsSeedImportRun",
            "BrainMetsSeedCsvRow",
            "BrainMetsSeedResolvedStudy",
            "BrainMetsSeedCopyCount",
        )
    )


def create_audit_run(
    conn,
    schema: str,
    source_db: str,
    target_db: str,
    csv_path: Path,
    report_dir: Path,
    seed_count: int,
) -> int | None:
    if not audit_available(conn, schema):
        return None

    query = sql.SQL(
        """
        INSERT INTO {table} (
            "StartedAt",
            "SourceDatabase",
            "TargetDatabase",
            "CsvPath",
            "CommitMode",
            "Status",
            "ReportDir",
            "SeedPlanCount"
        )
        VALUES (now(), %s, %s, %s, TRUE, 'running', %s, %s)
        RETURNING "ImportRunID"
        """
    ).format(table=table_ref(schema, "BrainMetsSeedImportRun"))
    with conn.cursor() as cur:
        cur.execute(query, (source_db, target_db, str(csv_path), str(report_dir), seed_count))
        run_id = int(cur.fetchone()[0])
    conn.commit()
    return run_id


def finalize_audit_run(
    conn,
    schema: str,
    run_id: int | None,
    seed_rows: Sequence[SeedRow],
    source_plans: Mapping[str, Mapping[str, Any]],
    study_to_seed_uids: Mapping[str, Sequence[str]],
    missing_uids: set[str],
    failed_chunks: Sequence[Mapping[str, Any]],
    stats: CopyStats,
) -> None:
    if run_id is None:
        return

    csv_rows = []
    for row in seed_rows:
        if row.rtplan_uid in missing_uids:
            status = "missing_in_source"
        elif row.rtplan_uid in source_plans:
            status = "resolved"
        else:
            status = "unknown"
        csv_rows.append(
            (
                run_id,
                row.row_number,
                row.rtplan_uid,
                row.normalized.get("patient_mrn"),
                row.normalized.get("rtplan_label"),
                row.normalized.get("series_description"),
                row.normalized.get("study_description"),
                parse_first_decimal(
                    row.normalized.get("prescription_dose", ""),
                    row.normalized.get("exact_dose", ""),
                ),
                parse_int(row.normalized.get("prescription_fx", "")),
                parse_decimal(row.normalized.get("delivered_dose", "")),
                parse_int(row.normalized.get("delivered_fx", "")),
                Json(row.raw),
                status,
            )
        )

    if csv_rows:
        query = sql.SQL(
            """
            INSERT INTO {table} (
                "ImportRunID",
                "CsvRowNumber",
                "RTPlanSOPInstanceUID",
                "PatientMRN",
                "RTPlanLabel",
                "SeriesDescription",
                "StudyDescription",
                "PrescriptionDose",
                "PrescriptionFx",
                "DeliveredDose",
                "DeliveredFx",
                "RawRow",
                "Status"
            )
            VALUES %s
            ON CONFLICT ("ImportRunID", "CsvRowNumber") DO UPDATE SET
                "RTPlanSOPInstanceUID" = EXCLUDED."RTPlanSOPInstanceUID",
                "PatientMRN" = EXCLUDED."PatientMRN",
                "RTPlanLabel" = EXCLUDED."RTPlanLabel",
                "SeriesDescription" = EXCLUDED."SeriesDescription",
                "StudyDescription" = EXCLUDED."StudyDescription",
                "PrescriptionDose" = EXCLUDED."PrescriptionDose",
                "PrescriptionFx" = EXCLUDED."PrescriptionFx",
                "DeliveredDose" = EXCLUDED."DeliveredDose",
                "DeliveredFx" = EXCLUDED."DeliveredFx",
                "RawRow" = EXCLUDED."RawRow",
                "Status" = EXCLUDED."Status"
            """
        ).format(table=table_ref(schema, "BrainMetsSeedCsvRow"))
        with conn.cursor() as cur:
            execute_values(cur, query.as_string(cur), csv_rows)

    resolved_rows = [
        (run_id, study_uid, uid, "resolved")
        for study_uid, uids in study_to_seed_uids.items()
        for uid in uids
    ]
    if resolved_rows:
        query = sql.SQL(
            """
            INSERT INTO {table} (
                "ImportRunID",
                "StudyInstanceUID",
                "RTPlanSOPInstanceUID",
                "Status"
            )
            VALUES %s
            ON CONFLICT ("ImportRunID", "StudyInstanceUID", "RTPlanSOPInstanceUID")
            DO UPDATE SET "Status" = EXCLUDED."Status"
            """
        ).format(table=table_ref(schema, "BrainMetsSeedResolvedStudy"))
        with conn.cursor() as cur:
            execute_values(cur, query.as_string(cur), resolved_rows)

    count_rows = []
    for table, counters in stats.as_dict().items():
        for metric, count in counters.items():
            count_rows.append((run_id, table, metric, count))
    if count_rows:
        query = sql.SQL(
            """
            INSERT INTO {table} (
                "ImportRunID",
                "TableName",
                "Metric",
                "RowCount"
            )
            VALUES %s
            ON CONFLICT ("ImportRunID", "TableName", "Metric")
            DO UPDATE SET "RowCount" = EXCLUDED."RowCount"
            """
        ).format(table=table_ref(schema, "BrainMetsSeedCopyCount"))
        with conn.cursor() as cur:
            execute_values(cur, query.as_string(cur), count_rows)

    status = "completed_with_errors" if failed_chunks else "completed"
    update_query = sql.SQL(
        """
        UPDATE {table}
        SET
            "CompletedAt" = now(),
            "Status" = %s,
            "ResolvedStudyCount" = %s,
            "MissingPlanCount" = %s,
            "ErrorMessage" = %s
        WHERE "ImportRunID" = %s
        """
    ).format(table=table_ref(schema, "BrainMetsSeedImportRun"))
    with conn.cursor() as cur:
        cur.execute(
            update_query,
            (
                status,
                len(study_to_seed_uids),
                len(missing_uids),
                "\n".join(clean_text(row.get("error")) for row in failed_chunks) or None,
                run_id,
            ),
        )
    conn.commit()


def json_default(value: Any) -> Any:
    if isinstance(value, (datetime, date, time)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    return str(value)


def write_csv_report(path: Path, rows: Sequence[Mapping[str, Any]], fieldnames: Sequence[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow(row)


def write_json_report(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, sort_keys=True, default=json_default) + "\n", encoding="utf-8")


def progress(enabled: bool, message: str) -> None:
    if enabled:
        stamp = datetime.now().strftime("%H:%M:%S")
        print(f"[{stamp}] {message}", flush=True)


def write_dry_run_summary(
    path: Path,
    *,
    csv_path: Path,
    source_db: str,
    target_db: str,
    seed_rows: int,
    unique_seed_uids: int,
    duplicate_seed_uids: int,
    invalid_rows: int,
    csv_unique_seen: int,
    csv_unique_would_add: int,
    missing_source: int,
    total_patients: int,
    importable_patients: int,
    missing_patients: int,
    resolved_studies: int,
    failed_chunks: int,
    stats: CopyStats,
) -> None:
    lines = [
        "BrainMets seed dry-run summary",
        f"CSV: {csv_path}",
        f"Source DBs: {source_db}",
        f"Target DB: {target_db}",
        f"Seed rows: {seed_rows}",
        f"Unique RT Plan UIDs: {unique_seed_uids}",
        f"Duplicate RT Plan UIDs: {duplicate_seed_uids}",
        f"Invalid CSV rows: {invalid_rows}",
        f"CSV unique patient/RTPlan pairs seen: {csv_unique_seen}",
        f"CSV unique patient/RTPlan pairs that would add: {csv_unique_would_add}",
        f"Missing in all sources: {missing_source}",
        f"Total patient IDs in resolved studies: {total_patients}",
        f"Patients that would import: {importable_patients}",
        f"Missing source patients: {missing_patients}",
        f"Resolved studies: {resolved_studies}",
        f"Failed study chunks: {failed_chunks}",
        "",
        "Table counts:",
    ]
    for table, counters in stats.as_dict().items():
        pieces = ", ".join(f"{key}={value}" for key, value in sorted(counters.items()))
        lines.append(f"- {table}: {pieces}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def make_report_dir(base: Path) -> Path:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    report_dir = base / stamp
    report_dir.mkdir(parents=True, exist_ok=False)
    return report_dir


def build_connection_info(args: argparse.Namespace, role: str) -> dict[str, Any]:
    return {
        "dbname": getattr(args, f"{role}_dbname"),
        "host": getattr(args, f"{role}_host"),
        "port": getattr(args, f"{role}_port"),
        "user": getattr(args, f"{role}_user"),
        "password": getattr(args, f"{role}_password"),
    }


def source_db_precedence(dbname: Any) -> int:
    return SOURCE_DB_PRECEDENCE.get(clean_text(dbname).lower(), len(SOURCE_DB_PRECEDENCE))


def source_connection_specs(args: argparse.Namespace) -> list[dict[str, Any]]:
    specs = [
        {
            "key": "primary",
            "label": "primary",
            "dbname": args.source_dbname,
            "conn_info": build_connection_info(args, "source"),
        }
    ]

    fallback_info = build_connection_info(args, "fallback_source")
    if not args.no_fallback_source and clean_text(args.fallback_source_dbname) and fallback_info != specs[0]["conn_info"]:
        specs.append(
            {
                "key": "fallback",
                "label": "fallback",
                "dbname": args.fallback_source_dbname,
                "conn_info": fallback_info,
            }
        )

    return sorted(
        specs,
        key=lambda spec: (
            source_db_precedence(spec["dbname"]),
            0 if spec["label"] == "primary" else 1,
            clean_text(spec["dbname"]).lower(),
        ),
    )


def tag_source_plans(
    plans: Mapping[str, Mapping[str, Any]],
    *,
    source_key: str,
    source_db: str,
) -> dict[str, dict[str, Any]]:
    return {
        uid: {
            **dict(row),
            "_source_key": source_key,
            "_source_db": source_db,
        }
        for uid, row in plans.items()
    }


def env_default(role: str, key: str, fallback: Any) -> Any:
    role_key = f"{role.upper()}_PG{key.upper()}"
    generic_key = f"PG{key.upper()}"
    return os.getenv(role_key, os.getenv(generic_key, fallback))


def parse_args(argv: Sequence[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=SCRIPT_README,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("csv_path", type=Path)
    parser.add_argument("--commit", action="store_true", help="write changes to the target database")
    parser.add_argument("--schema", default=os.getenv("FLATHR_SCHEMA", DEFAULT_SCHEMA))
    parser.add_argument(
        "--reports-dir",
        type=Path,
        default=Path(os.getenv("BRAINMETS_SEED_REPORTS_DIR", "reports/brainmets_seed")),
    )
    parser.add_argument("--no-audit", action="store_true", help="skip optional audit table writes")
    parser.add_argument("--limit-studies", type=int, default=None, help="copy only the first N resolved studies")
    parser.add_argument("--quiet", action="store_true", help="hide progress messages and only print the final summary")
    parser.add_argument(
        "--no-fallback-source",
        action="store_true",
        help="only check the primary source database",
    )

    for role, default_db in (("source", DEFAULT_SOURCE_DB), ("target", DEFAULT_TARGET_DB)):
        role_upper = role.upper()
        parser.add_argument(
            f"--{role}-dbname",
            default=os.getenv(f"{role_upper}_PGDATABASE", os.getenv(f"{role_upper}_DBNAME", default_db)),
        )
        parser.add_argument(f"--{role}-host", default=env_default(role, "HOST", DEFAULT_CONN["host"]))
        parser.add_argument(f"--{role}-port", type=int, default=int(env_default(role, "PORT", DEFAULT_CONN["port"])))
        parser.add_argument(f"--{role}-user", default=env_default(role, "USER", DEFAULT_CONN["user"]))
        parser.add_argument(f"--{role}-password", default=env_default(role, "PASSWORD", DEFAULT_CONN["password"]))

    parser.add_argument(
        "--fallback-source-dbname",
        default=os.getenv(
            "FALLBACK_SOURCE_PGDATABASE",
            os.getenv("FALLBACK_SOURCE_DBNAME", DEFAULT_FALLBACK_SOURCE_DB),
        ),
    )
    parser.add_argument(
        "--fallback-source-host",
        default=env_default("fallback_source", "HOST", env_default("source", "HOST", DEFAULT_CONN["host"])),
    )
    parser.add_argument(
        "--fallback-source-port",
        type=int,
        default=int(env_default("fallback_source", "PORT", env_default("source", "PORT", DEFAULT_CONN["port"]))),
    )
    parser.add_argument(
        "--fallback-source-user",
        default=env_default("fallback_source", "USER", env_default("source", "USER", DEFAULT_CONN["user"])),
    )
    parser.add_argument(
        "--fallback-source-password",
        default=env_default(
            "fallback_source",
            "PASSWORD",
            env_default("source", "PASSWORD", DEFAULT_CONN["password"]),
        ),
    )

    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv or sys.argv[1:])
    csv_path = args.csv_path.resolve()
    if not csv_path.exists():
        print(f"CSV does not exist: {csv_path}", file=sys.stderr)
        return 1

    report_dir = make_report_dir(args.reports_dir)
    stats = CopyStats()
    source_conns: dict[str, Any] = {}
    source_metas: dict[str, DbMeta] = {}
    source_db_names: dict[str, str] = {}
    target_conn = None
    audit_run_id: int | None = None
    failed_chunks: list[dict[str, Any]] = []
    missing_patient_rows: list[dict[str, Any]] = []
    resolved_patient_ids: set[str] = set()
    importable_patient_ids: set[str] = set()
    missing_patient_ids_seen: set[str] = set()
    copied_seed_uids: set[str] = set()
    copied_natural_key_ranks: dict[str, dict[tuple[Any, ...], int]] = {}
    show_progress = not args.quiet
    dry_run = not args.commit

    try:
        progress(show_progress, f"Starting {'COMMIT' if args.commit else 'DRY RUN'}")
        progress(show_progress, f"Reports will be written to {report_dir}")
        progress(show_progress, f"Reading CSV {csv_path}")
        seed_rows, invalid_rows, uid_counts = read_seed_csv(csv_path)
        csv_unique_seen_rows = unique_seed_patient_plan_pairs(seed_rows)
        unique_seed_uids = sorted(uid_counts)
        duplicate_uid_count = sum(1 for count in uid_counts.values() if count > 1)
        progress(
            show_progress,
            (
                f"CSV read: {len(seed_rows)} usable rows, "
                f"{len(unique_seed_uids)} unique plan UIDs, "
                f"{len(invalid_rows)} invalid rows"
            ),
        )

        target_info = build_connection_info(args, "target")
        source_specs = source_connection_specs(args)
        source_rank_by_key = {
            spec["key"]: source_db_precedence(spec["dbname"])
            for spec in source_specs
        }
        source_order_by_key = {
            spec["key"]: index
            for index, spec in enumerate(source_specs)
        }
        source_db_label = ", ".join(spec["dbname"] for spec in source_specs)
        progress(show_progress, f"Connecting to source DBs {source_db_label} and target {args.target_dbname}")
        target_conn = connect_db(target_info)
        target_conn.autocommit = False

        for spec in source_specs:
            source_key = spec["key"]
            source_db_names[source_key] = spec["dbname"]
            source_conns[source_key] = connect_db(spec["conn_info"])
            source_conns[source_key].autocommit = True
            make_source_session_read_only(source_conns[source_key])
            progress(show_progress, f"Source session {spec['dbname']} is read-only")

        progress(show_progress, "Checking required flathr tables and columns")
        for spec in source_specs:
            source_key = spec["key"]
            source_metas[source_key] = preflight(source_conns[source_key], target_conn, args.schema)

        remaining_uids = set(unique_seed_uids)
        source_plans: dict[str, dict[str, Any]] = {}
        resolved_by_source: dict[str, int] = {}
        for spec in source_specs:
            source_key = spec["key"]
            source_db = spec["dbname"]
            if not remaining_uids:
                resolved_by_source[source_db] = 0
                continue
            progress(show_progress, f"Resolving {len(remaining_uids)} seed RT Plan UIDs in {source_db}")
            resolved = resolve_seed_plans(
                source_conns[source_key],
                args.schema,
                sorted(remaining_uids),
            )
            tagged = tag_source_plans(resolved, source_key=source_key, source_db=source_db)
            source_plans.update(tagged)
            found_uids = set(tagged)
            remaining_uids -= found_uids
            resolved_by_source[source_db] = len(tagged)
            progress(
                show_progress,
                f"Resolved {len(tagged)} plan UIDs in {source_db}; {len(remaining_uids)} still missing",
            )

        missing_uids = remaining_uids
        progress(
            show_progress,
            f"Resolved {len(source_plans)} plan UIDs across {source_db_label}; {len(missing_uids)} missing in all sources",
        )

        missing_rows = [
            {
                "csv_row_number": row.row_number,
                "rtplan_sop_instance_uid": row.rtplan_uid,
                "patient_mrn": row.normalized.get("patient_mrn", ""),
                "rtplan_label": row.normalized.get("rtplan_label", ""),
                "checked_source_databases": source_db_label,
            }
            for row in seed_rows
            if row.rtplan_uid in missing_uids
        ]
        write_csv_report(
            report_dir / "missing_in_source.csv",
            missing_rows,
            ("csv_row_number", "rtplan_sop_instance_uid", "patient_mrn", "rtplan_label", "checked_source_databases"),
        )

        mismatches = csv_source_mismatches(seed_rows, source_plans)
        write_csv_report(
            report_dir / "csv_source_mismatches.csv",
            mismatches,
            ("csv_row_number", "rtplan_sop_instance_uid", "source_database", "field", "csv_value", "source_value"),
        )
        write_csv_report(
            report_dir / "invalid_csv_rows.csv",
            invalid_rows,
            ("csv_row_number", "reason", "raw_row"),
        )

        study_to_seed_uids: dict[tuple[str, str], list[str]] = defaultdict(list)
        unresolved_found_plans = []
        for uid, row in source_plans.items():
            study_uid = clean_text(row.get("StudyInstanceUID"))
            source_key = clean_text(row.get("_source_key"))
            source_db = clean_text(row.get("_source_db"))
            if not study_uid:
                unresolved_found_plans.append(
                    {
                        "source_database": source_db,
                        "study_instance_uid": "",
                        "seed_plan_uids": uid,
                        "error": f"source RTPlan exists in {source_db} but does not resolve to a Study row",
                    }
                )
                continue
            study_to_seed_uids[(source_key, study_uid)].append(uid)

        study_items = [
            (source_key, study_uid, seed_uids)
            for (source_key, study_uid), seed_uids in study_to_seed_uids.items()
        ]
        study_items.sort(
            key=lambda item: (
                source_rank_by_key.get(item[0], len(SOURCE_DB_PRECEDENCE)),
                source_order_by_key.get(item[0], len(source_order_by_key)),
                item[1],
            )
        )
        if args.limit_studies is not None:
            study_items = study_items[: args.limit_studies]
        selected_study_to_seed_uids: dict[str, list[str]] = defaultdict(list)
        for _source_key, study_uid, seed_uids in study_items:
            selected_study_to_seed_uids[study_uid].extend(seed_uids)
        selected_study_to_seed_uids = dict(selected_study_to_seed_uids)
        progress(
            show_progress,
            (
                f"Resolved {len(study_items)} source study chunks to process "
                f"across {len(selected_study_to_seed_uids)} studies"
            ),
        )

        if args.commit and not args.no_audit:
            progress(show_progress, "Creating optional audit run record if audit tables exist")
            audit_run_id = create_audit_run(
                target_conn,
                args.schema,
                source_db_label,
                args.target_dbname,
                csv_path,
                report_dir,
                len(seed_rows),
            )

        total_studies = len(study_items)
        for index, (source_key, study_uid, seed_plan_uids) in enumerate(study_items, start=1):
            source_db = source_db_names[source_key]
            source_conn_for_study = source_conns[source_key]
            meta = source_metas[source_key]
            source_rank = source_rank_by_key.get(source_key, len(SOURCE_DB_PRECEDENCE))
            try:
                progress(
                    show_progress,
                    (
                        f"[{index}/{total_studies}] Gathering study {study_uid} in {source_db} "
                        f"from {len(seed_plan_uids)} seed plan(s)"
                    ),
                )
                graph = gather_study_graph(source_conn_for_study, meta, study_uid, seed_plan_uids)
                missing_patient_ids = find_missing_source_patients(source_conn_for_study, meta, graph.patient_ids)
                graph_patient_ids = {
                    clean_text(patient_id)
                    for patient_id in graph.patient_ids
                    if clean_text(patient_id)
                }
                missing_patient_id_set = set(missing_patient_ids)
                resolved_patient_ids.update(graph_patient_ids)
                missing_patient_ids_seen.update(missing_patient_id_set)
                for patient_id in missing_patient_ids:
                    progress(
                        show_progress,
                        f"[{index}/{total_studies}] not found patient PatientID={patient_id} in {source_db} Patient table",
                    )
                    missing_patient_rows.append(
                        {
                            "source_database": source_db,
                            "study_instance_uid": study_uid,
                            "seed_plan_uids": ";".join(seed_plan_uids),
                            "patient_id": patient_id,
                            "message": f"not found patient in {source_db} Patient table",
                        }
                    )
                progress(
                    show_progress,
                    (
                        f"[{index}/{total_studies}] Graph: "
                        f"{len(graph.series_uids)} series, "
                        f"{len(graph.instance_sops)} instances, "
                        f"{len(graph.rtplan_sops)} RTPLAN, "
                        f"{len(graph.rtstruct_sops)} RTSTRUCT, "
                        f"{len(graph.rtdose_sops)} RTDOSE, "
                        f"{len(graph.reg_sops)} REG, "
                        f"{len(graph.rtrecord_sops)} RTRECORD"
                    ),
                )
                copy_study_graph(
                    source_conn_for_study,
                    target_conn,
                    meta,
                    graph,
                    dry_run,
                    stats,
                    protected_natural_keys={
                        table: protected_natural_keys_for_source(
                            copied_natural_key_ranks,
                            table,
                            source_rank,
                        )
                        for table in NATURAL_TABLE_PK
                    },
                    progress_callback=lambda msg, i=index, n=total_studies, db=source_db: progress(
                        show_progress,
                        f"[{i}/{n}] {db}: {msg}",
                    ),
                )
                if args.commit:
                    target_conn.commit()
                    record_graph_natural_key_ranks(copied_natural_key_ranks, graph, source_rank)
                    importable_patient_ids.update(graph_patient_ids - missing_patient_id_set)
                    copied_seed_uids.update(clean_text(uid) for uid in seed_plan_uids if clean_text(uid))
                    progress(show_progress, f"[{index}/{total_studies}] Committed study {study_uid} from {source_db}")
                else:
                    target_conn.rollback()
                    record_graph_natural_key_ranks(copied_natural_key_ranks, graph, source_rank)
                    importable_patient_ids.update(graph_patient_ids - missing_patient_id_set)
                    copied_seed_uids.update(clean_text(uid) for uid in seed_plan_uids if clean_text(uid))
                    progress(show_progress, f"[{index}/{total_studies}] Dry-run complete for study {study_uid} from {source_db}")
            except Exception as exc:  # noqa: BLE001 - report and continue by study chunk.
                if target_conn is not None:
                    target_conn.rollback()
                progress(show_progress, f"[{index}/{total_studies}] FAILED study {study_uid} from {source_db}: {exc}")
                failed_chunks.append(
                    {
                        "source_database": source_db,
                        "study_instance_uid": study_uid,
                        "seed_plan_uids": ";".join(seed_plan_uids),
                        "error": str(exc),
                        "traceback": traceback.format_exc(),
                    }
                )

        failed_chunks.extend(unresolved_found_plans)
        progress(show_progress, "Writing report files")
        csv_copied_unique_rows = unique_seed_patient_plan_pairs(seed_rows, copied_seed_uids)
        copied_unique_report = "csv_added_unique.csv" if args.commit else "csv_would_add_unique.csv"
        write_csv_report(
            report_dir / "csv_seen_unique.csv",
            csv_unique_seen_rows,
            ("patient_mrn", "rtplan_suid"),
        )
        write_csv_report(
            report_dir / copied_unique_report,
            csv_copied_unique_rows,
            ("patient_mrn", "rtplan_suid"),
        )
        write_csv_report(
            report_dir / "missing_patients.csv",
            missing_patient_rows,
            ("source_database", "study_instance_uid", "seed_plan_uids", "patient_id", "message"),
        )
        write_csv_report(
            report_dir / "failed_chunks.csv",
            failed_chunks,
            ("source_database", "study_instance_uid", "seed_plan_uids", "error", "traceback"),
        )

        write_json_report(
            report_dir / "copy_counts.json",
            {
                "mode": "commit" if args.commit else "dry_run",
                "source_databases": [spec["dbname"] for spec in source_specs],
                "resolved_plan_uids_by_source": resolved_by_source,
                "target_database": args.target_dbname,
                "csv_path": str(csv_path),
                "report_dir": str(report_dir),
                "seed_rows": len(seed_rows),
                "unique_seed_uids": len(unique_seed_uids),
                "duplicate_seed_uids": duplicate_uid_count,
                "invalid_csv_rows": len(invalid_rows),
                "csv_unique_patient_rtplan_pairs_seen": len(csv_unique_seen_rows),
                "csv_unique_patient_rtplan_pairs_added_to_db": len(csv_copied_unique_rows) if args.commit else 0,
                "csv_unique_patient_rtplan_pairs_would_add_to_db": 0 if args.commit else len(csv_copied_unique_rows),
                "csv_unique_seen_report": str(report_dir / "csv_seen_unique.csv"),
                "csv_unique_added_or_would_add_report": str(report_dir / copied_unique_report),
                "missing_in_source": len(missing_uids),
                "total_patient_ids": len(resolved_patient_ids),
                "importable_patients": len(importable_patient_ids),
                "missing_patients": len(missing_patient_ids_seen),
                "missing_patient_references": len(missing_patient_rows),
                "resolved_source_study_chunks": len(study_items),
                "resolved_studies": len(selected_study_to_seed_uids),
                "failed_chunks": len(failed_chunks),
                "tables": stats.as_dict(),
            },
        )

        if not args.commit:
            write_dry_run_summary(
                report_dir / "dry_run_summary.txt",
                csv_path=csv_path,
                source_db=source_db_label,
                target_db=args.target_dbname,
                seed_rows=len(seed_rows),
                unique_seed_uids=len(unique_seed_uids),
                duplicate_seed_uids=duplicate_uid_count,
                invalid_rows=len(invalid_rows),
                csv_unique_seen=len(csv_unique_seen_rows),
                csv_unique_would_add=len(csv_copied_unique_rows),
                missing_source=len(missing_uids),
                total_patients=len(resolved_patient_ids),
                importable_patients=len(importable_patient_ids),
                missing_patients=len(missing_patient_ids_seen),
                resolved_studies=len(selected_study_to_seed_uids),
                failed_chunks=len(failed_chunks),
                stats=stats,
            )

        if args.commit and audit_run_id is not None:
            finalize_audit_run(
                target_conn,
                args.schema,
                audit_run_id,
                seed_rows,
                source_plans,
                selected_study_to_seed_uids,
                missing_uids,
                failed_chunks,
                stats,
            )

        print(f"Mode: {'COMMIT' if args.commit else 'DRY RUN'}")
        print(f"Source DBs checked: {source_db_label}")
        for source_db, resolved_count in resolved_by_source.items():
            print(f"Resolved plan UIDs in {source_db}: {resolved_count}")
        print(f"Seed rows: {len(seed_rows)} ({len(unique_seed_uids)} unique RT Plan UIDs)")
        print(f"CSV unique patient/RTPlan pairs seen: {len(csv_unique_seen_rows)}")
        if args.commit:
            print(f"CSV unique patient/RTPlan pairs added to DB: {len(csv_copied_unique_rows)}")
        else:
            print(f"CSV unique patient/RTPlan pairs that would add to DB: {len(csv_copied_unique_rows)}")
        print(f"Resolved source study chunks: {len(study_items)}")
        print(f"Resolved unique studies: {len(selected_study_to_seed_uids)}")
        print(f"Missing source plans after checking all sources: {len(missing_uids)}")
        print(f"Total patient IDs in resolved studies: {len(resolved_patient_ids)}")
        if args.commit:
            print(f"Patients imported: {len(importable_patient_ids)}")
        else:
            print(f"Patients that would import: {len(importable_patient_ids)}")
        print(f"Missing source patients: {len(missing_patient_ids_seen)}")
        print(f"Failed chunks: {len(failed_chunks)}")
        print(f"CSV unique seen report: {report_dir / 'csv_seen_unique.csv'}")
        if args.commit:
            print(f"CSV unique added report: {report_dir / copied_unique_report}")
        else:
            print(f"CSV unique would-add report: {report_dir / copied_unique_report}")
        print(f"Reports: {report_dir}")
        if not args.commit:
            print("No target changes were written. Re-run with --commit to copy data.")

        return 2 if failed_chunks else 0

    except Exception as exc:  # noqa: BLE001 - CLI top-level error reporting.
        if target_conn is not None:
            target_conn.rollback()
        write_json_report(
            report_dir / "fatal_error.json",
            {"error": str(exc), "traceback": traceback.format_exc()},
        )
        print(f"Fatal error: {exc}", file=sys.stderr)
        print(f"Reports: {report_dir}", file=sys.stderr)
        return 1
    finally:
        for conn in source_conns.values():
            conn.close()
        if target_conn is not None:
            target_conn.close()


if __name__ == "__main__":
    raise SystemExit(main())
