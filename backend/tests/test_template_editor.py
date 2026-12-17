"""Round-trip editing, field diagnostics, and concurrent-save coverage."""
import io
import os
import unittest
import zipfile
from decimal import Decimal
from unittest.mock import patch

os.environ.setdefault('APP_SECRET_KEY', 'test-template-editor-secret-longer-than-32-characters')
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from fastapi import HTTPException
from app import models, schemas, main, template_editor as editor, document_templates as doc
from app.database import Base
import test_document_template_security as fixtures


class TemplateEditorTests(unittest.TestCase):
    def fixture(self, body, **kwargs):
        return fixtures.DocumentTemplateSecurityTests()._build_docx(body, **kwargs)

    def test_edit_split_runs_table_header_and_preserve_other_parts(self):
        data = self.fixture('<w:tbl><w:tr><w:tc><w:p><w:r><w:rPr><w:b/></w:rPr><w:t>Hello </w:t></w:r><w:r><w:t>{{ten</w:t></w:r><w:r><w:t>ant_name}}!</w:t></w:r></w:p></w:tc></w:tr></w:tbl>',
            extra_parts={'word/header1.xml': '<w:hdr xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:p><w:r><w:t>Header</w:t></w:r></w:p></w:hdr>'})
        blocks = editor.read_blocks(data)
        edited = editor.edit_blocks(data, {blocks[0]['id']: 'Hello {{tenant_company}}!', blocks[1]['id']: 'New header & owner'})
        result = editor.read_blocks(edited)
        self.assertEqual([b['text'] for b in result], ['Hello {{tenant_company}}!', 'New header & owner'])
        self.assertEqual(doc.extract_placeholders(edited), ['tenant_company'])
        with zipfile.ZipFile(io.BytesIO(data)) as before, zipfile.ZipFile(io.BytesIO(edited)) as after:
            self.assertEqual(before.read('[Content_Types].xml'), after.read('[Content_Types].xml'))
            self.assertIn(b'<w:b/>', after.read('word/document.xml'))
            self.assertIn(b'<w:tbl>', after.read('word/document.xml'))
        merged = doc.render_docx(edited, {'tenant_company': 'Acme & Partners'})
        self.assertIn('Hello Acme & Partners!', [b['text'] for b in editor.read_blocks(merged)])

    def test_empty_text_and_insert_delete_round_trips(self):
        for old, new in [('', 'New text'), ('abc', ''), ('Hello world', 'Hello big world!'), ('xx yy zz', 'new yy end'), ('A & B', '<literal>')]:
            data = self.fixture('<w:p><w:r><w:t>' + doc.escape(old) + '</w:t></w:r></w:p>')
            block = editor.read_blocks(data)[0]
            edited = editor.edit_blocks(data, {block['id']: new})
            self.assertEqual(editor.read_blocks(edited)[0]['text'], new)

    def test_breaks_and_nested_text_boxes_are_not_destroyed(self):
        data = self.fixture('<w:p><w:r><w:drawing><w:txbxContent><w:p><w:r><w:t>Box</w:t></w:r></w:p></w:txbxContent></w:drawing></w:r></w:p><w:p><w:r><w:t>Before</w:t><w:br/><w:t>After</w:t></w:r></w:p>')
        blocks = editor.read_blocks(data)
        self.assertEqual([b['text'] for b in blocks], ['Box', 'Before', 'After'])
        result = editor.edit_blocks(data, {b['id']: b['text'] + ' edited' for b in blocks})
        self.assertEqual([b['text'] for b in editor.read_blocks(result)], ['Box edited', 'Before edited', 'After edited'])
        with zipfile.ZipFile(io.BytesIO(result)) as z:
            self.assertIn(b'<w:br/>', z.read('word/document.xml'))

    def test_outer_paragraph_with_alternate_content_textbox_stays_editable_and_synced(self):
        body = (
            '<w:p>'
            '<w:r><mc:AlternateContent xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility/2006">'
            '<mc:Choice Requires="wps"><w:drawing><w:txbxContent><w:p><w:r><w:t>{{l_company}}</w:t></w:r></w:p></w:txbxContent></w:drawing></mc:Choice>'
            '<mc:Fallback><w:pict><w:txbxContent><w:p><w:r><w:t>{{l_company}}</w:t></w:r></w:p></w:txbxContent></w:pict></mc:Fallback>'
            '</mc:AlternateContent></w:r>'
            '<w:r><w:tab/></w:r>'
            '<w:r><w:t>IC: </w:t></w:r><w:r><w:t>{{l_co_no}}</w:t></w:r>'
            '</w:p>'
        )
        data = self.fixture(body)
        blocks = editor.read_blocks(data)
        self.assertEqual([b['text'] for b in blocks], ['{{l_company}}', 'IC: {{l_co_no}}'])
        edited = editor.edit_blocks(data, {
            blocks[0]['id']: '{{landlord_rep_name}}',
            blocks[1]['id']: 'IC: {{landlord_rep_ic}}',
        })
        self.assertEqual([b['text'] for b in editor.read_blocks(edited)], ['{{landlord_rep_name}}', 'IC: {{landlord_rep_ic}}'])
        self.assertEqual(doc.extract_placeholders(edited), ['landlord_rep_ic', 'landlord_rep_name'])
        with zipfile.ZipFile(io.BytesIO(edited)) as archive:
            xml = archive.read('word/document.xml')
            self.assertEqual(xml.count(b'{{landlord_rep_name}}'), 2)
            self.assertNotIn(b'{{l_company}}', xml)
            self.assertEqual(xml.count(b'{{landlord_rep_ic}}'), 1)
        preview = editor.preview_document(edited)
        self.assertEqual(editor.read_blocks(preview), editor.read_blocks(edited))
        with zipfile.ZipFile(io.BytesIO(preview)) as archive:
            pxml = archive.read('word/document.xml')
            self.assertEqual(pxml.count(b'w:name="merge_edit_0"'), 2)
            self.assertEqual(pxml.count(b'w:name="merge_edit_1"'), 1)

    def test_backfill_syncs_diverged_alternate_content_templates(self):
        from app import migrate
        diverged = self.fixture(
            '<w:p><w:r><mc:AlternateContent xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility/2006">'
            '<mc:Choice Requires="wps"><w:drawing><w:txbxContent><w:p><w:r><w:t>{{l_company}}</w:t></w:r></w:p></w:txbxContent></w:drawing></mc:Choice>'
            '<mc:Fallback><w:pict><w:txbxContent><w:p><w:r><w:t>{{landlord_rep_name}}</w:t></w:r></w:p></w:txbxContent></w:pict></mc:Fallback>'
            '</mc:AlternateContent></w:r></w:p>'
        )
        synced, changed = editor.sync_alternate_content(diverged)
        self.assertTrue(changed)
        self.assertEqual(doc.extract_placeholders(synced), ['landlord_rep_name'])
        with zipfile.ZipFile(io.BytesIO(synced)) as archive:
            xml = archive.read('word/document.xml')
            self.assertEqual(xml.count(b'{{landlord_rep_name}}'), 2)
            self.assertNotIn(b'{{l_company}}', xml)
        again, changed_again = editor.sync_alternate_content(synced)
        self.assertFalse(changed_again)
        self.assertEqual(again, synced)

        engine = create_engine('sqlite:///:memory:')
        Base.metadata.create_all(engine)
        with Session(engine) as db:
            template = models.DocumentTemplate(
                name='Diverged', file_name='diverged.docx', file_kind='docx',
                content_type='application/vnd.openxmlformats-officedocument.wordprocessingml.document',
                file_size=len(diverged), file_data=diverged, placeholders_json='["l_company","landlord_rep_name"]',
            )
            db.add(template); db.commit()
            with engine.begin() as conn:
                migrate._backfill_diverged_templates(conn)
            db.refresh(template)
            self.assertEqual(doc.extract_placeholders(template.file_data), ['landlord_rep_name'])
            self.assertEqual(template.placeholders_json, '["landlord_rep_name"]')
            self.assertEqual(template.file_size, len(template.file_data))
        engine.dispose()

    def test_parenthesized_company_template_names_detected_in_sample_and_audit(self):
        from app.template_sample import sample_agreement
        sample = sample_agreement('TNB-Surat Masuk Awal - Company (Owner) vs Company (Tenant)')
        self.assertEqual(sample.landlord_type, 'company')
        self.assertEqual(sample.tenant_type, 'company')
        values = doc.agreement_merge_values(sample)
        self.assertEqual(values['landlord_rep_ic'], 'SAMPLE-OWNER-IC')
        self.assertEqual(values['landlord_rep_name'], 'Alex Tan (Sample)')
        data = self.fixture('<w:p><w:r><w:t>{{landlord}} {{tenant}}</w:t></w:r></w:p>')
        audit = editor.audit(data, template_name='TNB-Surat Masuk Awal - Company (Owner) vs Company (Tenant)')
        self.assertEqual([w['field'] for w in audit['identity_warnings']], ['tenant', 'landlord'])

    def test_audit_distinguishes_custom_malformed_and_missing(self):
        data = self.fixture('<w:p><w:r><w:t>{{tenant_name}} {{name_1}} {{tenant_rental}} {{bad field}}</w:t></w:r></w:p>')
        agreement = models.Agreement(id=1, tenant_type='company', tenant_company='Example', tenant_rental=Decimal('0'))
        result = editor.audit(data, agreement)
        self.assertEqual(result['custom_fields'], ['name_1'])
        self.assertEqual(len(result['malformed_tags']), 1)
        self.assertEqual(result['missing_values'], [])
        agreement.tenant_company = None
        self.assertEqual(editor.audit(data, agreement)['missing_values'], ['tenant_name'])

    def test_preview_anchors_match_blocks_without_changing_text_or_styles(self):
        data = self.fixture('<w:p><w:pPr><w:jc w:val="center"/></w:pPr><w:r><w:rPr><w:b/></w:rPr><w:t>Title</w:t><w:br/><w:t>{{tenant_name}}</w:t></w:r></w:p><w:tbl><w:tr><w:tc><w:p><w:r><w:t>Table cell</w:t></w:r></w:p></w:tc></w:tr></w:tbl>')
        preview = editor.preview_document(data)
        self.assertEqual(editor.read_blocks(preview), editor.read_blocks(data))
        with zipfile.ZipFile(io.BytesIO(preview)) as archive:
            xml = archive.read('word/document.xml')
            for index in range(3): self.assertIn(f'w:name="merge_edit_{index}"'.encode(), xml)
            self.assertIn(b'<w:b/>', xml)
            self.assertIn(b'<w:jc w:val="center"/>', xml)
            self.assertIn(b'<w:tbl>', xml)
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            self.assertNotIn(b'merge_edit_', archive.read('word/document.xml'))

    def test_preview_route_does_not_write_draft_changes(self):
        engine = create_engine('sqlite:///:memory:')
        Base.metadata.create_all(engine)
        data = self.fixture('<w:p><w:r><w:t>{{tenant_name}}</w:t></w:r></w:p>')
        with Session(engine) as db:
            template = models.DocumentTemplate(name='Preview', file_name='preview.docx', file_kind='docx', content_type='application/vnd.openxmlformats-officedocument.wordprocessingml.document', file_size=len(data), file_data=data, placeholders_json='["tenant_name"]')
            db.add(template); db.commit()
            original_revision = editor.revision(data, template.name)
            request = schemas.TemplatePreviewRequest(revision=original_revision, changes={editor.read_blocks(data)[0]['id']: 'Edited {{tenant_company}}'})
            response = main.preview_template_document(template.id, request, db, None)
            self.assertEqual(response.status_code, 200)
            db.refresh(template)
            self.assertEqual(template.file_data, data)
            self.assertEqual(template.placeholders_json, '["tenant_name"]')
            request.revision = '0' * 64
            with self.assertRaises(HTTPException) as caught: main.preview_template_document(template.id, request, db, None)
            self.assertEqual(caught.exception.status_code, 409)
        engine.dispose()

    def test_sample_preview_uses_fictional_values_without_creating_records(self):
        from app.template_sample import sample_agreement
        values = doc.agreement_merge_values(sample_agreement('Company Owner and Company Tenant'))
        self.assertIn('Example Trading', values['tenant_name'])
        self.assertEqual(values['tenant'], '')
        self.assertEqual(values['tenant_outstanding'], 'RM 4,000.00')
        engine = create_engine('sqlite:///:memory:')
        Base.metadata.create_all(engine)
        data = self.fixture('<w:p><w:r><w:t>{{tenant_name}} {{tenant_rental}} {{custom_missing}}</w:t></w:r></w:p>')
        with Session(engine) as db:
            template = models.DocumentTemplate(name='Personal Tenant', file_name='sample.docx', file_kind='docx', content_type='application/vnd.openxmlformats-officedocument.wordprocessingml.document', file_size=len(data), file_data=data, placeholders_json='[]')
            db.add(template); db.commit()
            request = schemas.TemplatePreviewRequest(revision=editor.revision(data, template.name), use_sample=True)
            response = main.preview_template_document(template.id, request, db, None)
            import asyncio
            async def consume():
                return b''.join([chunk async for chunk in response.body_iterator])
            result = asyncio.run(consume())
            text = ' '.join(block['text'] for block in editor.read_blocks(result))
            self.assertIn('Jamie Lim (Sample)', text)
            self.assertIn('1,500', text)
            self.assertIn('{{custom_missing}}', text)
            self.assertEqual(db.query(models.Agreement).count(), 0)
            db.refresh(template)
            self.assertEqual(template.file_data, data)
            request.agreement_id = 1
            with self.assertRaises(HTTPException) as caught:
                main.preview_template_document(template.id, request, db, None)
            self.assertEqual(caught.exception.status_code, 422)
        engine.dispose()

    def test_company_variants_flag_personal_identity_fields(self):
        data = self.fixture('<w:p><w:r><w:t>{{tenant}} {{tenant_ic}} {{tenant_company}}</w:t></w:r></w:p>')
        result = editor.audit(data, template_name='Tenancy - Personal Owner and Company Tenant')
        self.assertEqual(result['status'], 'needs_review')
        self.assertEqual([warning['field'] for warning in result['identity_warnings']], ['tenant', 'tenant_ic'])
        self.assertEqual(editor.audit(data)['identity_warnings'], [])

    def test_rejects_invalid_block_and_control_characters(self):
        data = self.fixture('<w:p><w:r><w:t>Text</w:t></w:r></w:p>')
        key = editor.read_blocks(data)[0]['id']
        for changes in [{'invalid': 'x'}, {key: 'bad\x00'}, {key: '\ud800'}, {key: 'line\nbreak'}, {key: 'x' * 20001}]:
            with self.assertRaises(doc.TemplateValidationError): editor.edit_blocks(data, changes)

    def test_save_conflict_and_rescanned_metadata(self):
        engine = create_engine('sqlite:///:memory:')
        Base.metadata.create_all(engine)
        data = self.fixture('<w:p><w:r><w:t>{{name_1}}</w:t></w:r></w:p>')
        with Session(engine) as db:
            template = models.DocumentTemplate(name='Test', file_name='test.docx', file_kind='docx', content_type='application/vnd.openxmlformats-officedocument.wordprocessingml.document', file_size=len(data), file_data=data, placeholders_json='["name_1"]')
            db.add(template); db.commit()
            loaded = main.get_template_editor(template.id, None, db, None)
            patch_body = schemas.TemplateTextUpdate(name='Edited', revision=loaded['revision'], changes={loaded['blocks'][0]['id']: '{{tenant_company}}'})
            result = main.update_template_editor(template.id, patch_body, db, None)
            self.assertEqual(result['template']['custom_placeholders'], [])
            self.assertEqual(result['template']['placeholders'], ['tenant_company'])
            self.assertEqual(result['template']['name'], 'Edited')
            with self.assertRaises(HTTPException) as caught: main.update_template_editor(template.id, patch_body, db, None)
            self.assertEqual(caught.exception.status_code, 409)
            self.assertEqual(main.audit_document_templates(None, db, None)['templates'][0]['status'], 'mapped')
        engine.dispose()

    def test_template_category_defaults_and_custom_override(self):
        self.assertEqual(main._default_template_category('4. VA Room Tenancy Agreement (Platinum III-WZY)'), 'Tenancy')
        self.assertEqual(main._default_template_category('TENANCY AGREEMENT-Owner Company vs Tenant Personal'), 'Tenancy')
        self.assertEqual(main._default_template_category('TNB-Surat Masuk Awal - Company (Owner) vs Company (Tenant)'), 'TNB')
        self.assertEqual(main._default_template_category('PBA - Lost Deposit Receipt Letter'), 'PBA')
        self.assertEqual(main._default_template_category('Tenancy & Utilities - Company Tenant Authorisation'), 'Authorisation')

        engine = create_engine('sqlite:///:memory:')
        Base.metadata.create_all(engine)
        data = self.fixture('<w:p><w:r><w:t>{{tenant_name}}</w:t></w:r></w:p>')
        with Session(engine) as db:
            template = models.DocumentTemplate(
                name='4. VA Room Tenancy Agreement', file_name='room.docx', file_kind='docx',
                content_type='application/vnd.openxmlformats-officedocument.wordprocessingml.document',
                file_size=len(data), file_data=data, placeholders_json='["tenant_name"]',
            )
            db.add(template); db.commit()
            loaded = main.get_template_editor(template.id, None, db, None)
            self.assertEqual(loaded['template']['category'], 'Tenancy')
            patch_body = schemas.TemplateTextUpdate(
                name='4. VA Room Tenancy Agreement',
                category='Room Tenancy',
                revision=loaded['revision'],
                changes={},
            )
            updated = main.update_template_editor(template.id, patch_body, db, None)
            self.assertEqual(updated['template']['category'], 'Room Tenancy')
            self.assertNotEqual(updated['revision'], loaded['revision'])
            reloaded = main.get_template_editor(template.id, None, db, None)
            self.assertEqual(reloaded['template']['category'], 'Room Tenancy')
        engine.dispose()

    def test_room_no_and_amount_in_words_merge_fields(self):
        from datetime import date
        agreement = models.Agreement(
            id=7,
            room_no='PIII-3A',
            carplate='PNG 1234',
            start_date=date(2026, 1, 1),
            end_date=date(2027, 12, 31),
            tenant_rental=Decimal('300'),
            tenant_deposit=Decimal('1500.50'),
            tenant_utilities_deposit=Decimal('300'),
            tenant_key_deposit=Decimal('100'),
            tenant_booking_fee=Decimal('500'),
            tenant_agent_fee=Decimal('0'),
            tenant_stamping_fee=Decimal('120'),
        )
        values = doc.agreement_merge_values(agreement)
        self.assertEqual(values['room_no'], 'PIII-3A')
        self.assertEqual(values['carplate'], 'PNG 1234')
        self.assertEqual(values['car_plate'], 'PNG 1234')
        self.assertEqual(values['tenant_rental_words'], 'Three Hundred')
        self.assertEqual(values['tenant_deposit_words'], 'One Thousand Five Hundred And Cents Fifty')
        self.assertEqual(values['tenant_utilities_deposit_words'], 'Three Hundred')
        self.assertEqual(values['tenant_deposit_amount'], '1,500.50')
        self.assertEqual(values['tenant_utilities_deposit_amount'], '300.00')
        self.assertEqual(values['tenant_duration_years_words'], 'Two')
        self.assertEqual(values['tenant_duration_months_words'], 'Twenty Four')
        self.assertEqual(values['duration_m'], '24')
        self.assertEqual(values['deposit'], '1,500.50')
        self.assertEqual(values['acess_card_dpt'], '100.00')
        self.assertEqual(values['stamping_fee'], '120.00')
        self.assertEqual(doc.custom_placeholders(['duration_m', 'deposit', 'acess_card_dpt', 'stamping_fee', 'tenant_ic2']), [])
        self.assertEqual(main._clean_room_options([' PIII-3A ', 'pIII-3a', 'Room 1', '']), ['PIII-3A', 'Room 1'])

        legacy_doc = self.fixture(
            '<w:p><w:r><w:t>{{duration_m}} {{deposit}} {{acess_card_dpt}} {{stamping_fee}} {{tenant_ic2}}</w:t></w:r></w:p>'
        )
        canonical, changed = editor.canonicalize_alias_placeholders(legacy_doc)
        self.assertTrue(changed)
        self.assertEqual(
            doc.extract_placeholders(canonical),
            ['tenant_deposit_amount', 'tenant_duration_months', 'tenant_ic', 'tenant_key_deposit_amount', 'tenant_stamping_fee_amount'],
        )
        _, changed_again = editor.canonicalize_alias_placeholders(canonical)
        self.assertFalse(changed_again)
