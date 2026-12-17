"""Utilities for validating and filling user-supplied Word templates.

Templates use human-readable merge tags such as ``{{landlord_name}}``.  The
replacement works directly on OOXML text nodes so the uploaded document's
styles, headers, tables, images, and page layout remain untouched.
"""

from __future__ import annotations

import io
import json
import posixpath
import re
import unicodedata
import zipfile
import zlib
from datetime import date, datetime
from decimal import Decimal, ROUND_HALF_UP
from html import escape, unescape
from typing import Any, Iterable
from urllib.parse import unquote, urlsplit
from xml.etree import ElementTree

from app import models
from app.duration import resolve_tenant_duration
from app.payments import calculate_outstanding
from app.party_identity import active_party_name, visible_identity_value


MAX_TEMPLATE_BYTES = 15 * 1024 * 1024
MAX_PDF_BYTES = 25 * 1024 * 1024
MAX_TEMPLATE_PACK_BYTES = 35 * 1024 * 1024
MAX_TEMPLATE_PACK_ENTRIES = 200
MAX_TEMPLATE_PACK_UNCOMPRESSED_BYTES = 64 * 1024 * 1024
MAX_UNCOMPRESSED_BYTES = 80 * 1024 * 1024
MAX_ARCHIVE_ENTRIES = 2_500
MAX_XML_PART_BYTES = 20 * 1024 * 1024
MAX_PLACEHOLDER_OCCURRENCES = 1_000
MAX_UNIQUE_PLACEHOLDERS = 200
MAX_PLACEHOLDER_METADATA_BYTES = 256 * 1024
MAX_MERGE_VALUE_CHARS = 50_000
MAX_TOTAL_MERGE_VALUE_CHARS = 500_000
MAX_CUSTOM_MERGE_FIELDS = 100
MAX_RENDERED_UNCOMPRESSED_BYTES = 80 * 1024 * 1024
MAX_RENDERED_DOCX_BYTES = 30 * 1024 * 1024
MAX_PRINTER_SETTINGS_BYTES = 1024 * 1024

_CONTENT_TYPES_NAMESPACE = "http://schemas.openxmlformats.org/package/2006/content-types"
_RELATIONSHIP_NAMESPACES = {
    "http://schemas.openxmlformats.org/package/2006/relationships",
    "http://purl.oclc.org/ooxml/package/relationships",
}
_WORD_NAMESPACES = {
    "http://schemas.openxmlformats.org/wordprocessingml/2006/main",
    "http://purl.oclc.org/ooxml/wordprocessingml/main",
}
_DOCX_MAIN_CONTENT_TYPES = {
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml",
}
_PRINTER_SETTINGS_CONTENT_TYPE = (
    "application/vnd.openxmlformats-officedocument.wordprocessingml.printersettings"
)
_DANGEROUS_CONTENT_TYPE_FRAGMENTS = (
    "macroenabled",
    "mailmerge",
    "vbaproject",
    "activex",
    "oleobject",
    "application/vnd.openxmlformats-officedocument.package",
    "application/javascript",
    "application/ecmascript",
    "text/html",
    "application/xhtml",
    "image/svg",
)
_DANGEROUS_RELATIONSHIP_TYPE_FRAGMENTS = (
    "/attachedtemplate",
    "/vbaproject",
    "/activex",
    "/control",
    "/oleobject",
    "/package",
    "/afchunk",
    "/externaldata",
    "/externalconnection",
    "/customui",
    "/recipientdata",
)
_REMOVABLE_STALE_RELATIONSHIP_SUFFIXES = (
    "/mailmergesource",
    "/attachedtemplate",
    "/externaldata",
    "/externalconnection",
    "/recipientdata",
)
_STALE_WORD_SETTINGS_ELEMENTS = {"mailMerge", "attachedTemplate"}
_STALE_WORD_PARTS = {"word/recipientdata.xml"}
_XML_NAMESPACE_DECLARATION_RE = re.compile(
    rb"\bxmlns(?::(?P<prefix>[A-Za-z_][A-Za-z0-9_.-]*))?\s*=\s*"
    rb"(?P<quote>[\"'])(?P<uri>[^\"']+)(?P=quote)"
)
_DANGEROUS_PART_SUFFIXES = (
    ".exe", ".dll", ".com", ".bat", ".cmd", ".ps1",
    ".js", ".jse", ".vbs", ".vbe", ".wsf", ".hta", ".msi",
    ".scr", ".lnk", ".svg", ".html", ".htm", ".mht", ".mhtml",
)

_PLACEHOLDER_RE = re.compile(r"{{\s*([A-Za-z][A-Za-z0-9_]{0,63})\s*}}")
_PARAGRAPH_RE = re.compile(rb"<w:p(?:\s[^>]*)?>.*?</w:p>", re.DOTALL)
_PARAGRAPH_TAG_RE = re.compile(rb"</?w:p(?=[\s>])[^>]*>", re.DOTALL)
_TEXT_RE = re.compile(
    rb"<w:t(?P<attrs>\s[^>]*)?(?<!/)>(?P<content>.*?)</w:t>",
    re.DOTALL,
)
_RUN_RE = re.compile(rb"<w:r(?:\s[^>]*)?>.*?</w:r>", re.DOTALL)
_RUN_TAG_RE = re.compile(rb"</?w:r(?=[\s>])[^>]*>", re.DOTALL)
_INSTR_TEXT_RE = re.compile(
    rb"<w:instrText(?:\s[^>]*?)?(?:/>|>(?P<content>.*?)</w:instrText>)",
    re.DOTALL,
)
_FIELD_CHAR_TYPE_RE = re.compile(rb'w:fldCharType="(begin|separate|end)"')
_FIELD_CHAR_TAG_RE = re.compile(rb"<w:fldChar\b")
_SIMPLE_FIELD_RE = re.compile(
    rb"<w:fldSimple\b(?P<attrs>[^>]*?)(?:/>|>(?P<body>.*?)</w:fldSimple>)",
    re.DOTALL,
)
_SIMPLE_FIELD_INSTRUCTION_RE = re.compile(rb'w:instr="(?P<instruction>[^"]*)"')
_MERGE_FIELD_INSTRUCTION_RE = re.compile(
    r'\bMERGEFIELD\s+(?:"([^"]+)"|([A-Za-z][A-Za-z0-9_]{0,127}))',
    re.IGNORECASE,
)
_DATE_FORMAT_BODY = (
    r"(?:[dMyHhms:/., \-]|am/pm|a/p|'[A-Za-z0-9:/., \-]{1,24}'){1,40}"
)
_DATE_FORMAT_SWITCH = (
    rf'\s*\\@\s*(?:"{_DATE_FORMAT_BODY}"|“{_DATE_FORMAT_BODY}”|[dMyHhms:/.,\-]{{1,40}})'
)
_GENERAL_FORMAT_SWITCH = (
    r'\s*\\\*\s*(?:MERGEFORMAT|CHARFORMAT|Arabic|ArabicDash|ROMAN|roman|'
    r'ALPHABETIC|alphabetic|Ordinal|CardText|OrdText|Upper|Lower|Caps|FirstCap)\b'
)
_SAFE_MERGE_FIELD_INSTRUCTION_RE = re.compile(
    r'^\s*MERGEFIELD\s+(?:"([^"]{1,128})"|([A-Za-z][A-Za-z0-9_]{0,127}))'
    rf'(?:{_GENERAL_FORMAT_SWITCH}|{_DATE_FORMAT_SWITCH})*\s*$',
    re.IGNORECASE,
)
_SAFE_PAGINATION_FIELD_INSTRUCTION_RE = re.compile(
    rf'^\s*(?:PAGE|NUMPAGES|SECTION|SECTIONPAGES)(?:{_GENERAL_FORMAT_SWITCH})*\s*$',
    re.IGNORECASE,
)
_SAFE_DATE_FIELD_INSTRUCTION_RE = re.compile(
    rf'^\s*(?:DATE|TIME|CREATEDATE|SAVEDATE|PRINTDATE)'
    rf'(?:{_DATE_FORMAT_SWITCH}|{_GENERAL_FORMAT_SWITCH}|\s*\\(?:h|l|s)\b)*\s*$',
    re.IGNORECASE,
)

_ZIP_READ_ERRORS = (
    zipfile.BadZipFile,
    zipfile.LargeZipFile,
    RuntimeError,
    OSError,
    EOFError,
    NotImplementedError,
    OverflowError,
    UnicodeError,
    ValueError,
    zlib.error,
)

_DOCUMENT_PART_RE = re.compile(
    r"^word/(?:document|header\d+|footer\d+|footnotes|endnotes)\.xml$"
)

_CURRENCY_FIELDS = {
    "seller_closed_amount", "buyer_closed_amount", "seller_adjustment",
    "buyer_adjustment", "listed_com", "owner_com", "tenant_comm",
    "total_receivable", "inland_amt", "agent_amt", "tenant_rental",
    "tenant_deposit", "tenant_utilities_deposit", "tenant_key_deposit",
    "tenant_agent_fee", "tenant_stamping_fee", "tenant_booking_fee",
    "tenant_outstanding",
}
_PERCENT_FIELDS = {
    "seller_pct", "buyer_pct", "listed_pct", "inland_pct", "agent_pct",
    "inland_pct_buyer", "agent_pct_buyer",
}

