from __future__ import annotations

import csv
import io
import pathlib
from dataclasses import asdict, dataclass

from .phi_cde import CDE_DICTIONARY, PHI_COLUMN_PATTERNS


@dataclass(frozen=True)
class RedcapVariable:
    name: str
    form_name: str
    field_type: str
    field_label: str
    choices_or_calcs: str
    is_identifier: bool
    matched_cde: str | None
    matched_standard: str | None


@dataclass(frozen=True)
class RedcapSummary:
    file_name: str
    variable_count: int
    form_names: list[str]
    identifier_variables: list[str]
    cde_mapped_count: int
    variables: list[RedcapVariable]

    def to_dict(self) -> dict:
        return {
            "fileName": self.file_name,
            "variableCount": self.variable_count,
            "formNames": self.form_names,
            "identifierVariables": self.identifier_variables,
            "cdeMappedCount": self.cde_mapped_count,
            "variables": [asdict(v) for v in self.variables],
        }


def _col(row: dict[str, str], *candidates: str) -> str:
    lowered = {k.strip().lower(): (v or "").strip() for k, v in row.items() if k}
    for cand in candidates:
        if cand in lowered:
            return lowered[cand]
    return ""


def parse_redcap_dictionary(file_name: str, csv_text: str) -> RedcapSummary:
    """Parse a REDCap Data Dictionary CSV (metadata only, zero patient rows)."""
    cleaned = csv_text.lstrip("\ufeff")
    reader = csv.DictReader(io.StringIO(cleaned))
    variables: list[RedcapVariable] = []
    forms: list[str] = []
    seen_forms: set[str] = set()
    identifiers: list[str] = []
    cde_count = 0

    for row in reader:
        var_name = _col(row, "variable / field name", "field_name", "variable")
        if not var_name:
            continue
        form_name = _col(row, "form name", "form_name") or "default_form"
        field_type = _col(row, "field type", "field_type") or "text"
        field_label = _col(row, "field label", "field_label")
        choices = _col(row, "choices, calculations, or slider labels", "select_choices_or_calculations")
        id_flag_raw = _col(row, "identifier?", "identifier").lower()

        is_id = id_flag_raw in {"y", "yes", "1", "true"} or any(
            pat.search(var_name) for pat, _ in PHI_COLUMN_PATTERNS
        )
        if is_id:
            identifiers.append(var_name)

        matched_cde: str | None = None
        matched_std: str | None = None
        for pat, cde_id, std, _ in CDE_DICTIONARY:
            if pat.search(var_name):
                matched_cde = cde_id
                matched_std = std
                cde_count += 1
                break

        if form_name not in seen_forms:
            seen_forms.add(form_name)
            forms.append(form_name)

        variables.append(
            RedcapVariable(
                name=var_name,
                form_name=form_name,
                field_type=field_type,
                field_label=field_label,
                choices_or_calcs=choices,
                is_identifier=is_id,
                matched_cde=matched_cde,
                matched_standard=matched_std,
            )
        )

    return RedcapSummary(
        file_name=file_name,
        variable_count=len(variables),
        form_names=forms,
        identifier_variables=identifiers,
        cde_mapped_count=cde_count,
        variables=variables,
    )


def parse_redcap_file(path: pathlib.Path) -> RedcapSummary:
    return parse_redcap_dictionary(path.name, path.read_text(encoding="utf-8", errors="replace"))
