from __future__ import annotations

import csv
import io
import pathlib
import re
from dataclasses import asdict, dataclass
from typing import Sequence

PHI_COLUMN_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\b(mrn|medical_record|patient_id_raw|chart_num)\b", re.I), "Potential medical record number (MRN)"),
    (re.compile(r"\b(ssn|social_security)\b", re.I), "Potential Social Security Number"),
    (re.compile(r"\b(dob|date_of_birth|birth_date|birthdate)\b", re.I), "Exact date of birth (HIPAA Safe Harbor identifier)"),
    (
        re.compile(r"\b(patient_name|first_name|last_name|full_name|email|phone|street_address|zip_code)\b", re.I),
        "Direct personal identifier",
    ),
)

PHI_VALUE_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\b\d{3}-\d{2}-\d{4}\b"), "Cell matches SSN pattern (NNN-NN-NNNN)"),
    (re.compile(r"\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b", re.I), "Cell contains an email address"),
)

CDE_DICTIONARY: tuple[tuple[re.Pattern[str], str, str, str | None], ...] = (
    (re.compile(r"^(age|age_years|age_yr)$", re.I), "C25150 / LOINC 30525-0", "NIH CDE / LOINC", "a"),
    (re.compile(r"^(age_weeks|age_wk)$", re.I), "ARRIVE-AGE-WK", "ARRIVE Essential 10", "wk"),
    (re.compile(r"^(sex|gender|biological_sex)$", re.I), "LOINC 76689-9", "NIH CDE / LOINC", None),
    (re.compile(r"^(strain|mouse_strain|animal_strain)$", re.I), "ARRIVE-STRAIN-RRID", "ARRIVE / MGI", None),
    (re.compile(r"^(bmi|body_mass_index)$", re.I), "LOINC 39156-5", "LOINC / OMOP", "kg/m2"),
    (re.compile(r"^(hba1c|a1c)$", re.I), "LOINC 4548-4", "LOINC / OMOP", "%"),
    (re.compile(r"^(sbp|systolic_bp)$", re.I), "LOINC 8480-6", "LOINC / OMOP", "mm[Hg]"),
    (re.compile(r"^(phq9|phq9_total|phq_9)$", re.I), "LOINC 44261-6", "NIH CDE / LOINC", "{score}"),
    (re.compile(r"^(gad7|gad7_total)$", re.I), "LOINC 70274-6", "NIH CDE / LOINC", "{score}"),
    (re.compile(r"^(escape_latency|mwm_escape_latency|latency_s|latency_ms)$", re.I), "CS-NEURO-MWM-LAT", "ConductScience Preclinical CDE", "s"),
    (re.compile(r"^(alternation_pct|ymaze_alternation|spontaneous_alternation)$", re.I), "CS-NEURO-YMAZE-ALT", "ConductScience Preclinical CDE", "%"),
    (re.compile(r"^(open_arm_time|epm_open_arm_pct)$", re.I), "CS-NEURO-EPM-OPEN", "ConductScience Preclinical CDE", "%"),
    (re.compile(r"^(treatment|treatment_arm|arm|group|intervention)$", re.I), "CDISC-ARM", "CDISC / ARRIVE", None),
    (re.compile(r"^(nct|nct_id|trial_id)$", re.I), "NCT-ID", "ClinicalTrials.gov", None),
    (re.compile(r"^(icd10|icd10_code|diagnosis_code)$", re.I), "ICD-10-CM", "OMOP / ICD-10-CM", None),
)


@dataclass(frozen=True)
class PhiFlag:
    column: str
    reason: str
    scope: str = "header"


@dataclass(frozen=True)
class CdeMatch:
    column: str
    cde_id: str
    standard: str
    ucum_unit: str | None