_FIELD_GROUPS: list[tuple[str, tuple[str, ...]]] = [
    ("Document", ("agreement_id", "id", "document_date", "document_date_short")),
    ("Landlord / owner", (
        "landlord_name", "landlord_type", "landlord", "landlord_ic",
        "l_company", "l_co_no", "landlord_rep_name", "landlord_rep_ic",
        "address", "owner_phone", "email", "bank", "account_no",
    )),
    ("Tenant / buyer", (
        "tenant_name", "tenant_type", "tenant", "tenant_ic",
        "tenant_company", "tenant_co_no", "tenant_rep_name", "tenant_rep_ic",
        "tenant_address", "tenant_phone", "tenant_email", "tenant_bank",
        "tenant_b_no", "pba", "meter",
        "tenant_emergency_name", "tenant_emergency_phone",
        "tenant_emergency_relationship", "tenant_race", "tenant_nationality",
        "tenant_duration_months", "tenant_duration_months_words",
        "tenant_duration_years", "tenant_duration_years_words",
        "tenant_rental", "tenant_deposit", "tenant_utilities_deposit",
        "tenant_key_deposit", "tenant_agent_fee", "tenant_stamping_fee",
        "tenant_job", "tenant_employer", "tenant_booking_fee", "tenant_outstanding",
    )),
    ("Premises", (
        "premises_address", "demised_premises", "demised_type",
        "demised_block_building", "demised_unit_level", "room_no", "carplate", "demised_street",
        "demised_city", "demised_state", "demised_postcode",
    )),
    ("Agreement", (
        "agreement_type", "rent_or_sale", "start_date", "start_date_short",
        "start_date_iso", "end_date", "end_date_short", "end_date_iso",
        "listed", "pbb", "authorised_name", "authorised_ic",
        "authorised_add", "relationship", "year", "month",
    )),
    ("Financials", tuple(sorted(_CURRENCY_FIELDS | _PERCENT_FIELDS)) + (
        "tenant_rental_amount",
        "tenant_deposit_amount",
        "tenant_utilities_deposit_amount",
        "tenant_key_deposit_amount",
        "tenant_booking_fee_amount",
        "tenant_agent_fee_amount",
        "tenant_stamping_fee_amount",
        "tenant_rental_words",
        "tenant_deposit_words",
        "tenant_utilities_deposit_words",
        "tenant_key_deposit_words",
        "tenant_booking_fee_words",
        "tenant_agent_fee_words",
        "tenant_stamping_fee_words",
        "tenant_outstanding_words",
    )),
    ("Alternate owner", (
        "alternate_owner", "alternate_owner_ic", "a_owner_bank",
        "a_owner_bank_ac",
    )),
]

_FIELD_LABEL_OVERRIDES = {
    "agreement_id": "Agreement ID",
    "document_date": "Document date (long)",
    "document_date_short": "Document date (DD/MM/YYYY)",
    "landlord_name": "Landlord display name",
    "tenant_name": "Tenant display name",
    "premises_address": "Premises address",
    "room_no": "Room number",
    "carplate": "Carplate",
    "agreement_type": "Agreement type",
    "l_company": "Landlord company",
    "l_co_no": "Landlord company number",
    "pbb": "PBB",
    "pba": "PBA",
    "tenant_rental_words": "Tenant rental (in words)",
    "tenant_deposit_words": "Tenant deposit (in words)",
    "tenant_utilities_deposit_words": "Tenant utilities deposit (in words)",
    "tenant_key_deposit_words": "Tenant key deposit (in words)",
    "tenant_booking_fee_words": "Tenant booking fee (in words)",
    "tenant_agent_fee_words": "Tenant agent fee (in words)",
    "tenant_stamping_fee_words": "Tenant stamping fee (in words)",
    "tenant_outstanding_words": "Tenant outstanding (in words)",
    "tenant_duration_years_words": "Tenant duration years (in words)",
    "tenant_duration_months_words": "Tenant duration months (in words)",
}

_NATIVE_FIELD_ALIASES = {
    # Premises & room
    "room": "room_no",
    "room_code": "room_no",
    "room_number": "room_no",
    "car_plate": "carplate",
    "car_plate_no": "carplate",
    "carplate_no": "carplate",
    "plate_no": "carplate",
    "vehicle_no": "carplate",
    "premises": "premises_address",
    "property_address": "premises_address",
    "demised_premise": "premises_address",
    "unit": "demised_unit_level",
    "unit_no": "demised_unit_level",
    "unit_level": "demised_unit_level",
    "block": "demised_block_building",
    "building": "demised_block_building",
    "block_building": "demised_block_building",
    "street": "demised_street",
    "city": "demised_city",
    "state": "demised_state",
    "postcode": "demised_postcode",
    "postal_code": "demised_postcode",
    # Dates & duration
    "commencement_date": "start_date",
    "date_of_commencement": "start_date",
    "tenancy_start": "start_date",
    "expiry_date": "end_date",
    "date_of_expiration": "end_date",
    "expiration_date": "end_date",
    "tenancy_end": "end_date",
    "duration_m": "tenant_duration_months",
    "duration_month": "tenant_duration_months",
    "duration_months": "tenant_duration_months",
    "tenure_months": "tenant_duration_months",
    "duration_y": "tenant_duration_years",
    "duration_year": "tenant_duration_years",
    "duration_years": "tenant_duration_years",
    "tenure_years": "tenant_duration_years",
    "today": "document_date",
    "current_date": "document_date",
    "agreement_date": "document_date",
    # Financials (plain amounts without RM prefix for templates with static "RM")
    "rental": "tenant_rental_amount",
    "monthly_rental": "tenant_rental_amount",
    "rent": "tenant_rental_amount",
    "rent_amount": "tenant_rental_amount",
    "deposit": "tenant_deposit_amount",
    "security_deposit": "tenant_deposit_amount",
    "rental_deposit": "tenant_deposit_amount",
    "utilities_deposit": "tenant_utilities_deposit_amount",
    "utility_deposit": "tenant_utilities_deposit_amount",
    "water_deposit": "tenant_utilities_deposit_amount",
    "electricity_deposit": "tenant_utilities_deposit_amount",
    "acess_card_dpt": "tenant_key_deposit_amount",
    "access_card_dpt": "tenant_key_deposit_amount",
    "access_card_deposit": "tenant_key_deposit_amount",
    "key_deposit": "tenant_key_deposit_amount",
    "card_deposit": "tenant_key_deposit_amount",
    "stamping_fee": "tenant_stamping_fee_amount",
    "admin_charges": "tenant_stamping_fee_amount",
    "admin_charge": "tenant_stamping_fee_amount",
    "admin_fee": "tenant_stamping_fee_amount",
    "earnest_deposit": "tenant_booking_fee_amount",
    "booking_fee": "tenant_booking_fee_amount",
    "booking_deposit": "tenant_booking_fee_amount",
    "agent_fee": "tenant_agent_fee_amount",
    "agency_fee": "tenant_agent_fee_amount",
    # Landlord / owner
    "addere": "address",
    "adderess": "address",
    "owner_address": "address",
    "landlord_address": "address",
    "owner": "landlord_name",
    "owner_name": "landlord_name",
    "owner_ic": "landlord_ic",
    "owner_nric": "landlord_ic",
    "landlord_nric": "landlord_ic",
    "landlord_company": "l_company",
    "owner_company": "l_company",
    "company_name": "l_company",
    "landlord_co_no": "l_co_no",
    "owner_co_no": "l_co_no",
    "company_no": "l_co_no",
    "co_no": "l_co_no",
    "landlord_director": "landlord_rep_name",
    "director_name": "landlord_rep_name",
    "owner_rep_name": "landlord_rep_name",
    "landlord_director_ic": "landlord_rep_ic",
    "director_ic": "landlord_rep_ic",
    "owner_rep_ic": "landlord_rep_ic",
    "owner_email": "email",
    "landlord_email": "email",
    "landlord_phone": "owner_phone",
    "owner_bank": "bank",
    "landlord_bank": "bank",
    "owner_account": "account_no",
    "landlord_account": "account_no",
    "bank_account": "account_no",
    # Tenant / buyer
    "tenant__add": "tenant_address",
    "tenant__address": "tenant_address",
    "tenant_add": "tenant_address",
    "tenant_ic2": "tenant_ic",
    "tenant_nric": "tenant_ic",
    "tenant_ic_no": "tenant_ic",
    "tenant_co": "tenant_company",
    "tenant_company_name": "tenant_company",
    "tenant_company_no": "tenant_co_no",
    "tenant_director": "tenant_rep_name",
    "tenant_director_name": "tenant_rep_name",
    "tenant_director_ic": "tenant_rep_ic",
    "tenant_hp": "tenant_phone",
    "tenant_mobile": "tenant_phone",
    "tenant_contact": "tenant_phone",
    "tenant_bank_ac": "tenant_b_no",
    "tenant_account_no": "tenant_b_no",
}


class TemplateValidationError(ValueError):
    """Raised when an upload is not a safe, usable DOCX template."""


def _has_stale_word_settings(root: ElementTree.Element) -> bool:
    return any(
        _xml_name(element.tag)[0] in _WORD_NAMESPACES
        and _xml_name(element.tag)[1] in _STALE_WORD_SETTINGS_ELEMENTS
        for element in root.iter()
    )


def _strip_stale_word_settings(xml: bytes) -> tuple[bytes, bool]:
    """Remove native mail-merge configuration without rewriting the XML.

    Word stores database connection strings and data-source relationship IDs
    inside ``word/settings.xml``. Removing only the relationship leaves a
    dangling ``w:mailMerge`` block that Word attempts to repair, while also
    retaining the hidden connection metadata. Byte-preserving removal avoids
    changing namespace prefixes referenced by ``mc:Ignorable``.
    """
    root = _parse_xml(xml, "word/settings.xml")
    if not _has_stale_word_settings(root):
        return xml, False

    word_prefixes: set[bytes] = set()
    for declaration in _XML_NAMESPACE_DECLARATION_RE.finditer(xml):
        try:
            uri = declaration.group("uri").decode("utf-8")
        except UnicodeDecodeError as exc:
            raise TemplateValidationError(
                "The Word file contains malformed XML in word/settings.xml."
            ) from exc
        if uri in _WORD_NAMESPACES:
            word_prefixes.add(declaration.group("prefix") or b"")

    updated = xml
    for prefix in word_prefixes:
        qualifier = prefix + b":" if prefix else b""
        for local_name in (b"mailMerge", b"attachedTemplate"):
            qualified_name = re.escape(qualifier + local_name)
            pattern = re.compile(
                rb"<" + qualified_name + rb"\b[^>]*(?:/>|>.*?</"
                + qualified_name + rb"\s*>)",
                re.DOTALL,
            )
            updated = pattern.sub(b"", updated)

    cleaned_root = _parse_xml(updated, "word/settings.xml")
    if _has_stale_word_settings(cleaned_root):
        raise TemplateValidationError(
            "The Word file contains native mail-merge settings that could not be safely removed."
        )
    return updated, updated != xml


