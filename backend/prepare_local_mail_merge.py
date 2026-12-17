"""Build and load a privacy-scrubbed local mail-merge template library.

The source directory is read-only. Sanitized Word/PDF copies are written to a
local output directory, then stored in a local SQLite database. No network
services or cloud storage are used by this script.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import re
import shutil
import sqlite3
import subprocess
import sys
import zipfile
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from app import document_templates
from app.migrate import run_migrations


STORY_PART_RE = re.compile(
    r"^word/(?:document|header\d+|footer\d+|footnotes|endnotes)\.xml$"
)

PDF_ALLOWLIST = {
    "FORM_M.pdf",
    "2017_Borang_Tutup_Akaun_PSI_CSMA-750-51_ver3.pdf",
    "2021_borang-penutupan-akaun_2021-rev1.pdf",
    "Borang_Permohonan_dan_Terma_dan_Syarat_Kontrak_Bekalan_Elektrik-English.pdf",
    "Business_NonDomestic_Supply_Application_Form.pdf",
    "Electricity_Supply_Application_Form_2021.pdf",
    "Old -Domestic_Supply_Application_Form.pdf",
}

# This source variant contains a handwritten signature image. Equivalent TNB
# owner-authorisation variants remain available without retaining biometrics.
SIGNED_DOCX = "Surat Wakil - TNB-Owner(SSH).docx"

# This sample has no merge fields, so its visible details cannot be associated
# with reliable user-editable fields. Tagged role-specific variants are kept.
UNTAGGED_DOCX = "PBA - Termination Letter.docx"

# Privacy-safe labels shown in the Mail merge library and Generate picker.
# They describe the business purpose and party combination without exposing
# source filenames, property names, staff initials, or former customer names.
DISPLAY_LABELS = {
    ("Authorisation", 1): "Tenancy & Utilities - Alternate Owner Bank Authorisation",
    ("Authorisation", 2): "Tenancy & Utilities - Personal Owner Authorisation",
    ("Authorisation", 3): "Tenancy & Utilities - Company Owner Bank Authorisation",
    ("Authorisation", 4): "Tenancy & Utilities - Company Owner Authorisation",
    ("Authorisation", 5): "Tenancy & Utilities - Personal Owner Bank Authorisation",
    ("Authorisation", 6): "Tenancy & Utilities - Personal Tenant Authorisation",
    ("Authorisation", 7): "Tenancy & Utilities - Company Tenant Authorisation",
    ("PBA", 1): "PBA - Lost Deposit Receipt Letter (Legacy)",
    ("PBA", 2): "PBA - Lost Deposit Receipt Letter",
    ("PBA", 3): "PBA - Account Termination (Company Tenant)",
    ("PBA", 4): "PBA - Account Termination (Personal Tenant)",
    ("PBA", 5): "PBA - Account Termination (Company Owner)",
    ("PBA", 6): "PBA - Account Termination (Personal Owner)",
    ("PBA", 7): "PBA - Non-Objection (Company Owner and Personal Tenant, Malay)",
    ("PBA", 8): "PBA - Non-Objection (Company Owner and Personal Tenant, English)",
    ("PBA", 9): "PBA - Non-Objection (Personal Owner and Personal Tenant)",
    ("PBA", 10): "PBA - Non-Objection (Personal Owner and Company Tenant)",
    ("PBA", 11): "PBA - Non-Objection (Personal Owner)",
    ("PBA", 12): "PBA - Representative Letter (Personal Owner, Premises Included)",
    ("PBA", 13): "PBA - Representative Letter (Company Tenant, Director)",
    ("PBA", 14): "PBA - Representative Letter (Company Tenant, Company Details)",
    ("PBA", 15): "PBA - Representative Letter (Personal Owner, Compact)",
    ("Tenancy", 1): "Tenancy Agreement - Company Owner and Company Tenant",
    ("Tenancy", 2): "Tenancy Agreement - Personal Owner and Company Tenant (Variant A)",
    ("Tenancy", 3): "Tenancy Agreement - Personal Owner and Company Tenant (Variant B)",
    ("Tenancy", 4): "Tenancy Agreement - Personal Owner and Company Tenant (IWK Clause)",
    ("Tenancy", 5): "Tenancy Agreement - Personal Owner and Company Tenant (Standard)",
    ("Tenancy", 6): "Tenancy Agreement - Personal Owner and Personal Tenant",
    ("TNB", 1): "TNB - Representative Letter (Personal Owner, Compact)",
    ("TNB", 2): "TNB - Representative Letter (Company Owner, Director)",
    ("TNB", 3): "TNB - Representative Letter (Personal Owner, Detailed)",
    ("TNB", 4): "TNB - Representative Letter (Company Tenant, Variant A)",
    ("TNB", 5): "TNB - Representative Letter (Company Tenant, Variant B)",
    ("TNB", 6): "TNB - Representative Letter (Company Tenant, Director Representative)",
    ("TNB", 7): "TNB - Representative Letter (Company Tenant, Employee Representative)",
    ("TNB", 8): "TNB - Representative Letter (Company Tenant, Partner Representative)",
    ("TNB", 9): "TNB - Representative Letter (Personal Tenant, Detailed)",
    ("TNB", 10): "TNB - Representative Letter (Personal Tenant, Compact)",
    ("TNB", 11): "TNB - Supply Authorisation (Company Owner)",
    ("TNB", 12): "TNB - Supply Authorisation (Company Tenant, Variant A)",
    ("TNB", 13): "TNB - Supply Authorisation (Company Tenant, Variant B)",
    ("TNB", 14): "TNB - Supply Authorisation (Company Owner, Short Form)",
    ("TNB", 15): "TNB - Supply Authorisation (Personal Owner)",
    ("TNB", 16): "TNB - Supply Authorisation (Company Tenant, Variant C)",
    ("TNB", 17): "TNB - Refund Authorisation (Company Owner, Bank Account)",
    ("TNB", 18): "TNB - Early Supply Request (Personal Owner)",
    ("TNB", 19): "TNB - Early Supply Request (Company Owner)",
}

SENSITIVE_NATIVE_KEYS = {
    "landlord",
    "landlord_name",
    "landlord_ic",
    "address",
    "l_company",
    "l_co_no",
    "landlord_rep_name",
    "landlord_rep_ic",
    "owner_phone",
    "email",
    "bank",
    "account_no",
    "tenant",
    "tenant_name",
    "tenant_ic",
    "tenant_company",
    "tenant_co_no",
    "tenant_rep_name",
    "tenant_rep_ic",
    "tenant_address",
    "tenant_phone",
    "tenant_email",
    "tenant_bank",
    "tenant_b_no",
    "tenant_emergency_name",
    "tenant_emergency_phone",
    "authorised_name",
    "authorised_ic",
    "authorised_add",
    "alternate_owner",
    "alternate_owner_ic",
    "a_owner_bank",
    "a_owner_bank_ac",
    "demised_premises",
    "premises_address",
    "demised_block_building",
    "demised_unit_level",
    "demised_street",
    "demised_city",
    "demised_state",
    "demised_postcode",
    "pba",
    "pbb",
    "meter",
}

PII_PATTERNS = (
    (
        "redacted_email",
        re.compile(r"(?i)(?<![\w.+-])[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}(?![\w.-])"),
    ),
    ("redacted_ic", re.compile(r"(?<!\d)\d{6}-?\d{2}-?\d{4}(?!\d)")),
    (
        "redacted_phone",
        re.compile(r"(?<!\d)(?:\+?60[- ]?|0)1\d(?:[- ]?\d){7,8}(?!\d)"),
    ),
    (
        "redacted_account",
        re.compile(r"(?<![\d{])\d(?:[ -]?\d){7,17}(?![\d}])"),
    ),
    (
        "redacted_ic_suffix",
        re.compile(r"(?<!\d)-?(?:\d{2,6}-)?\d{2}-\d{4}(?!\d)|-\d{4}(?!\d)"),
    ),
    (
        "date",
        re.compile(
            r"(?i)(?<!\w)(?:\d{1,2}(?:st|nd|rd|th)?\s+"
            r"(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|"
            r"Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|Sep(?:tember)?|Oct(?:ober)?|"
            r"Nov(?:ember)?|Dec(?:ember)?)\s+\d{4}|"
            r"\d{1,2}[/-](?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|"
            r"Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|Sep(?:tember)?|Oct(?:ober)?|"
            r"Nov(?:ember)?|Dec(?:ember)?)[/-]\d{4}|"
            r"\d{1,2}[/-]\d{1,2}[/-]\d{2,4})(?!\w)"
        ),
    ),
)

NAME_TOKEN = r"(?:[A-Z][A-Za-z'@.-]{1,}|(?:bin|binti|bt|a/l|a/p))"
NAME_SEQUENCE = rf"{NAME_TOKEN}(?:\s+{NAME_TOKEN}){{1,5}}"
NAME_BEFORE_ID_RE = re.compile(
    rf"(?<![\w{{]){NAME_SEQUENCE}(?=\s+(?:I\.?C\.?|NRIC|IC)\s*[:.])"
)
NAME_BEFORE_REDACTED_ID_RE = re.compile(
    rf"(?<![\w{{]){NAME_SEQUENCE}"
    rf"(?=\s*\{{\{{redacted_(?:ic|account|ic_suffix)_\d+\}}\}})"
)
NAME_AFTER_LABEL_RE = re.compile(
    rf"(?i)(?:(?<=Name: )|(?<=Name : )|(?<=Payee: )|(?<=Payee : )){NAME_SEQUENCE}"
)
COMPANY_SEQUENCE_RE = re.compile(
    r"(?i)(?<![\w{])[A-Z][A-Za-z0-9&'@.,()/-]*(?:\s+[A-Za-z0-9&'@.,()/-]+){0,8}"
    r"\s+(?:Sdn\.?\s+Bhd\.?|Berhad|Enterprise|Trading)(?![\w}])"
)

STANDALONE_NAME_EXCLUSIONS = {
    "company letter head",
    "dear sir",
    "dear sir madam",
    "first schedule",
    "hong leong bank",
    "non objection letter",
    "perbadanan bekalan air pulau pinang",
    "pulau pinang",
    "second schedule",
    "sekian terima kasih",
    "surat kebenaran",
    "surat masuk awal",
    "surat wakil",
    "tenaga nasional berhad",
    "tenancy agreement",
    "thank you",
    "to whom it may concern",
    "yang benar",
    "yours faithfully",
    "yours sincerely",
}

STANDALONE_NAME_BLOCK_FIRST = {
    "agreement",
    "alamat",
    "and",
    "bank",
    "borang",
    "company",
    "date",
    "dear",
    "director",
    "first",
    "landlord",
    "nama",
    "non",
    "owner",
    "perbadanan",
    "pulau",
    "rent",
    "second",
    "sekian",
    "sila",
    "surat",
    "tenaga",
    "tenancy",
    "tenant",
    "thank",
    "the",
    "to",
    "tuan",
    "unit",
    "witness",
    "yang",
    "yours",
}


@dataclass(frozen=True)
class PreparedTemplate:
    name: str
    file_name: str
    category: str
    kind: str
    path: Path
    placeholders: list[str]
    sha256: str


def _category(path: Path) -> str:
    lowered = "/".join(path.parts).casefold()
    if "/tenancy/" in f"/{lowered}/":
        return "Tenancy"
    if "/authorisation/" in f"/{lowered}/":
        return "Authorisation"
    if "/pba/" in f"/{lowered}/":
        return "PBA"
    if "/tnb/" in f"/{lowered}/":
        return "TNB"
    return "General"


def _native_results_from_paragraph(paragraph: bytes) -> dict[str, set[str]]:
    results: dict[str, set[str]] = {}
    for simple in document_templates._SIMPLE_FIELD_RE.finditer(paragraph):
        attribute = document_templates._SIMPLE_FIELD_INSTRUCTION_RE.search(
            simple.group("attrs")
        )
        if not attribute:
            continue
        key = document_templates._native_merge_key(
            document_templates._decode_xml_text(attribute.group("instruction"))
        )
        if not key:
            continue
        value = "".join(
            document_templates._decode_xml_text(node.group("content"))
            for node in document_templates._TEXT_RE.finditer(simple.group("body") or b"")
        ).strip()
        if value:
            results.setdefault(key, set()).add(value)

    state = "outside"
    instruction_parts: list[str] = []
    result_parts: list[str] = []
    for start, end in document_templates._leaf_run_spans(paragraph):
        run_xml = paragraph[start:end]
        field_char = document_templates._FIELD_CHAR_TYPE_RE.search(run_xml)
        field_type = field_char.group(1).decode("ascii") if field_char else None
        if state == "outside":
            if field_type == "begin":
                state = "instruction"
                instruction_parts = []
                result_parts = []
            continue
        if state == "instruction":
            instruction_parts.extend(
                document_templates._decode_xml_text(node.group("content") or b"")
                for node in document_templates._INSTR_TEXT_RE.finditer(run_xml)
            )
            if field_type == "separate":
                state = "result"
            elif field_type == "end":
                state = "outside"
            continue
        if field_type == "end":
            key = document_templates._native_merge_key("".join(instruction_parts))
            value = "".join(result_parts).strip()
            if key and value:
                results.setdefault(key, set()).add(value)
            state = "outside"
            instruction_parts = []
            result_parts = []
        elif not field_type:
            result_parts.extend(
                document_templates._decode_xml_text(node.group("content"))
                for node in document_templates._TEXT_RE.finditer(run_xml)
            )
    return results


def _native_results(data: bytes) -> dict[str, set[str]]:
    combined: dict[str, set[str]] = {}
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        for info in archive.infolist():
            normalized = document_templates._normalized_package_path(info.filename)
            if not STORY_PART_RE.match(normalized):
                continue
            xml = archive.read(info)
            for paragraph in document_templates._paragraphs_depth_first(xml):
                for key, values in _native_results_from_paragraph(
                    paragraph
                ).items():
                    combined.setdefault(key, set()).update(values)
    return combined


def _replace_matches_in_paragraph(
    paragraph: bytes,
    replacements: list[tuple[re.Pattern[str], str]],
) -> bytes:
    nodes = list(document_templates._TEXT_RE.finditer(paragraph))
    if not nodes:
        return paragraph
    texts = [
        document_templates._decode_xml_text(node.group("content")) for node in nodes
    ]
    combined = "".join(texts)
    spans: list[tuple[int, int, str]] = []
    for pattern, replacement in replacements:
        spans.extend(
            (match.start(), match.end(), replacement)
            for match in pattern.finditer(combined)
        )
    if not spans:
        return paragraph

    # Prefer earlier and longer matches, then remove overlaps. This makes an
    # NRIC win over a generic numeric identifier at the same position.
    spans.sort(key=lambda item: (item[0], -(item[1] - item[0])))
    selected: list[tuple[int, int, str]] = []
    occupied_until = -1
    for span in spans:
        if span[0] >= occupied_until:
            selected.append(span)
            occupied_until = span[1]

    lengths = [len(text) for text in texts]
    for start, end, replacement in reversed(selected):
        start_index, start_offset = document_templates._locate_text_node(lengths, start)
        end_index, end_offset = document_templates._locate_text_node(lengths, end - 1)
        if start_index == end_index:
            texts[start_index] = (
                texts[start_index][:start_offset]
                + replacement
                + texts[start_index][end_offset + 1 :]
            )
        else:
            texts[start_index] = texts[start_index][:start_offset] + replacement
            for index in range(start_index + 1, end_index):
                texts[index] = ""
            texts[end_index] = texts[end_index][end_offset + 1 :]

    updated = paragraph
    for node, text_value in reversed(list(zip(nodes, texts))):
        start, end = node.span("content")
        updated = (
            updated[:start]
            + document_templates._encode_xml_text(text_value)
            + updated[end:]
        )
    return updated


def _replace_story_xml(
    xml: bytes, native_values: dict[str, set[str]]
) -> tuple[bytes, Counter[str]]:
    literal_replacements: list[tuple[re.Pattern[str], str]] = []
    for key in sorted(SENSITIVE_NATIVE_KEYS):
        for value in sorted(native_values.get(key, set()), key=len, reverse=True):
            # Avoid replacing generic labels or single-character cached values.
            if len(value.strip()) >= 3 and not value.startswith("{{"):
                literal_replacements.append(
                    (re.compile(re.escape(value), re.IGNORECASE), "{{" + key + "}}")
                )

    counters: Counter[str] = Counter()
    def transform(paragraph: bytes) -> bytes:
        paragraph = _replace_matches_in_paragraph(paragraph, literal_replacements)

        text = "".join(
            document_templates._decode_xml_text(node.group("content"))
            for node in document_templates._TEXT_RE.finditer(paragraph)
        )
        contextual_names: list[str] = []
        contextual_names.extend(match.group(0) for match in NAME_BEFORE_ID_RE.finditer(text))
        contextual_names.extend(
            match.group(0) for match in NAME_BEFORE_REDACTED_ID_RE.finditer(text)
        )
        contextual_names.extend(match.group(0) for match in NAME_AFTER_LABEL_RE.finditer(text))
        contextual_names.extend(match.group(0) for match in COMPANY_SEQUENCE_RE.finditer(text))
        for match in re.finditer(NAME_SEQUENCE, text):
            prefix = text[: match.start()].rstrip()
            suffix = text[match.end() :].lstrip()
            if prefix.endswith("}}") or suffix.startswith("{{redacted_"):
                contextual_names.append(match.group(0))

        stripped = text.strip()
        stripped_words = stripped.split()
        if (
            3 <= len(stripped_words) <= 6
            and len(stripped) <= 80
            and "{{" not in stripped
            and not re.search(r"[\d:;,!?()]", stripped)
            and not stripped.isupper()
            and re.fullmatch(NAME_SEQUENCE, stripped)
            and stripped.casefold() not in STANDALONE_NAME_EXCLUSIONS
            and stripped_words[0].casefold() not in STANDALONE_NAME_BLOCK_FIRST
        ):
            contextual_names.append(stripped)

        for value in dict.fromkeys(contextual_names):
            if value.casefold() in STANDALONE_NAME_EXCLUSIONS:
                continue
            counters["name"] += 1
            paragraph = _replace_matches_in_paragraph(
                paragraph,
                [
                    (
                        re.compile(re.escape(value), re.IGNORECASE),
                        "{{name_" + str(counters["name"]) + "}}",
                    )
                ],
            )

        for prefix, pattern in PII_PATTERNS:
            text = "".join(
                document_templates._decode_xml_text(node.group("content"))
                for node in document_templates._TEXT_RE.finditer(paragraph)
            )
            values = list(dict.fromkeys(match.group(0) for match in pattern.finditer(text)))
            for value in values:
                counters[prefix] += 1
                placeholder = "{{" + prefix + "_" + str(counters[prefix]) + "}}"
                paragraph = _replace_matches_in_paragraph(
                    paragraph, [(re.compile(re.escape(value)), placeholder)]
                )

        return paragraph

    return document_templates._transform_paragraphs(xml, transform), counters


def _rewrite_docx(data: bytes) -> tuple[bytes, Counter[str]]:
    native_values = _native_results(data)
    masked_buffer = io.BytesIO()

    def strip_remaining_fields(xml: bytes) -> bytes:
        xml = document_templates._SIMPLE_FIELD_RE.sub(b"", xml)
        spans = list(document_templates._leaf_run_spans(xml))
        runs = [xml[start:end] for start, end in spans]
        state = "outside"
        field_indices: list[int] = []
        for index, run in enumerate(runs):
            field_char = document_templates._FIELD_CHAR_TYPE_RE.search(run)
            field_type = field_char.group(1).decode("ascii") if field_char else None
            if state == "outside":
                if field_type == "begin":
                    state = "field"
                    field_indices = [index]
                continue
            field_indices.append(index)
            if field_type == "end":
                for field_index in field_indices:
                    runs[field_index] = b""
                state = "outside"
                field_indices = []

        output = bytearray()
        cursor = 0
        for (start, end), run in zip(spans, runs):
            output.extend(xml[cursor:start])
            output.extend(run)
            cursor = end
        output.extend(xml[cursor:])
        return bytes(output)

    with zipfile.ZipFile(io.BytesIO(data)) as source, zipfile.ZipFile(
        masked_buffer, "w"
    ) as target:
        for info in source.infolist():
            payload = source.read(info)
            normalized = document_templates._normalized_package_path(info.filename)
            if STORY_PART_RE.match(normalized):
                payload = document_templates._mask_native_xml(payload)
                # The public upload path intentionally rejects every non-merge
                # Word field. Remove remaining legacy pagination/automation
                # fields and their cached values instead of storing active
                # instructions or misleading constant page numbers.
                payload = strip_remaining_fields(payload)
            target.writestr(info, payload)
    masked = masked_buffer.getvalue()
    document_templates.validate_docx(masked)
    output = io.BytesIO()
    total: Counter[str] = Counter()
    with zipfile.ZipFile(io.BytesIO(masked)) as source, zipfile.ZipFile(
        output, "w"
    ) as target:
        for info in source.infolist():
            payload = source.read(info)
            normalized = document_templates._normalized_package_path(info.filename)
            if STORY_PART_RE.match(normalized):
                payload, counters = _replace_story_xml(payload, native_values)
                total.update(counters)
            target.writestr(info, payload)
    result = output.getvalue()
    document_templates.validate_docx(result)
    return result, total


def _visible_story_paragraphs(data: bytes) -> list[str]:
    paragraphs: list[str] = []
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        for info in archive.infolist():
            normalized = document_templates._normalized_package_path(info.filename)
            if STORY_PART_RE.match(normalized):
                xml = archive.read(info)
                for paragraph in document_templates._paragraphs_depth_first(xml):
                    paragraphs.append(
                        "".join(
                            document_templates._decode_xml_text(node.group("content"))
                            for node in document_templates._TEXT_RE.finditer(paragraph)
                        )
                    )
    return paragraphs


def _verify_docx(data: bytes) -> list[str]:
    document_templates.validate_docx(data)
    paragraphs = _visible_story_paragraphs(data)
    text = "\n".join(paragraphs)
    failures: list[str] = []
    if re.search(r"\bMERGEFIELD\b", text, re.IGNORECASE):
        failures.append("native MERGEFIELD instruction remains")
    for prefix, pattern in PII_PATTERNS:
        if any(pattern.search(paragraph) for paragraph in paragraphs):
            failures.append(f"visible {prefix} pattern remains")
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        for info in archive.infolist():
            payload = archive.read(info)
            if b"MERGEFIELD" in payload.upper():
                failures.append("native MERGEFIELD package data remains")
                break
    return failures


def _scrub_metadata(
    source: Path,
    target: Path,
    privacy_script: Path,
    privacy_python: Path,
) -> None:
    subprocess.run(
        [str(privacy_python), str(privacy_script), str(source), "--out", str(target)],
        check=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )


def prepare(
    source_dir: Path,
    output_dir: Path,
    privacy_script: Path,
    privacy_python: Path,
) -> tuple[list[PreparedTemplate], dict[str, int]]:
    if not source_dir.is_dir():
        raise SystemExit(f"Source directory does not exist: {source_dir}")
    staging = output_dir.with_name(output_dir.name + ".staging")
    if staging.exists():
        shutil.rmtree(staging)
    staging.mkdir(parents=True)

    counters: Counter[str] = Counter()
    prepared: list[PreparedTemplate] = []
    category_numbers: Counter[str] = Counter()

    source_files = sorted(path for path in source_dir.rglob("*") if path.is_file())
    for source in source_files:
        category = _category(source)
        suffix = source.suffix.casefold()
        if source.name.startswith("~$"):
            counters["temporary_excluded"] += 1
            continue
        if suffix == ".doc":
            counters["legacy_doc_excluded"] += 1
            continue
        if suffix == ".docx":
            if source.name == SIGNED_DOCX:
                counters["signed_docx_excluded"] += 1
                continue
            if source.name == UNTAGGED_DOCX:
                counters["untagged_docx_excluded"] += 1
                continue
            original = document_templates.sanitize_docx(source.read_bytes())
            try:
                rewritten, replacement_counts = _rewrite_docx(original)
            except Exception as exc:
                raise RuntimeError(f"Could not sanitize local Word source {source.name}: {exc}") from exc
            counters.update(replacement_counts)
            category_numbers[category] += 1
            number = category_numbers[category]
            safe_stem = f"{category.lower()}-mail-merge-{number:02d}"
            category_dir = staging / category.lower()
            category_dir.mkdir(parents=True, exist_ok=True)
            intermediate = category_dir / (safe_stem + ".working.docx")
            destination = category_dir / (safe_stem + ".docx")
            intermediate.write_bytes(rewritten)
            _scrub_metadata(
                intermediate,
                destination,
                privacy_script,
                privacy_python,
            )
            intermediate.unlink()
            final_data = destination.read_bytes()
            failures = _verify_docx(final_data)
            if failures:
                raise RuntimeError(f"{source.name}: {', '.join(failures)}")
            placeholders = document_templates.extract_placeholders(final_data)
            prepared.append(
                PreparedTemplate(
                    name=DISPLAY_LABELS.get(
                        (category, number),
                        f"{category} Mail Merge {number:02d}",
                    ),
                    file_name=destination.name,
                    category=category,
                    kind="docx",
                    path=destination,
                    placeholders=placeholders,
                    sha256=hashlib.sha256(final_data).hexdigest(),
                )
            )
            counters["docx_included"] += 1
            continue
        if suffix == ".pdf":
            counters["pdf_excluded_by_safety_policy"] += 1
        else:
            counters["unsupported_excluded"] += 1

    display_names = [item.name for item in prepared]
    if len(display_names) != len(set(display_names)):
        raise RuntimeError("Mail merge display labels must be unique.")

    manifest = {
        "created_at": datetime.now(timezone.utc).isoformat(),
        "storage": "local-only",
        "privacy": {
            "neutral_file_names": True,
            "word_metadata_scrubbed": True,
            "native_mail_merge_samples_masked": True,
            "signed_source_variant_excluded": True,
        },
        "counts": dict(sorted(counters.items())),
        "templates": [
            {
                "name": item.name,
                "file_name": item.file_name,
                "category": item.category,
                "kind": item.kind,
                "placeholders": item.placeholders,
                "sha256": item.sha256,
            }
            for item in prepared
        ],
    }
    (staging / "manifest.json").write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    if output_dir.exists():
        shutil.rmtree(output_dir)
    staging.rename(output_dir)

    # Replace staging paths with their final local paths.
    prepared = [
        PreparedTemplate(
            name=item.name,
            file_name=item.file_name,
            category=item.category,
            kind=item.kind,
            path=output_dir / item.path.relative_to(staging),
            placeholders=item.placeholders,
            sha256=item.sha256,
        )
        for item in prepared
    ]
    return prepared, dict(counters)


def load_sqlite(database_path: Path, templates: list[PreparedTemplate]) -> None:
    database_path.parent.mkdir(parents=True, exist_ok=True)
    run_migrations()
    connection = sqlite3.connect(database_path)
    try:
        connection.execute("PRAGMA foreign_keys = ON")
        with connection:
            active_names = [item.file_name for item in templates]
            placeholders = ", ".join("?" for _ in active_names)
            connection.execute(
                f"""
                DELETE FROM document_templates
                WHERE (file_name LIKE 'authorisation-mail-merge-%.docx'
                       OR file_name LIKE 'pba-mail-merge-%.docx'
                       OR file_name LIKE 'tenancy-mail-merge-%.docx'
                       OR file_name LIKE 'tnb-mail-merge-%.docx')
                  AND file_name NOT IN ({placeholders})
                """,
                active_names,
            )
            # Remove only rows created by an earlier local preparation pass
            # before PDF support was changed to fail closed.
            connection.execute(
                """
                DELETE FROM document_templates
                WHERE file_kind = 'pdf'
                  AND (file_name LIKE 'pba-official-form-%.pdf'
                       OR file_name LIKE 'tnb-official-form-%.pdf')
                """
            )
            for item in templates:
                data = item.path.read_bytes()
                content_type = (
                    "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
                    if item.kind == "docx"
                    else "application/pdf"
                )
                existing = connection.execute(
                    "SELECT id FROM document_templates WHERE file_name = ?",
                    (item.file_name,),
                ).fetchone()
                values = (
                    item.name,
                    item.kind,
                    content_type,
                    len(data),
                    json.dumps(item.placeholders),
                    data,
                )
                if existing:
                    connection.execute(
                        """
                        UPDATE document_templates
                        SET name = ?, file_kind = ?, content_type = ?, file_size = ?,
                            placeholders_json = ?, file_data = ?, updated_at = CURRENT_TIMESTAMP
                        WHERE id = ?
                        """,
                        values + (existing[0],),
                    )
                else:
                    connection.execute(
                        """
                        INSERT INTO document_templates
                            (name, file_name, file_kind, content_type, file_size,
                             placeholders_json, file_data, uploaded_by_id,
                             created_at, updated_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?, NULL, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)
                        """,
                        (item.name, item.file_name) + values[1:],
                    )
    finally:
        connection.close()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source-dir", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--database", type=Path, required=True)
    parser.add_argument("--privacy-script", type=Path, required=True)
    parser.add_argument("--privacy-python", type=Path, default=Path(sys.executable))
    args = parser.parse_args()

    templates, counts = prepare(
        args.source_dir.resolve(),
        args.output_dir.resolve(),
        args.privacy_script.resolve(),
        args.privacy_python.resolve(),
    )
    load_sqlite(args.database.resolve(), templates)
    print(
        json.dumps(
            {
                "database": str(args.database.resolve()),
                "output_dir": str(args.output_dir.resolve()),
                "templates_loaded": len(templates),
                "counts": counts,
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
