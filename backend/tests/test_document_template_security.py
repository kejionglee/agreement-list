"""Security regression tests for user-supplied Word merge templates."""

from __future__ import annotations

import asyncio
import io
import os
import sys
import tempfile
import threading
import time
import unittest
import warnings
import zipfile
from pathlib import Path
from unittest import mock

from fastapi import HTTPException, UploadFile
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker


BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

os.environ.setdefault("APP_SECRET_KEY", "unit-test-secret-key-that-is-at-least-32-characters")

from app import document_templates, main as api_main, models  # noqa: E402
from app.database import Base  # noqa: E402


CONTENT_TYPES_NAMESPACE = "http://schemas.openxmlformats.org/package/2006/content-types"
RELATIONSHIPS_NAMESPACE = "http://schemas.openxmlformats.org/package/2006/relationships"
OFFICE_RELATIONSHIPS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"


class DocumentTemplateSecurityTests(unittest.TestCase):
    def _build_docx(
        self,
        body: str = "<w:p><w:r><w:t>{{tenant_name}}</w:t></w:r></w:p>",
        *,
        extra_parts: dict[str, bytes | str] | None = None,
        defaults: dict[str, str] | None = None,
        overrides: dict[str, str] | None = None,
        compression: int = zipfile.ZIP_DEFLATED,
    ) -> bytes:
        default_types = {
            "rels": "application/vnd.openxmlformats-package.relationships+xml",
            "xml": "application/xml",
        }
        default_types.update(defaults or {})
        override_types = {
            "/word/document.xml": (
                "application/vnd.openxmlformats-officedocument."
                "wordprocessingml.document.main+xml"
            ),
        }
        override_types.update(overrides or {})
        content_types = [
            f'<Types xmlns="{CONTENT_TYPES_NAMESPACE}">',
            *(f'<Default Extension="{extension}" ContentType="{content_type}"/>'
              for extension, content_type in default_types.items()),
            *(f'<Override PartName="{name}" ContentType="{content_type}"/>'
              for name, content_type in override_types.items()),
            "</Types>",
        ]
        document = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<w:document xmlns:w="http://schemas.openxmlformats.org/'
            'wordprocessingml/2006/main" '
            f'xmlns:r="{OFFICE_RELATIONSHIPS}"><w:body>{body}<w:sectPr/>'
            "</w:body></w:document>"
        )
        target = io.BytesIO()
        with zipfile.ZipFile(target, "w", compression=compression) as archive:
            archive.writestr("[Content_Types].xml", "".join(content_types))
            archive.writestr("word/document.xml", document)
            for name, payload in (extra_parts or {}).items():
                archive.writestr(name, payload)
        return target.getvalue()

    @staticmethod
    def _relationships(*relationships: str) -> str:
        return f'<Relationships xmlns="{RELATIONSHIPS_NAMESPACE}">{"".join(relationships)}</Relationships>'

    def test_accepts_internal_image_relationship_and_preserves_safe_parts(self):
        relationships = self._relationships(
            f'<Relationship Id="rId1" Type="{OFFICE_RELATIONSHIPS}/image" '
            'Target="media/image1.png"/>'
        )
        header = (
            '<w:hdr xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            '<w:p><w:r><w:t>{{landlord_name}}</w:t></w:r></w:p></w:hdr>'
        )
        image = b"\x89PNG\r\n\x1a\nnot-a-decoded-image-but-a-safe-package-part"
        data = self._build_docx(
            '<w:p><w:r><w:t>{{tenant_name}}</w:t></w:r>'
            '<w:r><w:drawing><a:blip xmlns:a="urn:a" r:embed="rId1"/></w:drawing></w:r></w:p>',
            extra_parts={
                "word/_rels/document.xml.rels": relationships,
                "word/media/image1.png": image,
                "word/header1.xml": header,
            },
            defaults={"png": "image/png"},
        )

        document_templates.validate_docx(data)
        self.assertEqual(
            document_templates.extract_placeholders(data),
            ["landlord_name", "tenant_name"],
        )
        rendered = document_templates.render_docx(
            data,
            {"tenant_name": "Safe Tenant", "landlord_name": "Safe Owner"},
        )
        with zipfile.ZipFile(io.BytesIO(rendered)) as archive:
            self.assertEqual(archive.read("word/media/image1.png"), image)
            self.assertIn(b"Safe Owner", archive.read("word/header1.xml"))

    def test_accepts_bounded_standard_printer_settings_part(self):
        relationships = self._relationships(
            f'<Relationship Id="rIdPrint" Type="{OFFICE_RELATIONSHIPS}/printerSettings" '
            'Target="printerSettings/printerSettings1.bin"/>'
        )
        data = self._build_docx(
            extra_parts={
                "word/_rels/document.xml.rels": relationships,
                "word/printerSettings/printerSettings1.bin": b"bounded DEVMODE data",
            },
            defaults={
                "bin": (
                    "application/vnd.openxmlformats-officedocument."
                    "wordprocessingml.printerSettings"
                ),
            },
        )

        document_templates.validate_docx(data)

    def test_rejects_active_native_fields(self):
        unsafe_instructions = (
            "DDEAUTO cmd /c calc",
            'INCLUDEPICTURE "https://tracker.example/pixel.png"',
            'INCLUDETEXT "https://tracker.example/file.txt"',
            'LINK Excel.Sheet.8 "remote.xlsx"',
            "DATABASE SELECT * FROM secrets",
            'HYPERLINK "https://phishing.example"',
        )
        for instruction in unsafe_instructions:
            with self.subTest(instruction=instruction):
                data = self._build_docx(
                    '<w:p><w:fldSimple w:instr="'
                    + instruction.replace('"', "&quot;")
                    + '"><w:r><w:t>active field</w:t></w:r></w:fldSimple></w:p>'
                )
                with self.assertRaises(document_templates.TemplateValidationError):
                    document_templates.validate_docx(data)

        complex_field = self._build_docx(
            '<w:p><w:r><w:fldChar w:fldCharType="begin"/></w:r>'
            '<w:r><w:instrText>DDEAUTO cmd /c calc</w:instrText></w:r>'
            '<w:r><w:fldChar w:fldCharType="end"/></w:r></w:p>'
        )
        with self.assertRaises(document_templates.TemplateValidationError):
            document_templates.validate_docx(complex_field)

    def test_rejects_external_relationships(self):
        relationships = self._relationships(
            f'<Relationship Id="rId1" Type="{OFFICE_RELATIONSHIPS}/image" '
            'Target="https://tracker.example/pixel.png" TargetMode="External"/>'
        )
        data = self._build_docx(
            extra_parts={"word/_rels/document.xml.rels": relationships},
        )

        with self.assertRaises(document_templates.TemplateValidationError):
            document_templates.validate_docx(data)

    def test_rejects_remote_template_relationship_even_when_internal(self):
        relationships = self._relationships(
            f'<Relationship Id="rId1" Type="{OFFICE_RELATIONSHIPS}/attachedTemplate" '
            'Target="settings.xml"/>'
        )
        data = self._build_docx(
            extra_parts={
                "word/_rels/document.xml.rels": relationships,
                "word/settings.xml": "<w:settings xmlns:w=\"http://schemas.openxmlformats.org/wordprocessingml/2006/main\"/>",
            },
        )

        with self.assertRaises(document_templates.TemplateValidationError):
            document_templates.validate_docx(data)

    def test_rejects_vba_activex_ole_altchunk_and_active_ui_parts(self):
        dangerous_parts = (
            "word/vbaProject.bin",
            "word/activeX/activeX1.xml",
            "word/embeddings/oleObject1.bin",
            "word/afchunk1.html",
            "customUI/customUI.xml",
        )
        for part_name in dangerous_parts:
            with self.subTest(part_name=part_name):
                data = self._build_docx(extra_parts={part_name: b"active content"})
                with self.assertRaises(document_templates.TemplateValidationError):
                    document_templates.validate_docx(data)

    def test_rejects_macro_enabled_main_content_type(self):
        data = self._build_docx(
            overrides={
                "/word/document.xml": "application/vnd.ms-word.document.macroEnabled.main+xml",
            },
        )
        with self.assertRaises(document_templates.TemplateValidationError):
            document_templates.validate_docx(data)

    def test_rejects_duplicate_archive_paths(self):
        data = self._build_docx()
        source = zipfile.ZipFile(io.BytesIO(data))
        target = io.BytesIO()
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", UserWarning)
            with source, zipfile.ZipFile(target, "w") as archive:
                for info in source.infolist():
                    archive.writestr(info, source.read(info))
                archive.writestr("word/document.xml", source.read("word/document.xml"))

        with self.assertRaises(document_templates.TemplateValidationError):
            document_templates.validate_docx(target.getvalue())

    def test_rejects_corrupt_secondary_member_and_normalizes_crc_error(self):
        data = self._build_docx(
            extra_parts={
                "word/header1.xml": (
                    '<w:hdr xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                    "<w:p><w:r><w:t>Secondary</w:t></w:r></w:p></w:hdr>"
                ),
            },
            compression=zipfile.ZIP_STORED,
        )
        self.assertIn(b"Secondary", data)
        corrupted = data.replace(b"Secondary", b"Xecondary", 1)

        with self.assertRaises(document_templates.TemplateValidationError):
            document_templates.validate_docx(corrupted)

    def test_rejects_malformed_xml_in_any_part(self):
        data = self._build_docx(extra_parts={"word/header1.xml": "<w:hdr>"})
        with self.assertRaises(document_templates.TemplateValidationError):
            document_templates.validate_docx(data)

    def test_caps_placeholder_occurrences(self):
        body = "<w:p><w:r><w:t>" + "{{tenant_name}}" * 4 + "</w:t></w:r></w:p>"
        data = self._build_docx(body)
        with mock.patch.object(document_templates, "MAX_PLACEHOLDER_OCCURRENCES", 3):
            with self.assertRaises(document_templates.TemplateValidationError):
                document_templates.validate_docx(data)

    def test_rejects_estimated_replacement_amplification_before_rendering(self):
        data = self._build_docx()
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            source_uncompressed_size = sum(info.file_size for info in archive.infolist())
        with mock.patch.object(
            document_templates,
            "MAX_RENDERED_UNCOMPRESSED_BYTES",
            source_uncompressed_size + 8,
        ):
            with self.assertRaises(document_templates.TemplateValidationError):
                document_templates.render_docx(data, {"tenant_name": "x" * 100})

    def test_native_field_amplification_is_rejected_before_xml_replacement(self):
        native_field = (
            '<w:fldSimple w:instr=" MERGEFIELD tenant_address \\* MERGEFORMAT ">'
            '<w:r><w:t>cached value</w:t></w:r></w:fldSimple>'
        )
        data = self._build_docx("<w:p>" + native_field * 4 + "</w:p>")
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            source_size = sum(info.file_size for info in archive.infolist())

        with mock.patch.object(
            document_templates,
            "MAX_RENDERED_UNCOMPRESSED_BYTES",
            source_size + 10,
        ), mock.patch.object(
            document_templates,
            "_replace_xml",
            side_effect=AssertionError("replacement must not run before preflight rejects"),
        ) as replace_xml:
            with self.assertRaises(document_templates.TemplateValidationError):
                document_templates.render_docx(data, {"tenant_address": "x" * 20})
        replace_xml.assert_not_called()

    def test_merge_values_are_bounded_before_render_estimation(self):
        data = self._build_docx()
        with mock.patch.object(
            document_templates,
            "MAX_MERGE_VALUE_CHARS",
            10,
        ), mock.patch.object(
            document_templates,
            "_estimate_rendered_uncompressed_size",
            side_effect=AssertionError("oversize values must fail before estimation"),
        ) as estimate:
            with self.assertRaises(document_templates.TemplateValidationError):
                document_templates.render_docx(data, {"tenant_name": "x" * 11})
        estimate.assert_not_called()

    def test_historical_agreement_and_custom_values_are_bounded_at_source(self):
        agreement = models.Agreement()
        agreement.landlord = "x" * (document_templates.MAX_MERGE_VALUE_CHARS + 1)
        with self.assertRaises(document_templates.TemplateValidationError):
            document_templates.agreement_merge_values(agreement)

        agreement.landlord = "safe"
        custom_fields = {
            f"custom_{index}": "x"
            for index in range(document_templates.MAX_CUSTOM_MERGE_FIELDS + 1)
        }
        with self.assertRaises(document_templates.TemplateValidationError):
            document_templates.agreement_merge_values(agreement, custom_fields)

    def test_unique_placeholder_metadata_is_bounded(self):
        body = "<w:p><w:r><w:t>" + "".join(
            f"{{{{custom_{index}}}}}" for index in range(4)
        ) + "</w:t></w:r></w:p>"
        data = self._build_docx(body)
        with mock.patch.object(document_templates, "MAX_UNIQUE_PLACEHOLDERS", 3):
            with self.assertRaises(document_templates.TemplateValidationError):
                document_templates.validate_docx(data)

    def test_caps_final_rendered_archive(self):
        data = self._build_docx()
        with mock.patch.object(document_templates, "MAX_RENDERED_DOCX_BYTES", 128):
            with self.assertRaises(document_templates.TemplateValidationError):
                document_templates.render_docx(data, {"tenant_name": "Tenant"})

    def test_pack_rejects_oversize_member_before_expanding_it(self):
        target = io.BytesIO()
        with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("too-large.docx", b"x" * 32)

        with mock.patch.object(document_templates, "MAX_TEMPLATE_BYTES", 16), mock.patch.object(
            zipfile.ZipFile,
            "read",
            autospec=True,
            side_effect=AssertionError("oversize member should not be expanded"),
        ) as read_member:
            with self.assertRaises(document_templates.TemplateValidationError):
                document_templates.extract_template_pack(target.getvalue())

        read_member.assert_not_called()

    def test_pdf_import_is_fail_closed_and_pack_reports_pdf_as_skipped(self):
        with self.assertRaisesRegex(
            document_templates.TemplateValidationError,
            "PDF templates are disabled",
        ):
            document_templates.validate_pdf(b"%PDF-1.7\n/JavaScript /OpenAction\n%%EOF")

        target = io.BytesIO()
        with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("safe.docx", self._build_docx())
            archive.writestr("active.pdf", b"%PDF-1.7\n/JavaScript\n%%EOF")
        accepted, skipped = document_templates.extract_template_pack(target.getvalue())
        self.assertEqual([(name, kind) for name, kind, _ in accepted], [("safe.docx", "docx")])
        self.assertEqual(skipped[0]["file_name"], "active.pdf")
        self.assertIn("PDF templates are disabled", skipped[0]["reason"])

    def test_rejected_pack_reports_word_failure_and_legacy_conversion(self):
        docx = self._build_docx(
            '<w:p><w:fldSimple w:instr="DDEAUTO"><w:r><w:t>1</w:t>'
            '</w:r></w:fldSimple></w:p>'
        )
        target = io.BytesIO()
        with zipfile.ZipFile(target, "w") as archive:
            archive.writestr("Tenancy.docx", docx)
            archive.writestr("Company.doc", b"legacy")
        with self.assertRaises(document_templates.TemplateValidationError) as raised:
            document_templates.extract_template_pack(target.getvalue())
        message = str(raised.exception)
        self.assertIn("Tenancy.docx: word/document.xml: Cannot automatically repair DDEAUTO", message)
        self.assertIn("Company.doc: This is not a readable legacy Word .doc file", message)

    def test_rejected_pack_limits_reported_files(self):
        target = io.BytesIO()
        with zipfile.ZipFile(target, "w") as archive:
            for index in range(7):
                archive.writestr(f"Legacy-{index}.doc", b"legacy")
        with self.assertRaises(document_templates.TemplateValidationError) as raised:
            document_templates.extract_template_pack(target.getvalue())
        message = str(raised.exception)
        self.assertIn("Legacy-4.doc", message)
        self.assertNotIn("Legacy-5.doc", message)
        self.assertIn("and 2 more files", message)

    def test_unsupported_zip_compression_is_normalized(self):
        data = bytearray(self._build_docx())
        local_header = data.find(b"PK\x03\x04")
        central_header = data.find(b"PK\x01\x02")
        self.assertGreaterEqual(local_header, 0)
        self.assertGreaterEqual(central_header, 0)
        unsupported_method = (99).to_bytes(2, "little")
        data[local_header + 8:local_header + 10] = unsupported_method
        data[central_header + 10:central_header + 12] = unsupported_method

        with self.assertRaises(document_templates.TemplateValidationError):
            document_templates.sanitize_docx(bytes(data))

    def test_sanitizer_removes_native_mail_merge_settings_and_connection_secrets(self):
        settings = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<w:settings xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
            f'xmlns:r="{OFFICE_RELATIONSHIPS}">'
            '<w:zoom w:percent="100"/>'
            '<w:mailMerge><w:mainDocumentType w:val="formLetters"/>'
            '<w:connectString w:val="SERVER=db.example;UID=owner;PWD=hidden-secret"/>'
            '<w:dataSource r:id="rId1"/></w:mailMerge>'
            '<w:attachedTemplate r:id="rId2"/>'
            '<w:defaultTabStop w:val="720"/>'
            '</w:settings>'
        )
        settings_relationships = self._relationships(
            f'<Relationship Id="rId1" Type="{OFFICE_RELATIONSHIPS}/mailMergeSource" '
            'Target="https://db.example/source" TargetMode="External"/>',
            f'<Relationship Id="rId2" Type="{OFFICE_RELATIONSHIPS}/attachedTemplate" '
            'Target="https://files.example/template.dotx" TargetMode="External"/>',
            f'<Relationship Id="rId3" Type="{OFFICE_RELATIONSHIPS}/recipientData" '
            'Target="recipientData.xml"/>',
        )
        data = self._build_docx(
            extra_parts={
                "word/settings.xml": settings,
                "word/_rels/settings.xml.rels": settings_relationships,
                "word/recipientData.xml": (
                    '<wne:recipients xmlns:wne="http://schemas.microsoft.com/office/word/2006/wordml">'
                    '<wne:recipientData><wne:hash wne:val="123"/></wne:recipientData>'
                    '</wne:recipients>'
                ),
            },
            overrides={
                "/word/recipientData.xml": "application/vnd.ms-word.mailMergeRecipientData+xml",
            },
        )

        sanitized = document_templates.sanitize_docx(data)
        document_templates.validate_docx(sanitized)

        with zipfile.ZipFile(io.BytesIO(sanitized)) as archive:
            cleaned_settings = archive.read("word/settings.xml")
            cleaned_relationships = archive.read("word/_rels/settings.xml.rels")
            cleaned_content_types = archive.read("[Content_Types].xml")
            self.assertNotIn("word/recipientData.xml", archive.namelist())
        self.assertNotIn(b"hidden-secret", cleaned_settings)
        self.assertNotIn(b"mailMerge", cleaned_settings)
        self.assertNotIn(b"attachedTemplate", cleaned_settings)
        self.assertIn(b"defaultTabStop", cleaned_settings)
        self.assertNotIn(b"mailMergeSource", cleaned_relationships)
        self.assertNotIn(b"attachedTemplate", cleaned_relationships)
        self.assertNotIn(b"recipientData", cleaned_relationships)
        self.assertNotIn(b"mailMergeRecipientData", cleaned_content_types)

    def test_validator_rejects_unstripped_native_mail_merge_settings(self):
        data = self._build_docx(
            extra_parts={
                "word/settings.xml": (
                    '<w:settings xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                    '<w:mailMerge><w:connectString w:val="PWD=hidden-secret"/></w:mailMerge>'
                    '</w:settings>'
                ),
            },
        )

        with self.assertRaisesRegex(
            document_templates.TemplateValidationError,
            "stale native mail-merge settings",
        ):
            document_templates.validate_docx(data)

    def test_upload_masks_cached_native_field_values_before_storage(self):
        data = self._build_docx(
            '<w:p><w:fldSimple w:instr=" MERGEFIELD &quot;Tenant__Address&quot; \\* MERGEFORMAT ">'
            '<w:r><w:t>Private cached address</w:t></w:r></w:fldSimple></w:p>'
        )
        with tempfile.TemporaryDirectory() as temp_dir:
            engine = create_engine(f"sqlite:///{Path(temp_dir) / 'templates.db'}")
            Base.metadata.create_all(engine)
            Session = sessionmaker(bind=engine)
            db = Session()
            try:
                asyncio.run(api_main.upload_document_template(
                    name="Safe native template",
                    file=UploadFile(filename="native.docx", file=io.BytesIO(data)),
                    db=db,
                    current_user=models.User(id=99, email="uploader@example.com"),
                ))
                stored = db.query(models.DocumentTemplate).one()
                with zipfile.ZipFile(io.BytesIO(stored.file_data)) as archive:
                    stored_xml = archive.read("word/document.xml")
                self.assertNotIn(b"Private cached address", stored_xml)
                self.assertNotIn(b"MERGEFIELD", stored_xml)
                self.assertIn(b"{{tenant_address}}", stored_xml)

                validated = api_main._validate_stored_template(stored)
                with zipfile.ZipFile(io.BytesIO(validated)) as archive:
                    validated_xml = archive.read("word/document.xml")
                self.assertNotIn(b"Private cached address", validated_xml)
            finally:
                db.close()
                engine.dispose()

    def test_template_quota_check_and_commit_are_serialized(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            engine = create_engine(
                f"sqlite:///{Path(temp_dir) / 'quota.db'}",
                connect_args={"check_same_thread": False},
            )
            Base.metadata.create_all(engine)
            Session = sessionmaker(bind=engine)
            barrier = threading.Barrier(2)
            outcomes: list[str] = []

            def upload_one(index: int) -> None:
                db = Session()
                try:
                    barrier.wait()
                    with api_main._template_library_write_guard(db):
                        api_main._ensure_template_capacity(db, incoming_count=1, incoming_bytes=1)
                        db.add(models.DocumentTemplate(
                            name=f"Template {index}",
                            file_name=f"template-{index}.docx",
                            file_kind="docx",
                            content_type=(
                                "application/vnd.openxmlformats-officedocument."
                                "wordprocessingml.document"
                            ),
                            file_size=1,
                            placeholders_json="[]",
                            file_data=b"x",
                        ))
                        time.sleep(0.05)
                        db.commit()
                    outcomes.append("stored")
                except HTTPException as exc:
                    db.rollback()
                    outcomes.append(str(exc.status_code))
                finally:
                    db.close()

            with mock.patch.object(api_main, "MAX_STORED_TEMPLATE_COUNT", 1):
                threads = [threading.Thread(target=upload_one, args=(index,)) for index in range(2)]
                for thread in threads:
                    thread.start()
                for thread in threads:
                    thread.join(timeout=5)

            check_db = Session()
            try:
                self.assertEqual(sorted(outcomes), ["409", "stored"])
                self.assertEqual(check_db.query(models.DocumentTemplate).count(), 1)
            finally:
                check_db.close()
                engine.dispose()


if __name__ == "__main__":
    unittest.main()