def _strip_stale_content_type_overrides(xml: bytes) -> tuple[bytes, bool]:
    root = _parse_xml(xml, "[Content_Types].xml")
    changed = False
    for child in list(root):
        namespace, local_name = _xml_name(child.tag)
        if namespace != _CONTENT_TYPES_NAMESPACE or local_name != "Override":
            continue
        raw_part_name = child.get("PartName") or ""
        if not raw_part_name.startswith("/"):
            continue
        try:
            part_name = _normalized_package_path(
                raw_part_name,
                allow_leading_slash=True,
            ).casefold()
        except TemplateValidationError:
            continue
        if part_name in _STALE_WORD_PARTS:
            root.remove(child)
            changed = True
    if not changed:
        return xml, False
    ElementTree.register_namespace("", _CONTENT_TYPES_NAMESPACE)
    return (
        ElementTree.tostring(root, encoding="utf-8", xml_declaration=True),
        True,
    )


def validate_pdf(data: bytes) -> None:
    """Fail closed: this service does not sanitize executable PDF features."""
    raise TemplateValidationError(
        "PDF templates are disabled. Convert the file to a safe .docx before uploading."
    )


def sanitize_docx(data: bytes) -> bytes:
    """Remove stale external Word data-source links before validation/storage.

    Supplied business templates commonly retain mail-merge relationships to a
    former user's local Excel or ODC file.  They are not needed for our merge
    tags and are removed without rewriting Word's document/layout XML.
    """
    if not data or len(data) > MAX_TEMPLATE_BYTES:
        return data
    source = io.BytesIO(data)
    target = io.BytesIO()
    changed = False
    try:
        with zipfile.ZipFile(source) as input_archive, zipfile.ZipFile(target, "w") as output_archive:
            infos = input_archive.infolist()
            if len(infos) > MAX_ARCHIVE_ENTRIES:
                return data
            total_size = 0
            for info in infos:
                _validate_archive_member(info)
                total_size += info.file_size
                if total_size > MAX_UNCOMPRESSED_BYTES:
                    return data
            for info in infos:
                payload = input_archive.read(info)
                normalized = _normalized_package_path(info.filename)
                if normalized.casefold() in _STALE_WORD_PARTS:
                    changed = True
                    continue
                if normalized == "[Content_Types].xml":
                    payload, content_types_changed = _strip_stale_content_type_overrides(payload)
                    changed = changed or content_types_changed
                if normalized == "word/settings.xml":
                    payload, settings_changed = _strip_stale_word_settings(payload)
                    changed = changed or settings_changed
                if info.filename.endswith(".rels"):
                    if len(payload) > MAX_XML_PART_BYTES or b"<!DOCTYPE" in payload.upper() or b"<!ENTITY" in payload.upper():
                        output_archive.writestr(info, payload)
                        continue
                    try:
                        root = ElementTree.fromstring(payload)
                    except ElementTree.ParseError:
                        output_archive.writestr(info, payload)
                        continue
                    removed = False
                    for relationship in list(root):
                        relationship_type = (relationship.get("Type") or "").strip().casefold()
                        if relationship_type.endswith(_REMOVABLE_STALE_RELATIONSHIP_SUFFIXES):
                            root.remove(relationship)
                            removed = True
                    if removed:
                        payload = ElementTree.tostring(root, encoding="utf-8", xml_declaration=True)
                        changed = True
                output_archive.writestr(info, payload)
    except TemplateValidationError:
        raise
    except _ZIP_READ_ERRORS as exc:
        raise TemplateValidationError("This is not a readable Word .docx document.") from exc
    return target.getvalue() if changed else data


def extract_template_pack(data: bytes, *, repairs: list[dict] | None = None) -> tuple[list[tuple[str, str, bytes]], list[dict[str, str]]]:
    """Return safe DOCX/PDF entries from a user-supplied ZIP template pack.

    Word files are structurally repaired before import. Temporary lock files
    and unsupported or unrepairable contents are reported as skipped.
    """
    if not data:
        raise TemplateValidationError("Choose a ZIP template pack to upload.")
    if len(data) > MAX_TEMPLATE_PACK_BYTES:
        raise TemplateValidationError("Template packs must be 35 MB or smaller.")

    accepted: list[tuple[str, str, bytes]] = []
    skipped: list[dict[str, str]] = []
    legacy_count = 0
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            infos = archive.infolist()
            if len(infos) > MAX_TEMPLATE_PACK_ENTRIES:
                raise TemplateValidationError("The template pack contains too many files.")
            total_size = 0
            for info in infos:
                _validate_archive_member(info)
                total_size += info.file_size
                if total_size > MAX_TEMPLATE_PACK_UNCOMPRESSED_BYTES:
                    raise TemplateValidationError("The expanded template pack is too large.")
                if info.is_dir():
                    continue

                leaf = info.filename.replace("\\", "/").rsplit("/", 1)[-1]
                lowered = leaf.casefold()
                if not leaf or leaf.startswith("~$") or lowered in {".ds_store", "thumbs.db"}:
                    skipped.append({"file_name": leaf or info.filename, "reason": "Temporary file"})
                    continue
                if lowered.endswith((".docx", ".doc")):
                    kind = "docx"
                    entry_limit = MAX_TEMPLATE_BYTES
                elif lowered.endswith(".pdf"):
                    skipped.append({
                        "file_name": leaf,
                        "reason": "PDF templates are disabled. Convert the file to a safe .docx before uploading.",
                    })
                    continue
                else:
                    reason = "Legacy .doc files must be saved as .docx" if lowered.endswith(".doc") else "Unsupported file type"
                    skipped.append({"file_name": leaf, "reason": reason})
                    continue

                # Check the ZIP central-directory size before allocating the
                # member. The pack-level cap alone would otherwise permit one
                # 180 MB entry that is guaranteed to be rejected after reading.
                if info.file_size > entry_limit:
                    label = "Word templates" if kind == "docx" else "PDF references"
                    skipped.append({
                        "file_name": leaf,
                        "reason": f"{label} must be {entry_limit // (1024 * 1024)} MB or smaller.",
                    })
                    continue

                entry_data = archive.read(info)
                try:
                    if kind == "docx":
                        if lowered.endswith(".doc"):
                            legacy_count += 1
                            if legacy_count > 3:
                                raise TemplateValidationError("Import up to 3 legacy .doc files per pack; split this pack and retry the remaining files.")
                        from app.template_ingestion import prepare_template
                        entry_data, changes = prepare_template(entry_data, leaf)
                        if changes and repairs is not None:
                            repairs.append({"file_name": leaf, "changes": changes})
                except TemplateValidationError as exc:
                    skipped.append({"file_name": leaf, "reason": str(exc)})
                    continue
                if lowered.endswith(".doc"):
                    leaf += "x"
                accepted.append((leaf, kind, entry_data))
    except TemplateValidationError:
        raise
    except _ZIP_READ_ERRORS as exc:
        raise TemplateValidationError("This is not a readable ZIP template pack.") from exc

    if not accepted:
        detail = "The ZIP does not contain a usable .docx file."
        if skipped:
            # Preserve the actionable validation failures even when the pack
            # has no accepted files. Bound the response for large archives.
            reasons = "; ".join(
                f"{item['file_name'][:160]}: {item['reason']}"
                for item in skipped[:5]
            )
            detail += f" Skipped: {reasons}"
            if len(skipped) > 5:
                detail += f"; and {len(skipped) - 5} more files."
        raise TemplateValidationError(detail)
    return accepted, skipped


def _xml_name(name: str) -> tuple[str, str]:
    """Return an ElementTree tag's namespace and local name."""
    if name.startswith("{") and "}" in name:
        namespace, local_name = name[1:].split("}", 1)
        return namespace, local_name
    return "", name


def _normalized_package_path(name: str, *, allow_leading_slash: bool = False) -> str:
    """Canonicalize an OPC part name and reject ambiguous/unsafe spellings."""
    if not isinstance(name, str) or not name or "\x00" in name or "\\" in name:
        raise TemplateValidationError("The Word file contains an unsafe archive path.")
    decoded = unicodedata.normalize("NFC", unquote(name))
    if allow_leading_slash:
        if not decoded.startswith("/") or decoded.startswith("//"):
            raise TemplateValidationError("The Word file contains an unsafe archive path.")
        decoded = decoded[1:]
    elif decoded.startswith("/"):
        raise TemplateValidationError("The Word file contains an unsafe archive path.")
    parts = decoded.split("/")
    path_parts = parts[:-1] if decoded.endswith("/") else parts
    if (
        not path_parts
        or any(part in {"", ".", ".."} for part in path_parts)
        or any(":" in part for part in path_parts)
    ):
        raise TemplateValidationError("The Word file contains an unsafe archive path.")
    return decoded


