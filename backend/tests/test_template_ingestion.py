"""Recover real Word structures without guessing meaning or executing fields."""
import io
import unittest
import zipfile
from unittest import mock
from xml.sax.saxutils import escape

from app import document_templates as d, template_ingestion as ingest
import test_document_template_security as fixtures


class IngestionTests(unittest.TestCase):
    def doc(self, body, **kwargs):
        return fixtures.DocumentTemplateSecurityTests()._build_docx(body, **kwargs)

    def simple(self, instruction, text='PRIVATE CACHED VALUE'):
        return '<w:p><w:fldSimple w:instr="' + escape(instruction, {'"':'&quot;'}) + '"><w:r><w:rPr><w:b/></w:rPr><w:t>' + text + '</w:t></w:r></w:fldSimple></w:p>'

    def xml(self, data):
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            return z.read('word/document.xml')

    def test_recovers_quotes_split_runs_and_cross_paragraph_fields(self):
        body = '<w:p><w:r><w:fldChar w:fldCharType="begin"/></w:r><w:r><w:instrText> MERGEFIELD “Custom_Date”</w:instrText></w:r></w:p><w:p><w:r><w:instrText> \\@ “d MMMM yyyy</w:instrText></w:r><w:r><w:fldChar w:fldCharType="separate"/></w:r><w:r><w:rPr><w:b/></w:rPr><w:t>PRIVATE</w:t></w:r><w:r><w:fldChar w:fldCharType="end"/></w:r></w:p>'
        result, changes = ingest.prepare_template(self.doc(body), 'arbitrary.docx')
        self.assertEqual(d.extract_placeholders(result), ['custom_date'])
        xml = self.xml(result)
        self.assertIn(b'<w:b/>', xml)
        self.assertNotIn(b'PRIVATE', xml)
        self.assertNotIn(b'instrText', xml)
        self.assertTrue(any('quotes' in c for c in changes))
        again, changes = ingest.prepare_template(result, 'arbitrary.docx')
        self.assertEqual(self.xml(again), xml)
        self.assertEqual(changes, [])

    def test_preserves_live_pagination_through_import_and_generation(self):
        for code in ('PAGE', 'NUMPAGES \\* MERGEFORMAT', 'SECTION', 'SECTIONPAGES'):
            with self.subTest(code=code):
                data = self.doc(self.simple(code, '1') + self.simple('MERGEFIELD tenant'))
                result, _ = ingest.prepare_template(data, 'pages.docx')
                rendered = d.render_docx(result, {'tenant': 'Sample Tenant'})
                self.assertIn(code.encode(), self.xml(rendered))
                self.assertIn(b'Sample Tenant', self.xml(rendered))
                d.validate_docx(rendered)

    def test_preserves_safe_word_date_fields_through_import_and_generation(self):
        safe_codes = (
            'DATE',
            'DATE \\@ "d MMMM yyyy"',
            'DATE \\@ "dd/MM/yyyy" \\* MERGEFORMAT',
            'DATE \\l \\@ "M/d/yyyy"',
            "DATE \\@ \"d 'day of' MMMM, yyyy\" \\h",
            'DATE \\@ "d" \\* Ordinal',
            'DATE \\@"d/M/yyyy" \\*MERGEFORMAT',
            'DATE \\@ dd/MM/yyyy',
            'DATE \\@ "M/d/yyyy h:mm am/pm"',
            'TIME \\@ "HH:mm"',
            'CREATEDATE \\@ "yyyy-MM-dd"',
            'SAVEDATE \\s',
            'PRINTDATE \\* Upper',
        )
        for code in safe_codes:
            with self.subTest(code=code):
                data = self.doc(self.simple(code, '17 December 2026') + self.simple('MERGEFIELD tenant'))
                result, _ = ingest.prepare_template(data, 'dates.docx')
                rendered = d.render_docx(result, {'tenant': 'Sample Tenant'})
                self.assertIn(b'Sample Tenant', self.xml(rendered))
                d.validate_docx(rendered)
                d.mask_native_merge_fields(result)

    def test_repairs_date_field_quotes_and_accepts_split_or_self_closing_date_fields(self):
        body = (
            '<w:p><w:fldSimple w:instr="DATE \\@ “d MMMM yyyy"/></w:p>'
            '<w:p>'
            '<w:r><w:fldChar w:fldCharType="begin"/></w:r>'
            '<w:r><w:instrText xml:space="preserve"> DATE </w:instrText></w:r>'
            '<w:r><w:instrText/></w:r>'
            '<w:r><w:instrText xml:space="preserve">\\@ “dd/MM/yyyy” \\* MERGEFORMAT </w:instrText></w:r>'
            '<w:r><w:fldChar w:fldCharType="separate"/></w:r>'
            '<w:r><w:t>17/12/2026</w:t></w:r>'
            '<w:r><w:fldChar w:fldCharType="end"/></w:r>'
            '</w:p>'
            + self.simple('MERGEFIELD tenant')
        )
        result, changes = ingest.prepare_template(self.doc(body), 'dates-repaired.docx')
        self.assertTrue(any('quotes' in c for c in changes))
        d.validate_docx(result)
        rendered = d.render_docx(result, {'tenant': 'Sample Tenant'})
        self.assertIn(b'Sample Tenant', self.xml(rendered))
        again, second_changes = ingest.prepare_template(result, 'dates-repaired.docx')
        self.assertEqual(self.xml(again), self.xml(result))
        self.assertEqual(second_changes, [])

    def test_rejects_ambiguous_active_and_nested_fields(self):
        for code in (
            'DDEAUTO cmd',
            'INCLUDETEXT "remote"',
            'DATABASE SQL',
            'IF 1 = 1 yes no',
            'MERGEFIELD tenant DDEAUTO cmd',
            'PAGE INCLUDETEXT remote',
            'MERGEFIELD tenant \\@ “d MMMM yyyy DDEAUTO',
            'MERGEFIELD "unclosed',
            'DATE DDEAUTO cmd',
            'DATE \\@ "d MMMM yyyy" DDEAUTO cmd',
            'DATE \\@ "d MMMM yyyy DDEAUTO"',
            'DATE \\@ "d MMMM yyyy DDEAUTO',
            'DATE \\@ DDEAUTO',
            'DATE \\link',
            'DATE \\* UNKNOWN',
        ):
            with self.subTest(code=code), self.assertRaises(d.TemplateValidationError):
                ingest.prepare_template(self.doc(self.simple(code)), 'test.docx')
        nested = '<w:p><w:fldSimple w:instr="MERGEFIELD tenant"><w:fldSimple w:instr="PAGE"><w:r><w:t>1</w:t></w:r></w:fldSimple></w:fldSimple></w:p>'
        with self.assertRaisesRegex(d.TemplateValidationError, 'nested'):
            ingest.prepare_template(self.doc(nested), 'test.docx')

    def test_repairs_all_recoverable_fields_and_reports_multiple_failure_kinds(self):
        data = self.doc(self.simple('DDEAUTO cmd') + self.simple('INCLUDETEXT remote'))
        with self.assertRaises(d.TemplateValidationError) as raised:
            ingest.prepare_template(data, 'test.docx')
        self.assertIn('DDEAUTO', str(raised.exception))
        self.assertIn('INCLUDETEXT', str(raised.exception))

    def test_package_security_is_checked_before_repair(self):
        for part in ('word/vbaProject.bin', 'word/embeddings/object.bin'):
            with self.subTest(part=part), self.assertRaises(d.TemplateValidationError):
                ingest.prepare_template(self.doc(self.simple('MERGEFIELD tenant'), extra_parts={part: b'unsafe'}), 'test.docx')

    def test_pack_reports_repairs_and_keeps_recoverable_siblings(self):
        data = io.BytesIO()
        with zipfile.ZipFile(data, 'w') as z:
            z.writestr('repair.docx', self.doc(self.simple('MERGEFIELD “tenant”')))
            z.writestr('unsafe.docx', self.doc(self.simple('DDEAUTO cmd')))
        repairs = []
        entries, skipped = d.extract_template_pack(data.getvalue(), repairs=repairs)
        self.assertEqual([e[0] for e in entries], ['repair.docx'])
        self.assertEqual([e['file_name'] for e in skipped], ['unsafe.docx'])
        self.assertEqual(repairs[0]['file_name'], 'repair.docx')
        self.assertTrue(repairs[0]['changes'])

    def test_legacy_conversion_is_validated_after_conversion(self):
        data = self.doc(self.simple('MERGEFIELD tenant'))
        with mock.patch.object(ingest, '_convert_legacy', return_value=data):
            result, changes = ingest.prepare_template(b'\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1' + b'legacy', 'legacy.doc')
        self.assertEqual(d.extract_placeholders(result), ['tenant'])
        self.assertTrue(any('legacy' in c for c in changes))
        with mock.patch.object(ingest, '_convert_legacy', return_value=self.doc(self.simple('DDEAUTO cmd'))):
            with self.assertRaises(d.TemplateValidationError):
                ingest.prepare_template(b'legacy', 'legacy.doc')

    def test_empty_cached_field_and_custom_name_are_preserved(self):
        data = self.doc('<w:p><w:fldSimple w:instr="MERGEFIELD custom_field"/></w:p>')
        result, _ = ingest.prepare_template(data, 'custom.docx')
        self.assertEqual(d.extract_placeholders(result), ['custom_field'])

    def test_incomplete_fields_are_not_guessed(self):
        data = self.doc('<w:p><w:r><w:fldChar w:fldCharType="begin"/></w:r><w:r><w:instrText>MERGEFIELD tenant</w:instrText></w:r></w:p>')
        with self.assertRaisesRegex(d.TemplateValidationError, 'incomplete'):
            ingest.prepare_template(data, 'broken.docx')

    def test_import_route_reports_repairs_and_stores_only_validated_copy(self):
        import asyncio
        import tempfile
        from pathlib import Path
        from fastapi import UploadFile
        from sqlalchemy import create_engine
        from sqlalchemy.orm import sessionmaker
        from app import main, models
        from app.database import Base
        data = self.doc(self.simple('MERGEFIELD “tenant” \\@ “d MMMM yyyy'))
        with tempfile.TemporaryDirectory() as folder:
            engine = create_engine(f'sqlite:///{Path(folder) / "test.db"}')
            Base.metadata.create_all(engine)
            with sessionmaker(bind=engine)() as db:
                result = asyncio.run(main.import_document_templates(
                    name='Repaired template', file=UploadFile(filename='input.docx', file=io.BytesIO(data)),
                    db=db, current_user=models.User(id=99, email='test@example.com'),
                ))
                self.assertEqual(len(result['templates']), 1)
                self.assertTrue(result['repairs'][0]['changes'])
                self.assertEqual(result['skipped'], [])
                stored = db.query(models.DocumentTemplate).one()
                d.validate_docx(stored.file_data)
                self.assertNotIn(b'PRIVATE CACHED VALUE', self.xml(stored.file_data))
            engine.dispose()

    def test_namespace_repair_preserves_safe_fields(self):
        data = self.doc(self.simple('PAGE', '1') + self.simple('MERGEFIELD tenant'))
        buf = io.BytesIO()
        with zipfile.ZipFile(io.BytesIO(data)) as z, zipfile.ZipFile(buf, 'w') as out:
            for info in z.infolist():
                payload = z.read(info)
                if info.filename == 'word/document.xml':
                    payload = payload.replace(b'xmlns:w=', b'xmlns:q=').replace(b'<w:', b'<q:').replace(b'</w:', b'</q:').replace(b' w:', b' q:')
                out.writestr(info, payload)
        result, changes = ingest.prepare_template(buf.getvalue(), 'namespaced.docx')
        d.validate_docx(result)
        self.assertEqual(d.extract_placeholders(result), ['tenant'])
        self.assertTrue(any('namespace' in c for c in changes))