@dataclass(frozen=True)
class CsvAuditResult:
    file_name: str
    row_count: int
    column_count: int
    columns: list[str]
    phi_flags: list[PhiFlag]
    cde_matches: list[CdeMatch]
    unmapped_columns: list[str]
    share_score_preview: int

    def to_dict(self) -> dict:
        return {
            "fileName": self.file_name,
            "rowCount": self.row_count,
            "columnCount": self.column_count,
            "columns": self.columns,
            "phiFlags": [asdict(f) for f in self.phi_flags],
            "cdeMatches": [
                {
                    "column": m.column,
                    "cdeId": m.cde_id,
                    "standard": m.standard,
                    "ucumUnit": m.ucum_unit,
                }
                for m in self.cde_matches
            ],
            "unmappedColumns": self.unmapped_columns,
            "shareScorePreview": self.share_score_preview,
        }


def inspect_csv_text(file_name: str, csv_text: str, sample_rows: int = 200) -> CsvAuditResult:
    """Screen a CSV locally for HIPAA Safe Harbor PHI hints and NIH/OMOP/ARRIVE CDEs."""
    cleaned = csv_text.lstrip("\ufeff")
    delimiter = "\t" if file_name.lower().endswith(".tsv") else ","
    reader = csv.reader(io.StringIO(cleaned), delimiter=delimiter)
    rows = [r for r in reader if any(cell.strip() for cell in r)]
    if not rows:
        return CsvAuditResult(
            file_name=file_name,
            row_count=0,
            column_count=0,
            columns=[],
            phi_flags=[],
            cde_matches=[],
            unmapped_columns=[],
            share_score_preview=20,
        )

    columns = [col.strip() for col in rows[0] if col.strip()]
    data_rows = rows[1:]
    phi_flags: list[PhiFlag] = []
    seen_phi_cols: set[str] = set()
    cde_matches: list[CdeMatch] = []
    unmapped: list[str] = []

    for col in columns:
        for pat, reason in PHI_COLUMN_PATTERNS:
            if pat.search(col):
                phi_flags.append(PhiFlag(column=col, reason=reason, scope="header"))
                seen_phi_cols.add(col)
                break
        matched = False
        for pat, cde_id, standard, unit in CDE_DICTIONARY:
            if pat.search(col):
                cde_matches.append(CdeMatch(column=col, cde_id=cde_id, standard=standard, ucum_unit=unit))
                matched = True
                break
        if not matched:
            unmapped.append(col)

    # Lightweight value-level PHI scan over first N rows (zero data leaves the machine).
    for row in data_rows[:sample_rows]:
        for idx, value in enumerate(row):
            if idx >= len(columns):
                break
            col = columns[idx]
            if col in seen_phi_cols:
                continue
            cell = value.strip()
            if not cell:
                continue
            for pat, reason in PHI_VALUE_PATTERNS:
                if pat.search(cell):
                    phi_flags.append(PhiFlag(column=col, reason=reason, scope="value"))
                    seen_phi_cols.add(col)
                    break

    row_count = len(data_rows)
    cde_ratio = (len(cde_matches) / len(columns)) if columns else 0.0
    score = 45 + round(cde_ratio * 35) + (10 if row_count > 0 else 0) + (10 if not phi_flags else 0)
    score = min(100, max(20, score))

    return CsvAuditResult(
        file_name=file_name,
        row_count=row_count,
        column_count=len(columns),
        columns=columns,
        phi_flags=phi_flags,
        cde_matches=cde_matches,
        unmapped_columns=unmapped,
        share_score_preview=score,
    )


def inspect_path(target: pathlib.Path) -> list[CsvAuditResult]:
    """Audit a single CSV/TSV file or every CSV/TSV file under a directory."""
    if target.is_file():
        return [inspect_csv_text(target.name, target.read_text(encoding="utf-8", errors="replace"))]
    files: Sequence[pathlib.Path] = sorted(
        p for p in target.rglob("*") if p.is_file() and p.suffix.lower() in {".csv", ".tsv"}
    )
    return [inspect_csv_text(str(p.relative_to(target)), p.read_text(encoding="utf-8", errors="replace")) for p in files]