def _is_dangerous_part(name: str) -> bool:
    lowered = name.casefold()
    return (
        lowered.startswith(("word/activex/", "word/embeddings/", "customui/"))
        or "/vbaproject" in lowered
        or "/vbadata" in lowered
        or "/afchunk" in lowered
        or "/attachedtemplate" in lowered
        or (lowered.endswith(".bin") and not _is_printer_settings_part(lowered))
        or lowered.endswith(_DANGEROUS_PART_SUFFIXES)
    )


def _is_printer_settings_part(name: str) -> bool:
    return bool(re.fullmatch(r"word/printersettings/printersettings\d+\.bin", name.casefold()))


def _field_label(key: str) -> str:
    if key in _FIELD_LABEL_OVERRIDES:
        return _FIELD_LABEL_OVERRIDES[key]
    return key.replace("_", " ").strip().title()


def merge_field_catalog() -> list[dict[str, str]]:
    """Return the merge fields exposed to the template editor UI."""
    result: list[dict[str, str]] = []
    seen: set[str] = set()
    for group, keys in _FIELD_GROUPS:
        for key in keys:
            if key in seen:
                continue
            seen.add(key)
            if key in _CURRENCY_FIELDS:
                description = "Formatted as Malaysian Ringgit, for example RM 1,250.00."
            elif key in _PERCENT_FIELDS:
                description = "Formatted as a percentage, for example 10%."
            elif key in {
                "tenant_rental_amount",
                "tenant_deposit_amount",
                "tenant_utilities_deposit_amount",
                "tenant_key_deposit_amount",
                "tenant_booking_fee_amount",
                "tenant_agent_fee_amount",
                "tenant_stamping_fee_amount",
            }:
                description = "Amount without an RM prefix, for example 1,250.00."
            elif key.endswith("_words"):
                description = "Spelled out in words, for example One Thousand Five Hundred."
            elif key.endswith("_short"):
                description = "Date formatted as DD/MM/YYYY."
            elif key.endswith("_iso"):
                description = "Date formatted as YYYY-MM-DD."
            else:
                description = "Filled from the selected agreement record."
            result.append({
                "key": key,
                "label": _field_label(key),
                "group": group,
                "description": description,
            })
    return result


KNOWN_MERGE_FIELDS = frozenset(field["key"] for field in merge_field_catalog())


def _validate_archive_member(info: zipfile.ZipInfo) -> None:
    _normalized_package_path(info.filename)
    if info.flag_bits & 0x1:
        raise TemplateValidationError("Password-protected Word files are not supported.")


def _parse_xml(data: bytes, part_name: str) -> ElementTree.Element:
    if len(data) > MAX_XML_PART_BYTES:
        raise TemplateValidationError("An XML part in the Word file is too large.")
    lowered = data.lower()
    if b"<!doctype" in lowered or b"<!entity" in lowered:
        raise TemplateValidationError("Word templates cannot contain XML document type declarations or entities.")
    try:
        return ElementTree.fromstring(data)
    except (ElementTree.ParseError, ValueError) as exc:
        raise TemplateValidationError(f"The Word file contains malformed XML in {part_name}.") from exc


def _parse_content_types(
    data: bytes,
    archive_names: set[str],
) -> tuple[dict[str, str], dict[str, str]]:
    root = _parse_xml(data, "[Content_Types].xml")
    if root.tag != f"{{{_CONTENT_TYPES_NAMESPACE}}}Types":
        raise TemplateValidationError("The Word file has an invalid content-types manifest.")

    defaults: dict[str, str] = {}
    overrides: dict[str, str] = {}
    for child in root:
        namespace, local_name = _xml_name(child.tag)
        if namespace != _CONTENT_TYPES_NAMESPACE or local_name not in {"Default", "Override"}:
            raise TemplateValidationError("The Word file has an invalid content-types manifest.")
        content_type = (child.get("ContentType") or "").strip()
        lowered_type = content_type.casefold()
        if not content_type:
            raise TemplateValidationError("The Word file has an invalid content-types manifest.")
        if any(fragment in lowered_type for fragment in _DANGEROUS_CONTENT_TYPE_FRAGMENTS):
            raise TemplateValidationError("The Word file declares unsafe active or embedded content.")

        if local_name == "Default":
            extension = (child.get("Extension") or "").strip().casefold()
            if not extension or not re.fullmatch(r"[a-z0-9][a-z0-9._-]{0,31}", extension):
                raise TemplateValidationError("The Word file has an invalid content-types manifest.")
            if extension in defaults:
                raise TemplateValidationError("The Word file has duplicate content-type declarations.")
            defaults[extension] = content_type
            continue

        raw_part_name = child.get("PartName") or ""
        if not raw_part_name.startswith("/"):
            raise TemplateValidationError("The Word file has an invalid content-types manifest.")
        part_name = _normalized_package_path(raw_part_name, allow_leading_slash=True)
        part_key = part_name.casefold()
        if part_key in overrides:
            raise TemplateValidationError("The Word file has duplicate content-type declarations.")
        if part_name not in archive_names:
            raise TemplateValidationError("The Word file declares a missing package part.")
        if _is_dangerous_part(part_name):
            raise TemplateValidationError("The Word file declares an unsafe embedded or executable part.")
        overrides[part_key] = content_type

    main_type = overrides.get("word/document.xml")
    if main_type is None or main_type.casefold() not in _DOCX_MAIN_CONTENT_TYPES:
        raise TemplateValidationError("This is not a standard macro-free Word .docx document.")
    return defaults, overrides


def _content_type_for(
    part_name: str,
    defaults: dict[str, str],
    overrides: dict[str, str],
) -> str:
    override = overrides.get(part_name.casefold())
    if override is not None:
        return override
    leaf_name = part_name.rsplit("/", 1)[-1]
    extension = leaf_name.rsplit(".", 1)[-1].casefold() if "." in leaf_name else ""
    return defaults.get(extension, "")


def _is_xml_part(part_name: str, content_type: str) -> bool:
    lowered_name = part_name.casefold()
    lowered_type = content_type.casefold()
    return (
        lowered_name == "[content_types].xml"
        or lowered_name.endswith((".xml", ".rels"))
        or lowered_type.endswith("+xml")
        or lowered_type in {"application/xml", "text/xml"}
    )


def _relationship_source_directory(relationship_part: str) -> str:
    if relationship_part == "_rels/.rels":
        return ""
    marker = "/_rels/"
    if marker not in relationship_part or not relationship_part.endswith(".rels"):
        raise TemplateValidationError("The Word file contains an invalid relationships part.")
    prefix, relationship_name = relationship_part.rsplit(marker, 1)
    source_name = relationship_name[:-5]
    if not source_name:
        raise TemplateValidationError("The Word file contains an invalid relationships part.")
    return posixpath.dirname(posixpath.join(prefix, source_name))


def _validate_relationships(
    root: ElementTree.Element,
    relationship_part: str,
    archive_names: set[str],
) -> None:
    namespace, local_name = _xml_name(root.tag)
    if namespace not in _RELATIONSHIP_NAMESPACES or local_name != "Relationships":
        raise TemplateValidationError("The Word file contains an invalid relationships part.")

    source_directory = _relationship_source_directory(relationship_part)
    relationship_ids: set[str] = set()
    for relationship in root:
        child_namespace, child_name = _xml_name(relationship.tag)
        if child_namespace != namespace or child_name != "Relationship":
            raise TemplateValidationError("The Word file contains an invalid relationships part.")
        relationship_id = (relationship.get("Id") or "").strip()
        relationship_type = (relationship.get("Type") or "").strip()
        target = (relationship.get("Target") or "").strip()
        target_mode = (relationship.get("TargetMode") or "").strip().casefold()
        if not relationship_id or not relationship_type or not target:
            raise TemplateValidationError("The Word file contains an invalid relationship.")
        if relationship_id in relationship_ids:
            raise TemplateValidationError("The Word file contains duplicate relationship identifiers.")
        relationship_ids.add(relationship_id)

        lowered_type = relationship_type.casefold()
        if lowered_type.endswith(_DANGEROUS_RELATIONSHIP_TYPE_FRAGMENTS):
            raise TemplateValidationError("The Word file contains an unsafe active-content relationship.")
        decoded_target = unicodedata.normalize("NFC", unquote(target))
        parsed_target = urlsplit(decoded_target)
        if (
            target_mode == "external"
            or target_mode not in {"", "internal"}
            or parsed_target.scheme
            or parsed_target.netloc
            or decoded_target.startswith("//")
            or "\\" in decoded_target
        ):
            raise TemplateValidationError("External links and relationships are not allowed in Word templates.")
        if parsed_target.query:
            raise TemplateValidationError("The Word file contains an invalid internal relationship.")
        if not parsed_target.path and parsed_target.fragment:
            continue

        target_path = parsed_target.path.lstrip("/")
        resolved = posixpath.normpath(posixpath.join(source_directory, target_path))
        if resolved in {"", ".", ".."} or resolved.startswith("../"):
            raise TemplateValidationError("The Word file contains an unsafe internal relationship.")
        resolved = _normalized_package_path(resolved)
        if _is_dangerous_part(resolved):
            raise TemplateValidationError("The Word file contains an unsafe embedded relationship.")
        if resolved not in archive_names:
            raise TemplateValidationError("The Word file contains a relationship to a missing package part.")


def _read_and_verify_member(archive: zipfile.ZipFile, info: zipfile.ZipInfo) -> bytes:
    """Read a member fully so ZIP size and CRC validation cannot be skipped."""
    payload = archive.read(info)
    if len(payload) != info.file_size:
        raise TemplateValidationError("The Word file contains a damaged archive member.")
    return payload


