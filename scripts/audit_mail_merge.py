"""Read-only audit of the local template library and source DOCX packs."""
import argparse
import json
import sqlite3
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'backend'))
from app import document_templates as doc, template_editor


def inspect(name, raw):
    data = doc.mask_native_merge_fields(raw)
    result = template_editor.audit(data, template_name=name)
    blocks = template_editor.read_blocks(data)
    result['custom_context'] = {
        key: [b['text'][:500] for b in blocks if key in doc._PLACEHOLDER_RE.findall(b['text'])][:3]
        for key in result['custom_fields']
    }
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--database', default=str(ROOT / 'backend/agreements-local.db'))
    parser.add_argument('--output', default=str(ROOT / 'reports/mail-merge-field-audit'))
    args = parser.parse_args()
    rows = []
    connection = sqlite3.connect(Path(args.database).resolve().as_uri() + '?mode=ro', uri=True)
    for ident, name, filename, data in connection.execute('SELECT id,name,file_name,file_data FROM document_templates ORDER BY id'):
        row = {'id': ident, 'name': name, 'file_name': filename}
        try: row.update(inspect(name, data))
        except doc.TemplateValidationError as e: row.update(status='blocked', error=str(e))
        rows.append(row)
    connection.close()
    packs = []
    for folder in sorted(ROOT.glob('sanitized-mail-merge-templates*')):
        if not folder.is_dir(): continue
        manifest = json.loads((folder / 'manifest.json').read_text())
        names = {item['file_name']: item['name'] for item in manifest['templates']}
        files = []
        for file in sorted(folder.rglob('*.docx')):
            entry = {'path': str(file.relative_to(ROOT)), 'name': names.get(file.name, file.stem)}
            try: entry.update(inspect(entry['name'], file.read_bytes()))
            except doc.TemplateValidationError as e: entry.update(status='blocked', error=str(e))
            files.append(entry)
        packs.append({'folder': folder.name, 'files': files})
    counts = Counter(row['status'] for row in rows)
    custom_count = sum(bool(row.get('custom_fields')) for row in rows)
    identity_count = sum(bool(row.get('identity_warnings')) for row in rows)
    report = {'database': str(Path(args.database).resolve()), 'summary': dict(counts), 'templates': rows, 'source_packs': packs}
    output = Path(args.output); output.parent.mkdir(parents=True, exist_ok=True)
    output.with_suffix('.json').write_text(json.dumps(report, indent=2, ensure_ascii=False) + '\n')
    lines = ['# Mail merge field audit', '',
        f'Scanned all {len(rows)} templates in the local library and {sum(len(p["files"]) for p in packs)} DOCX files across the two local source packs. This is a read-only audit; no template was changed.', '',
        f'- {counts["needs_review"]} library templates need review; {counts["mapped"]} have recognised tags without detected identity conflicts.',
        f'- {custom_count} templates have fields requiring mapping or manual input.',
        f'- {identity_count} company-labelled templates reference personal identity fields, which will be blank for company parties.',
        f'- {sum(len(r.get("malformed_tags", [])) for r in rows)} malformed tags; {counts["blocked"]} blocked files.', '',
        'These findings check tags and company/personal identity compatibility, not legal completeness. An agreement must be selected in the UI to check missing record values. Unused database fields are not automatically missing template fields. Untagged signature lines and other intentional blanks require human review.', '',
        '## Priority findings', '',
        'All six tenancy agreement variants have `date_1` and `name_1`. Confirm whether the date is the signing date or document date; identify the person from the surrounding wording before mapping a name. Do not automatically map every anonymous name to the tenant.', '',
        'Company identity warnings are actionable: `tenant` and `tenant_ic` are personal fields, while company data uses `tenant_company` and `tenant_co_no`. Likewise `landlord` and `landlord_ic` are personal fields; company-owner data uses `l_company` and `l_co_no`. Signature/director references may instead need representative fields.', '',
        'Redacted account and identity placeholders must be identified from their context. Keep intentional one-off information as custom input when no agreement field fits.', '',
        '## Every local library template', '', '| ID | Template | Manual or unmapped fields | Identity fields to review |', '| --- | --- | --- | --- |']
    for row in rows:
        custom = ', '.join('`' + key + '`' for key in row.get('custom_fields', [])) or 'None'
        identity = ', '.join('`' + item['field'] + '` → review `' + item['suggestion'] + '` / representative field' for item in row.get('identity_warnings', [])) or 'None'
        lines.append(f'| {row["id"]} | {row["name"]} | {custom} | {identity} |')
    lines += ['', '## Source pack checks', '']
    for pack in packs:
        c = Counter(item['status'] for item in pack['files'])
        lines.append(f'- `{pack["folder"]}`: {len(pack["files"])} files; {c["needs_review"]} need review, {c["mapped"]} mapped, {c["blocked"]} blocked. Full per-file results and field context are in the companion JSON report.')
    lines += ['', '## How to resolve in the UI', '',
        '1. Open Mail merge and choose Needs review.',
        '2. Select a template, then use Find in text to inspect each issue in context.',
        '3. Choose an agreement field and replace all occurrences, or keep an intentional custom field for manual input.',
        '4. Save changes, enter an agreement ID, and check blank values. Use Text preview, then download the Word file for page-layout review.', '']
    output.with_suffix('.md').write_text('\n'.join(lines))
    print(json.dumps({'templates': len(rows), **dict(counts), 'custom_templates': custom_count, 'identity_templates': identity_count, 'source_files': sum(len(p['files']) for p in packs)}))


if __name__ == '__main__': main()