def validate_docx(data: bytes, *, _check_fields: bool = True) -> None:
    """Validate a macro-free DOCX, including every archive member and XML part."""
    if not data:
        raise TemplateValidationError("Choose a Word .docx file to upload.")
    if len(data) > MAX_TEMPLATE_BYTES:
        raise TemplateValidationError("Word templates must be 15 MB or smaller.")
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            infos = archive.infolist()
            if len(infos) > MAX_ARCHIVE_ENTRIES:
                raise TemplateValidationError("The Word file contains too many embedded files.")
            archive_names: set[str] = set()
            info_by_name: dict[str, zipfile.ZipInfo] = {}
            seen_names: set[str] = set()
            for info in infos:
                _validate_archive_member(info)
                normalized = _normalized_package_path(info.filename)
                if normalized.casefold() in _STALE_WORD_PARTS:
                    raise TemplateValidationError(
                        "The Word file contains stale native mail-merge recipient data."
                    )
                if _is_dangerous_part(normalized):
                    raise TemplateValidationError(
                        "The Word file contains an unsafe embedded or executable part."
                    )
                if _is_printer_settings_part(normalized) and info.file_size > MAX_PRINTER_SETTINGS_BYTES:
                    raise TemplateValidationError("The Word file contains oversized printer settings.")
                name_key = normalized.casefold()
                if name_key in seen_names:
                    raise TemplateValidationError("The Word file contains duplicate archive paths.")
                seen_names.add(name_key)
                archive_names.add(normalized)
                info_by_name[normalized] = info

            if "[Content_Types].xml" not in archive_names or "word/document.xml" not in archive_names:
                raise TemplateValidationError("This is not a valid Word .docx document.")
            total_size = 0
            for info in infos:
                total_size += info.file_size
                if total_size > MAX_UNCOMPRESSED_BYTES:
                    raise TemplateValidationError("The expanded Word file is too large.")

            content_types_data = _read_and_verify_member(
                archive, info_by_name["[Content_Types].xml"]
            )
            defaults, overrides = _parse_content_types(content_types_data, archive_names)

            placeholder_count = 0
            placeholder_keys: set[str] = set()
            verified_size = 0
            for normalized, info in info_by_name.items():
                payload = _read_and_verify_member(archive, info)
                verified_size += len(payload)
                if verified_size > MAX_UNCOMPRESSED_BYTES:
                    raise TemplateValidationError("The expanded Word file is too large.")
                content_type = _content_type_for(normalized, defaults, overrides)
                if (
                    _is_printer_settings_part(normalized)
                    and content_type.casefold() != _PRINTER_SETTINGS_CONTENT_TYPE
                ):
                    raise TemplateValidationError("The Word file has invalid printer-settings metadata.")
                if _is_xml_part(normalized, content_type):
                    root = _parse_xml(payload, normalized)
                    if normalized.casefold().endswith(".rels"):
                        _validate_relationships(root, normalized, archive_names)
                    elif normalized == "word/document.xml":
                        namespace, local_name = _xml_name(root.tag)
                        if namespace not in _WORD_NAMESPACES or local_name != "document":
                            raise TemplateValidationError("The Word file has an invalid main document part.")
                    elif normalized == "word/settings.xml" and _has_stale_word_settings(root):
                        raise TemplateValidationError(
                            "The Word file contains stale native mail-merge settings."
                        )
                    if normalized.startswith("word/") and _check_fields:
                        _validate_safe_word_fields(
                            root,
                            payload,
                            normalized,
                            allow_merge_fields=bool(_DOCUMENT_PART_RE.match(normalized)),
                        )
                if _DOCUMENT_PART_RE.match(normalized):
                    placeholder_count += _placeholder_occurrence_count(payload)
                    if placeholder_count > MAX_PLACEHOLDER_OCCURRENCES:
                        raise TemplateValidationError("The Word template contains too many merge fields.")
                    placeholder_keys.update(_placeholder_keys_from_xml(payload))
                    placeholder_keys.update(_native_placeholder_keys_from_xml(payload))
                    if len(placeholder_keys) > MAX_UNIQUE_PLACEHOLDERS:
                        raise TemplateValidationError("The Word template contains too many unique merge fields.")
    except TemplateValidationError:
        raise
    except (KeyError, *_ZIP_READ_ERRORS) as exc:
        raise TemplateValidationError("This is not a readable Word .docx document.") from exc


def _decode_xml_text(value: bytes) -> str:
    return unescape(value.decode("utf-8"))


def _encode_xml_text(value: str) -> bytes:
    return escape(value, quote=False).encode("utf-8")


def _native_merge_key(instruction: str) -> str | None:
    match = _SAFE_MERGE_FIELD_INSTRUCTION_RE.fullmatch(unescape(instruction))
    if not match:
        return None
    raw = (match.group(1) or match.group(2) or "").strip()
    normalized = re.sub(r"_+", "_", raw.replace(" ", "_").strip("_ ")).casefold()
    normalized = _NATIVE_FIELD_ALIASES.get(raw.casefold(), _NATIVE_FIELD_ALIASES.get(normalized, normalized))
    if not re.fullmatch(r"[a-z][a-z0-9_]{0,63}", normalized):
        return None
    return normalized


def _is_safe_word_field_instruction(instruction: str) -> bool:
    """Allow strictly parsed merge fields, local date/time fields, and pagination counters."""
    return (
        _native_merge_key(instruction) is not None
        or bool(_SAFE_PAGINATION_FIELD_INSTRUCTION_RE.fullmatch(instruction))
        or bool(_SAFE_DATE_FIELD_INSTRUCTION_RE.fullmatch(instruction))
    )


def _word_attribute(element: ElementTree.Element, local_name: str) -> str | None:
    for name, value in element.attrib.items():
        _, attribute_name = _xml_name(name)
        if attribute_name == local_name:
            return value
    return None


def _validate_safe_word_fields(
    root: ElementTree.Element,
    xml: bytes,
    part_name: str,
    *,
    allow_merge_fields: bool,
) -> None:
    """Reject fields except safely parsed merge fields, date/time fields, and local page counters."""
    field_names = {"fldSimple", "fldChar", "instrText"}
    all_field_ids = {
        id(element)
        for element in root.iter()
        if _xml_name(element.tag)[0] in _WORD_NAMESPACES
        and _xml_name(element.tag)[1] in field_names
    }
    if not all_field_ids:
        return
    semantic_simple_count = sum(
        1 for element in root.iter()
        if _xml_name(element.tag)[0] in _WORD_NAMESPACES
        and _xml_name(element.tag)[1] == "fldSimple"
    )
    semantic_instruction_count = sum(
        1 for element in root.iter()
        if _xml_name(element.tag)[0] in _WORD_NAMESPACES
        and _xml_name(element.tag)[1] == "instrText"
    )
    semantic_control_count = sum(
        1 for element in root.iter()
        if _xml_name(element.tag)[0] in _WORD_NAMESPACES
        and _xml_name(element.tag)[1] == "fldChar"
    )
    if (
        semantic_simple_count != len(list(_SIMPLE_FIELD_RE.finditer(xml)))
        or semantic_instruction_count != len(list(_INSTR_TEXT_RE.finditer(xml)))
        or semantic_control_count != len(list(_FIELD_CHAR_TAG_RE.finditer(xml)))
    ):
        raise TemplateValidationError("The Word file uses an unsupported field encoding.")
    if not allow_merge_fields:
        raise TemplateValidationError(
            f"The Word file contains fields in an unsupported part: {part_name}."
        )

    processed_ids: set[int] = set()
    state = "outside"
    instruction_parts: list[str] = []

    # Validate the whole story part in document order. Some genuine legacy
    # Word mail merges begin a field in one text-box paragraph and end it in
    # the next. The instruction is still constrained to a strictly parsed
    # MERGEFIELD and cannot cross a package part.
    for element in root.iter():
        namespace, local_name = _xml_name(element.tag)
        if namespace not in _WORD_NAMESPACES or local_name not in field_names:
            continue
        processed_ids.add(id(element))

        if local_name == "fldSimple":
            nested_fields = [
                descendant
                for descendant in element.iter()
                if descendant is not element
                and _xml_name(descendant.tag)[0] in _WORD_NAMESPACES
                and _xml_name(descendant.tag)[1] in field_names
            ]
            if nested_fields:
                raise TemplateValidationError("Nested Word fields are not supported in templates.")
            if state != "outside" or not _is_safe_word_field_instruction(
                _word_attribute(element, "instr") or ""
            ):
                raise TemplateValidationError(
                    "Only standalone merge fields, date/time fields, and page counters are allowed in Word templates."
                )
            continue

        if local_name == "instrText":
            if state != "instruction":
                raise TemplateValidationError("The Word file contains an unsafe field instruction.")
            instruction_parts.append(element.text or "")
            continue

        value = (_word_attribute(element, "fldCharType") or "").casefold()
        if value == "begin":
            if state != "outside":
                raise TemplateValidationError("Nested Word fields are not supported in templates.")
            state = "instruction"
            instruction_parts = []
        elif value == "separate":
            if state != "instruction" or not _is_safe_word_field_instruction(
                "".join(instruction_parts)
            ):
                raise TemplateValidationError(
                    "Only standalone merge fields, date/time fields, and page counters are allowed in Word templates."
                )
            state = "result"
        elif value == "end":
            if state == "instruction" and not _is_safe_word_field_instruction(
                "".join(instruction_parts)
            ):
                raise TemplateValidationError(
                    "Only standalone merge fields, date/time fields, and page counters are allowed in Word templates."
                )
            if state not in {"instruction", "result"}:
                raise TemplateValidationError("The Word file contains malformed field controls.")
            state = "outside"
            instruction_parts = []
        else:
            raise TemplateValidationError("The Word file contains malformed field controls.")

    if state != "outside":
        raise TemplateValidationError("The Word file contains an incomplete field instruction.")

    if processed_ids != all_field_ids:
        raise TemplateValidationError("The Word file contains a field outside a supported paragraph.")


def _native_placeholder_keys_from_xml(xml: bytes) -> set[str]:
    return set(_native_placeholder_occurrences_from_xml(xml))


def _native_placeholder_occurrences_from_xml(xml: bytes) -> list[str]:
    found: list[str] = []
    # Complex legacy fields can span adjacent paragraphs, so collect their
    # instruction runs across the complete story part. Validation has already
    # guaranteed that every instruction is a standalone safe MERGEFIELD.
    instruction = "".join(
        _decode_xml_text(node.group("content") or b"")
        for node in _INSTR_TEXT_RE.finditer(xml)
    )
    for match in _MERGE_FIELD_INSTRUCTION_RE.finditer(instruction):
        key = _native_merge_key(match.group(0))
        if key:
            found.append(key)
    for simple in _SIMPLE_FIELD_RE.finditer(xml):
        attribute = _SIMPLE_FIELD_INSTRUCTION_RE.search(simple.group("attrs"))
        if not attribute:
            continue
        key = _native_merge_key(_decode_xml_text(attribute.group("instruction")))
        if key:
            found.append(key)
    return found


def _outer_paragraph_spans(xml: bytes) -> Iterable[tuple[int, int]]:
    """Yield non-overlapping, structurally matched outer Word paragraphs.

    A drawing text box can contain ``w:p`` elements inside the surrounding
    document paragraph. A non-greedy paragraph regex stops at the first nested
    closing tag and can therefore produce malformed XML during replacement.
    Tracking tag depth preserves the complete outer paragraph while still
    giving callers stable, non-overlapping byte spans.
    """
    depth = 0
    start = 0
    for match in _PARAGRAPH_TAG_RE.finditer(xml):
        tag = match.group(0)
        if tag.startswith(b"</"):
            if depth == 0:
                continue
            depth -= 1
            if depth == 0:
                yield start, match.end()
        elif not tag.rstrip().endswith(b"/>"):
            if depth == 0:
                start = match.start()
            depth += 1


def _outer_run_spans(xml: bytes) -> Iterable[tuple[int, int]]:
    """Yield structurally matched outer run spans, including drawing runs."""
    depth = 0
    start = 0
    for match in _RUN_TAG_RE.finditer(xml):
        tag = match.group(0)
        if tag.startswith(b"</"):
            if depth == 0:
                continue
            depth -= 1
            if depth == 0:
                yield start, match.end()
        elif not tag.rstrip().endswith(b"/>"):
            if depth == 0:
                start = match.start()
            depth += 1


def _leaf_run_spans(xml: bytes) -> Iterable[tuple[int, int]]:
    """Yield innermost run spans in source order.

    Word drawing runs may contain text-box runs, and some legacy merge fields
    begin in one text-box paragraph and end in another. Processing leaf runs
    keeps that sequence intact without treating the enclosing drawing as a
    field run itself.
    """
    stack: list[tuple[int, bool]] = []
    found: list[tuple[int, int]] = []
    for match in _RUN_TAG_RE.finditer(xml):
        tag = match.group(0)
        if tag.startswith(b"</"):
            if not stack:
                continue
            start, has_child = stack.pop()
            if not has_child:
                found.append((start, match.end()))
        elif not tag.rstrip().endswith(b"/>"):
            if stack:
                parent_start, _ = stack[-1]
                stack[-1] = (parent_start, True)
            stack.append((match.start(), False))
    yield from sorted(found)


def _transform_paragraphs(xml: bytes, transform: Any) -> bytes:
    """Apply a byte-preserving transform to nested Word paragraphs safely."""
    result = bytearray()
    cursor = 0
    for start, end in _outer_paragraph_spans(xml):
        paragraph = xml[start:end]
        opening_end = paragraph.find(b">") + 1
        closing_start = paragraph.rfind(b"</w:p>")
        if opening_end > 0 and closing_start >= opening_end:
            paragraph = (
                paragraph[:opening_end]
                + _transform_paragraphs(paragraph[opening_end:closing_start], transform)
                + paragraph[closing_start:]
            )
        result.extend(xml[cursor:start])
        result.extend(transform(paragraph))
        cursor = end
    result.extend(xml[cursor:])
    return bytes(result)


def _paragraphs_depth_first(xml: bytes) -> Iterable[bytes]:
    """Yield nested paragraphs before their containing drawing paragraph."""
    for start, end in _outer_paragraph_spans(xml):
        paragraph = xml[start:end]
        opening_end = paragraph.find(b">") + 1
        closing_start = paragraph.rfind(b"</w:p>")
        if opening_end > 0 and closing_start >= opening_end:
            yield from _paragraphs_depth_first(paragraph[opening_end:closing_start])
        yield paragraph


def _text_groups(xml: bytes) -> Iterable[list[re.Match[bytes]]]:
    """Yield Word text nodes grouped by paragraph.

    A group boundary matters because a merge tag must never consume text from
    the next paragraph.  Word commonly splits a typed tag across several runs,
    and this grouping deliberately supports that case.
    """
    for start, end in _outer_paragraph_spans(xml):
        nodes = list(_TEXT_RE.finditer(xml[start:end]))
        if nodes:
            yield nodes


def _placeholder_occurrence_count(xml: bytes) -> int:
    count = 0
    for nodes in _text_groups(xml):
        text = "".join(_decode_xml_text(node.group("content")) for node in nodes)
        count += sum(1 for _ in _PLACEHOLDER_RE.finditer(text))
    return count + len(_native_placeholder_occurrences_from_xml(xml))


def _placeholder_keys_from_xml(xml: bytes) -> set[str]:
    found: set[str] = set()
    for nodes in _text_groups(xml):
        text = "".join(_decode_xml_text(node.group("content")) for node in nodes)
        found.update(match.group(1) for match in _PLACEHOLDER_RE.finditer(text))
    return found


def extract_placeholders(data: bytes) -> list[str]:
    try:
        validate_docx(data)
        placeholders: set[str] = set()
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            for info in archive.infolist():
                normalized = _normalized_package_path(info.filename)
                if _DOCUMENT_PART_RE.match(normalized):
                    xml = archive.read(info)
                    placeholders.update(_placeholder_keys_from_xml(xml))
                    placeholders.update(_native_placeholder_keys_from_xml(xml))
        return sorted(placeholders)
    except TemplateValidationError:
        raise
    except (KeyError, *_ZIP_READ_ERRORS) as exc:
        raise TemplateValidationError("This is not a readable Word .docx document.") from exc


def custom_placeholders(placeholders: Iterable[str]) -> list[str]:
    return sorted(set(placeholders) - KNOWN_MERGE_FIELDS - set(_NATIVE_FIELD_ALIASES))


def _locate_text_node(lengths: list[int], position: int) -> tuple[int, int]:
    cursor = 0
    for index, length in enumerate(lengths):
        if position < cursor + length:
            return index, position - cursor
        cursor += length
    raise IndexError("Text position is outside the Word paragraph")


def _replace_group(
    paragraph: bytes,
    nodes: list[re.Match[bytes]],
    values: dict[str, str],
) -> bytes:
    texts = [_decode_xml_text(node.group("content")) for node in nodes]
    combined = "".join(texts)
    matches = list(_PLACEHOLDER_RE.finditer(combined))
    if not matches:
        return paragraph

    lengths = [len(text) for text in texts]
    # Work from right to left so offsets calculated from the original text stay
    # valid even when a replacement has a different length from its merge tag.
    for match in reversed(matches):
        key = match.group(1)
        raw_replacement = values.get(key, "")
        replacement = raw_replacement if isinstance(raw_replacement, str) else str(raw_replacement)
        start_index, start_offset = _locate_text_node(lengths, match.start())
        end_index, end_offset = _locate_text_node(lengths, match.end() - 1)
        if start_index == end_index:
            texts[start_index] = (
                texts[start_index][:start_offset]
                + replacement
                + texts[start_index][end_offset + 1:]
            )
        else:
            texts[start_index] = texts[start_index][:start_offset] + replacement
            for index in range(start_index + 1, end_index):
                texts[index] = ""
            texts[end_index] = texts[end_index][end_offset + 1:]

    # Node spans are relative to the paragraph bytes, so replace in reverse.
    updated = paragraph
    for node, text_value in reversed(list(zip(nodes, texts))):
        start, end = node.span("content")
        updated = updated[:start] + _encode_xml_text(text_value) + updated[end:]
    return updated


def _replace_text_nodes(xml: bytes, replacement: str) -> tuple[bytes, bool]:
    nodes = list(_TEXT_RE.finditer(xml))
    if not nodes:
        return xml, False
    updated = xml
    for index, node in reversed(list(enumerate(nodes))):
        start, end = node.span("content")
        text_value = replacement if index == 0 else ""
        updated = updated[:start] + _encode_xml_text(text_value) + updated[end:]
    return updated, True


def _instruction_run_to_text(run: bytes, replacement: str) -> tuple[bytes, bool]:
    instruction = _INSTR_TEXT_RE.search(run)
    if not instruction:
        return run, False
    text_node = b'<w:t xml:space="preserve">' + _encode_xml_text(replacement) + b"</w:t>"
    return run[:instruction.start()] + text_node + run[instruction.end():], True


def _replace_simple_native_fields(paragraph: bytes, values: dict[str, str]) -> bytes:
    def replace(match: re.Match[bytes]) -> bytes:
        attribute = _SIMPLE_FIELD_INSTRUCTION_RE.search(match.group("attrs"))
        if not attribute:
            return match.group(0)
        key = _native_merge_key(_decode_xml_text(attribute.group("instruction")))
        if not key:
            return match.group(0)
        raw_value = values.get(key, "")
        replacement = raw_value if isinstance(raw_value, str) else str(raw_value)
        body, replaced = _replace_text_nodes(match.group("body") or b"", replacement)
        # Flatten the field in generated copies so Word cannot reconnect it to
        # a former user's mail-merge source when fields are updated.
        return body if replaced else match.group(0)

    return _SIMPLE_FIELD_RE.sub(replace, paragraph)


def _replace_complex_native_fields(paragraph: bytes, values: dict[str, str]) -> bytes:
    run_spans = list(_leaf_run_spans(paragraph))
    if not run_spans:
        return paragraph
    runs = [paragraph[start:end] for start, end in run_spans]
    state = "outside"
    instruction_parts: list[str] = []
    control_indices: list[int] = []
    result_indices: list[int] = []

    for index, run in enumerate(runs):
        field_char = _FIELD_CHAR_TYPE_RE.search(run)
        field_type = field_char.group(1).decode("ascii") if field_char else None
        if state == "outside":
            if field_type == "begin":
                state = "instruction"
                instruction_parts = []
                control_indices = [index]
                result_indices = []
            continue

        if state == "instruction":
            control_indices.append(index)
            instruction_parts.extend(
                _decode_xml_text(node.group("content") or b"")
                for node in _INSTR_TEXT_RE.finditer(run)
            )
            if field_type == "separate":
                state = "result"
            elif field_type == "end":
                key = _native_merge_key("".join(instruction_parts))
                if key:
                    raw_value = values.get(key, "")
                    replacement = raw_value if isinstance(raw_value, str) else str(raw_value)
                    result_index = next(
                        (item for item in control_indices if _INSTR_TEXT_RE.search(runs[item])),
                        None,
                    )
                    if result_index is not None:
                        runs[result_index], replaced = _instruction_run_to_text(
                            runs[result_index], replacement
                        )
                        if replaced:
                            for control_index in control_indices:
                                if control_index != result_index:
                                    runs[control_index] = b""
                state = "outside"
                instruction_parts = []
                control_indices = []
            continue

        if field_type == "end":
            key = _native_merge_key("".join(instruction_parts))
            if key and result_indices:
                raw_value = values.get(key, "")
                replacement = raw_value if isinstance(raw_value, str) else str(raw_value)
                replaced = False
                for result_index in result_indices:
                    if replaced:
                        runs[result_index], _ = _replace_text_nodes(runs[result_index], "")
                    else:
                        runs[result_index], replaced = _replace_text_nodes(
                            runs[result_index], replacement
                        )
                if replaced:
                    for control_index in control_indices:
                        runs[control_index] = b""
                    runs[index] = b""
            state = "outside"
            instruction_parts = []
            control_indices = []
            result_indices = []
        else:
            result_indices.append(index)

    output = bytearray()
    cursor = 0
    for (start, end), run in zip(run_spans, runs):
        output.extend(paragraph[cursor:start])
        output.extend(run)
        cursor = end
    output.extend(paragraph[cursor:])
    return bytes(output)


def _mask_native_xml(xml: bytes) -> bytes:
    """Flatten native Word MERGEFIELD blocks into visible ``{{field}}`` tags."""
    def transform(paragraph: bytes) -> bytes:
        keys = _native_placeholder_keys_from_xml(paragraph)
        if keys:
            values = {key: "{{" + key + "}}" for key in keys}
            paragraph = _replace_simple_native_fields(paragraph, values)
            paragraph = _replace_complex_native_fields(paragraph, values)
        return paragraph

    masked = _transform_paragraphs(xml, transform)
    # A few legacy Word files allow one field result to span paragraph
    # boundaries. Process any such remaining complex field across all leaf
    # runs in the story part after the paragraph-local pass.
    remaining_keys = _native_placeholder_keys_from_xml(masked)
    if remaining_keys:
        masked = _replace_complex_native_fields(
            masked, {key: "{{" + key + "}}" for key in remaining_keys}
        )
    if _native_placeholder_keys_from_xml(masked):
        raise TemplateValidationError(
            "The Word template contains a merge field that could not be safely flattened."
        )
    return masked


def mask_native_merge_fields(data: bytes) -> bytes:
    """Return a safe template copy with cached Word field results anonymized.

    The original layout and run formatting are retained, but native mail-merge
    instructions and their cached sample values become ordinary ``{{field}}``
    tags. Stale external mail-merge data-source links are removed first.
    """
    sanitized = sanitize_docx(data)
    validate_docx(sanitized)
    target = io.BytesIO()
    try:
        with zipfile.ZipFile(io.BytesIO(sanitized)) as input_archive, zipfile.ZipFile(target, "w") as output_archive:
            for info in input_archive.infolist():
                part = input_archive.read(info)
                normalized = _normalized_package_path(info.filename)
                if _DOCUMENT_PART_RE.match(normalized):
                    part = _mask_native_xml(part)
                output_archive.writestr(info, part)
    except TemplateValidationError:
        raise
    except (KeyError, *_ZIP_READ_ERRORS) as exc:
        raise TemplateValidationError("This is not a readable Word .docx document.") from exc
    masked = target.getvalue()
    validate_docx(masked)
    return masked


def _replace_xml(xml: bytes, values: dict[str, str]) -> bytes:
    def transform(paragraph: bytes) -> bytes:
        paragraph = _replace_simple_native_fields(paragraph, values)
        paragraph = _replace_complex_native_fields(paragraph, values)
        nodes = list(_TEXT_RE.finditer(paragraph))
        return _replace_group(paragraph, nodes, values)

    replaced = _transform_paragraphs(xml, transform)
    return _replace_complex_native_fields(replaced, values)


def _escaped_xml_utf8_size(value: str, limit: int) -> int:
    """Measure escaped text without materializing a potentially amplified copy."""
    size = 0
    for character in value:
        if character == "&":
            size += 5
        elif character in {"<", ">"}:
            size += 4
        else:
            codepoint = ord(character)
            if codepoint < 0x80:
                size += 1
            elif codepoint < 0x800:
                size += 2
            elif codepoint < 0x10000:
                size += 3
            else:
                size += 4
        if size > limit:
            raise TemplateValidationError("The generated Word document would be too large.")
    return size


def _validate_merge_values(values: dict[str, str]) -> None:
    total_chars = 0
    for key, raw_value in values.items():
        replacement = raw_value if isinstance(raw_value, str) else str(raw_value)
        if len(replacement) > MAX_MERGE_VALUE_CHARS:
            raise TemplateValidationError(f"Merge value is too long: {key}")
        total_chars += len(replacement)
        if total_chars > MAX_TOTAL_MERGE_VALUE_CHARS:
            raise TemplateValidationError("The agreement contains too much text to generate a document.")


def _estimate_rendered_uncompressed_size(data: bytes, values: dict[str, str]) -> int:
    """Return a conservative upper bound before allocating replacement XML."""
    replacement_sizes: dict[str, int] = {}
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            estimated_size = sum(info.file_size for info in archive.infolist())
            if estimated_size > MAX_RENDERED_UNCOMPRESSED_BYTES:
                raise TemplateValidationError("The generated Word document would be too large.")
            occurrence_count = 0
            for info in archive.infolist():
                normalized = _normalized_package_path(info.filename)
                if not _DOCUMENT_PART_RE.match(normalized):
                    continue
                xml = archive.read(info)
                for nodes in _text_groups(xml):
                    text = "".join(_decode_xml_text(node.group("content")) for node in nodes)
                    for match in _PLACEHOLDER_RE.finditer(text):
                        occurrence_count += 1
                        if occurrence_count > MAX_PLACEHOLDER_OCCURRENCES:
                            raise TemplateValidationError("The Word template contains too many merge fields.")
                        key = match.group(1)
                        if key not in replacement_sizes:
                            raw_value = values.get(key, "")
                            replacement = raw_value if isinstance(raw_value, str) else str(raw_value)
                            replacement_sizes[key] = _escaped_xml_utf8_size(
                                replacement,
                                MAX_RENDERED_UNCOMPRESSED_BYTES,
                            )
                        # Do not subtract the merge-tag bytes: this remains an upper bound
                        # even when a tag is split across several formatted runs.
                        estimated_size += replacement_sizes[key]
                        if estimated_size > MAX_RENDERED_UNCOMPRESSED_BYTES:
                            raise TemplateValidationError("The generated Word document would be too large.")
                for key in _native_placeholder_occurrences_from_xml(xml):
                    occurrence_count += 1
                    if occurrence_count > MAX_PLACEHOLDER_OCCURRENCES:
                        raise TemplateValidationError("The Word template contains too many merge fields.")
                    if key not in replacement_sizes:
                        raw_value = values.get(key, "")
                        replacement = raw_value if isinstance(raw_value, str) else str(raw_value)
                        replacement_sizes[key] = _escaped_xml_utf8_size(
                            replacement,
                            MAX_RENDERED_UNCOMPRESSED_BYTES,
                        )
                    estimated_size += replacement_sizes[key]
                    if estimated_size > MAX_RENDERED_UNCOMPRESSED_BYTES:
                        raise TemplateValidationError("The generated Word document would be too large.")
            return estimated_size
    except TemplateValidationError:
        raise
    except (KeyError, *_ZIP_READ_ERRORS) as exc:
        raise TemplateValidationError("This is not a readable Word .docx document.") from exc


def render_docx(data: bytes, values: dict[str, str]) -> bytes:
    """Fill merge tags and return a new DOCX while preserving archive parts."""
    try:
        validate_docx(data)
        _validate_merge_values(values)
        _estimate_rendered_uncompressed_size(data, values)
        source = io.BytesIO(data)
        target = io.BytesIO()
        rendered_uncompressed_size = 0
        with zipfile.ZipFile(source) as input_archive, zipfile.ZipFile(target, "w") as output_archive:
            for info in input_archive.infolist():
                normalized = _normalized_package_path(info.filename)
                part = input_archive.read(info)
                if _DOCUMENT_PART_RE.match(normalized):
                    part = _replace_xml(part, values)
                    _parse_xml(part, normalized)
                rendered_uncompressed_size += len(part)
                if rendered_uncompressed_size > MAX_RENDERED_UNCOMPRESSED_BYTES:
                    raise TemplateValidationError("The generated Word document would be too large.")
                output_archive.writestr(info, part)
                if target.tell() > MAX_RENDERED_DOCX_BYTES:
                    raise TemplateValidationError("The generated Word document would be too large.")
        rendered = target.getvalue()
        if len(rendered) > MAX_RENDERED_DOCX_BYTES:
            raise TemplateValidationError("The generated Word document would be too large.")
        return rendered
    except TemplateValidationError:
        raise
    except (KeyError, *_ZIP_READ_ERRORS) as exc:
        raise TemplateValidationError("This is not a readable Word .docx document.") from exc


def _plain_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, Decimal):
        return format(value, "f")
    if isinstance(value, (date, datetime)):
        return value.strftime("%-d %B %Y")
    rendered = str(value)
    if len(rendered) > MAX_MERGE_VALUE_CHARS:
        raise TemplateValidationError("An agreement value is too long to merge safely.")
    return re.sub(r"\s+", " ", rendered).strip()


_ONES = (
    "Zero", "One", "Two", "Three", "Four", "Five", "Six", "Seven", "Eight", "Nine",
    "Ten", "Eleven", "Twelve", "Thirteen", "Fourteen", "Fifteen", "Sixteen",
    "Seventeen", "Eighteen", "Nineteen",
)
_TENS = (
    "", "", "Twenty", "Thirty", "Forty", "Fifty", "Sixty", "Seventy", "Eighty", "Ninety",
)
_SCALES = (
    (1_000_000_000_000, "Trillion"),
    (1_000_000_000, "Billion"),
    (1_000_000, "Million"),
    (1_000, "Thousand"),
)


def _under_thousand_to_words(number: int) -> str:
    parts: list[str] = []
    hundreds, remainder = divmod(number, 100)
    if hundreds:
        parts.append(f"{_ONES[hundreds]} Hundred")
    if remainder:
        if hundreds:
            parts.append("And")
        if remainder < 20:
            parts.append(_ONES[remainder])
        else:
            tens, ones = divmod(remainder, 10)
            parts.append(_TENS[tens] if not ones else f"{_TENS[tens]} {_ONES[ones]}")
    return " ".join(parts)


def _int_to_words(number: int) -> str:
    if number == 0:
        return "Zero"
    if number < 0:
        return f"Minus {_int_to_words(-number)}"
    parts: list[str] = []
    remainder = number
    for scale_value, scale_name in _SCALES:
        chunk, remainder = divmod(remainder, scale_value)
        if chunk:
            parts.append(f"{_under_thousand_to_words(chunk)} {scale_name}")
    if remainder:
        if parts and remainder < 100:
            parts.append("And")
        parts.append(_under_thousand_to_words(remainder))
    return " ".join(parts)


def _format_amount_words(value: Any) -> str:
    if value is None or value == "":
        return ""
    amount = Decimal(value).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    negative = amount < 0
    amount = abs(amount)
    whole = int(amount)
    cents = int((amount - whole) * 100)
    if whole and cents:
        rendered = f"{_int_to_words(whole)} And Cents {_int_to_words(cents)}"
    elif cents:
        rendered = f"Cents {_int_to_words(cents)}"
    else:
        rendered = _int_to_words(whole)
    return f"Minus {rendered}" if negative else rendered


def _format_count_words(value: Any) -> str:
    if value is None or value == "":
        return ""
    try:
        return _int_to_words(int(value))
    except (TypeError, ValueError):
        return ""


def _format_plain_amount(value: Any) -> str:
    if value is None or value == "":
        return ""
    return f"{Decimal(value):,.2f}"


def _format_currency(value: Any) -> str:
    if value is None or value == "":
        return ""
    return f"RM {Decimal(value):,.2f}"


def _format_percentage(value: Any) -> str:
    if value is None or value == "":
        return ""
    number = Decimal(value)
    rendered = format(number.normalize(), "f")
    return f"{rendered}%"


def _format_date(value: Any, style: str = "long") -> str:
    if not value:
        return ""
    parsed = value
    if isinstance(value, str):
        try:
            parsed = date.fromisoformat(value)
        except ValueError:
            return _plain_text(value)
    if style == "iso":
        return parsed.strftime("%Y-%m-%d")
    if style == "short":
        return parsed.strftime("%d/%m/%Y")
    return parsed.strftime("%-d %B %Y")


def _display_party_name(agreement: models.Agreement, party: str) -> str:
    return _plain_text(active_party_name(agreement, party))


def _premises_address(agreement: models.Agreement) -> str:
    if agreement.demised_premises:
        return _plain_text(agreement.demised_premises)
    parts = [
        agreement.demised_unit_level,
        agreement.demised_block_building,
        agreement.demised_street,
        agreement.demised_postcode,
        agreement.demised_city,
        agreement.demised_state,
    ]
    return ", ".join(_plain_text(part) for part in parts if part)


def agreement_merge_values(
    agreement: models.Agreement,
    custom_fields: dict[str, str] | None = None,
) -> dict[str, str]:
    """Build the safe, presentation-ready merge map for one agreement."""
    values: dict[str, str] = {}
    for column in models.Agreement.__table__.columns:
        key = column.name
        raw = calculate_outstanding(agreement) if key == "tenant_outstanding" else visible_identity_value(agreement, key)
        if key in _CURRENCY_FIELDS:
            values[key] = _format_currency(raw)
        elif key in _PERCENT_FIELDS:
            values[key] = _format_percentage(raw)
        elif key in {"start_date", "end_date"}:
            values[key] = _format_date(raw)
        else:
            values[key] = _plain_text(raw)

    duration_years, duration_months = resolve_tenant_duration(
        agreement.start_date,
        agreement.end_date,
        agreement.tenant_duration_years,
        agreement.tenant_duration_months,
    )
    values["tenant_duration_years"] = _plain_text(duration_years)
    values["tenant_duration_months"] = _plain_text(duration_months)
    values["tenant_duration_years_words"] = _format_count_words(duration_years)
    values["tenant_duration_months_words"] = _format_count_words(duration_months)

    outstanding_raw = calculate_outstanding(agreement)
    today = date.today()
    values.update({
        "agreement_id": str(agreement.id),
        "document_date": _format_date(today),
        "document_date_short": _format_date(today, "short"),
        "landlord_name": _display_party_name(agreement, "landlord"),
        "tenant_name": _display_party_name(agreement, "tenant"),
        "premises_address": _premises_address(agreement),
        "agreement_type": _plain_text(agreement.rent_or_sale),
        "start_date_short": _format_date(agreement.start_date, "short"),
        "start_date_iso": _format_date(agreement.start_date, "iso"),
        "end_date_short": _format_date(agreement.end_date, "short"),
        "end_date_iso": _format_date(agreement.end_date, "iso"),
        "tenant_rental_amount": _format_plain_amount(agreement.tenant_rental),
        "tenant_deposit_amount": _format_plain_amount(agreement.tenant_deposit),
        "tenant_utilities_deposit_amount": _format_plain_amount(agreement.tenant_utilities_deposit),
        "tenant_key_deposit_amount": _format_plain_amount(agreement.tenant_key_deposit),
        "tenant_booking_fee_amount": _format_plain_amount(agreement.tenant_booking_fee),
        "tenant_agent_fee_amount": _format_plain_amount(agreement.tenant_agent_fee),
        "tenant_stamping_fee_amount": _format_plain_amount(agreement.tenant_stamping_fee),
        "tenant_rental_words": _format_amount_words(agreement.tenant_rental),
        "tenant_deposit_words": _format_amount_words(agreement.tenant_deposit),
        "tenant_utilities_deposit_words": _format_amount_words(agreement.tenant_utilities_deposit),
        "tenant_key_deposit_words": _format_amount_words(agreement.tenant_key_deposit),
        "tenant_booking_fee_words": _format_amount_words(agreement.tenant_booking_fee),
        "tenant_agent_fee_words": _format_amount_words(agreement.tenant_agent_fee),
        "tenant_stamping_fee_words": _format_amount_words(agreement.tenant_stamping_fee),
        "tenant_outstanding_words": _format_amount_words(outstanding_raw),
    })

    for alias, target in _NATIVE_FIELD_ALIASES.items():
        if alias not in values:
            values[alias] = values.get(target, "")

    custom_values = custom_fields or {}
    if len(custom_values) > MAX_CUSTOM_MERGE_FIELDS:
        raise TemplateValidationError("The agreement contains too many custom merge fields.")
    for key, raw in custom_values.items():
        if key not in KNOWN_MERGE_FIELDS and _PLACEHOLDER_RE.fullmatch("{{" + key + "}}"):
            values[key] = _plain_text(raw)
    _validate_merge_values(values)
    return values


def placeholders_to_json(placeholders: Iterable[str]) -> str:
    normalized = sorted(set(placeholders))
    if len(normalized) > MAX_UNIQUE_PLACEHOLDERS:
        raise TemplateValidationError("The Word template contains too many unique merge fields.")
    return json.dumps(normalized)


def placeholders_from_json(raw: str | None) -> list[str]:
    if not raw or len(raw) > MAX_PLACEHOLDER_METADATA_BYTES:
        return []
    try:
        parsed = json.loads(raw)
    except (TypeError, json.JSONDecodeError):
        return []
    if not isinstance(parsed, list):
        return []
    normalized = {
        value
        for value in parsed
        if isinstance(value, str)
        and _PLACEHOLDER_RE.fullmatch("{{" + value + "}}")
    }
    return sorted(normalized)[:MAX_UNIQUE_PLACEHOLDERS]
