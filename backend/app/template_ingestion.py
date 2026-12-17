"""Bounded, structural import repair. Never executes Word field instructions."""
from __future__ import annotations

import io
import os
import re
import signal
import shutil
import subprocess
import sys
import tempfile
import threading
import zipfile
from collections import Counter
from pathlib import Path
from xml.dom import Node, minidom

from app import document_templates as d

_CONVERSION_LOCK = threading.Lock()
_QUOTE_TRANSLATION = str.maketrans({'“': '"', '”': '"', '„': '"', '‘': "'", '’': "'", '\u00a0': ' '})
_W = 'http://schemas.openxmlformats.org/wordprocessingml/2006/main'


def _word(node, name=None):
    return node.nodeType == Node.ELEMENT_NODE and node.namespaceURI in d._WORD_NAMESPACES and (name is None or node.localName == name)


def _elements(node):
    for child in node.childNodes:
        if child.nodeType == Node.ELEMENT_NODE:
            yield child
            yield from _elements(child)


def _text(node):
    return ''.join(c.data for c in node.childNodes if c.nodeType in (Node.TEXT_NODE, Node.CDATA_SECTION_NODE))


def _set_text(node, value):
    for child in list(node.childNodes):
        node.removeChild(child)
    node.appendChild(node.ownerDocument.createTextNode(value))


def _attribute(node, name):
    for namespace in d._WORD_NAMESPACES:
        if node.hasAttributeNS(namespace, name):
            return node.getAttributeNS(namespace, name)
    return ''


def _instruction(code):
    """Repair only punctuation with a unique interpretation under the field grammar."""
    normalized = code.translate(_QUOTE_TRANSLATION).strip()
    if not d._is_safe_word_field_instruction(normalized):
        # A missing final quote is recoverable only for the terminal date-format
        # switch. Re-parse the entire instruction; never discard trailing code.
        if normalized.count('"') % 2 and re.search(rf'\\@\s*"{d._DATE_FORMAT_BODY}$', normalized, re.IGNORECASE):
            candidate = normalized + '"'
            if d._is_safe_word_field_instruction(candidate):
                normalized = candidate
    if not d._is_safe_word_field_instruction(normalized):
        kind = re.match(r'\s*([A-Za-z]+)', code)
        label = kind[1][:32] if kind else 'unrecognized'
        raise d.TemplateValidationError(
            f'Cannot automatically repair {label} field: unsupported, ambiguous, or active instruction. '
            'Review this field in Word; no document text was guessed.'
        )
    return normalized, d._native_merge_key(normalized)


def _repair_story(xml, part_name):
    root = d._parse_xml(xml, part_name)
    stack = [(root, 0)]
    while stack:
        element, depth = stack.pop()
        if depth > 128:
            raise d.TemplateValidationError(f'{part_name}: XML nesting is too deep to repair safely.')
        stack.extend((child, depth + 1) for child in element)
    doc = minidom.parseString(xml)
    nodes = list(_elements(doc))
    fields = []
    current = None
    simple_descendants = set()
    for n in nodes:
        if not _word(n):
            continue
        if n.localName == 'fldSimple':
            if current is not None or n in simple_descendants:
                raise d.TemplateValidationError(f'{part_name}: nested Word fields require review.')
            descendants = list(_elements(n))
            if any(_word(c) and c.localName in {'drawing', 'pict', 'object'} for c in descendants):
                raise d.TemplateValidationError(f'{part_name}: embedded content inside a field requires review.')
            if any(_word(c) and c.localName in {'fldSimple', 'fldChar', 'instrText'} for c in descendants):
                raise d.TemplateValidationError(f'{part_name}: nested Word fields require review.')
            simple_descendants.update(descendants)
            fields.append({'simple': n, 'code': _attribute(n, 'instr'), 'texts': [c for c in descendants if _word(c, 't')], 'instructions': [], 'controls': []})
        elif n.localName == 'fldChar':
            kind = _attribute(n, 'fldCharType').casefold()
            if kind == 'begin' and current is None:
                current = {'simple': None, 'code': '', 'texts': [], 'instructions': [], 'controls': [n], 'separated': False}
            elif kind == 'separate' and current is not None and not current['separated']:
                current['separated'] = True
                current['controls'].append(n)
            elif kind == 'end' and current is not None:
                current['controls'].append(n)
                fields.append(current)
                current = None
            else:
                raise d.TemplateValidationError(f'{part_name}: nested or mismatched Word field controls require review.')
        elif n.localName == 'instrText':
            if current is None or current['separated']:
                raise d.TemplateValidationError(f'{part_name}: orphaned Word field instruction requires review.')
            current['code'] += _text(n)
            current['instructions'].append(n)
        elif current is not None:
            if n.localName in {'drawing', 'pict', 'object'}:
                raise d.TemplateValidationError(f'{part_name}: embedded content inside a field requires review.')
            if n.localName == 't':
                if not current['separated']:
                    raise d.TemplateValidationError(f'{part_name}: ambiguous text inside a Word field instruction.')
                current['texts'].append(n)
    if current is not None:
        raise d.TemplateValidationError(f'{part_name}: incomplete Word field; no missing boundary was guessed.')
    if len(fields) > d.MAX_PLACEHOLDER_OCCURRENCES:
        raise d.TemplateValidationError('The Word template contains too many fields.')
    issues = []
    for field in fields:
        try:
            field['normalized'], field['key'] = _instruction(field['code'])
        except d.TemplateValidationError as exc:
            if str(exc) not in issues:
                issues.append(str(exc))
    if issues:
        raise d.TemplateValidationError(f'{part_name}: ' + ' '.join(issues[:5]))
    changes = Counter()
    changed = bool(fields) and any(_word(n) and n.prefix != 'w' for n in nodes)
    if changed:
        changes['Normalized Word field namespace encoding'] += 1
    for field in fields:
        normalized, key = field['normalized'], field['key']
        if normalized != field['code'].strip():
            changes['Normalized Word field quotes and formatting'] += 1
        if key:
            value = '{{' + key + '}}'
            texts = field['texts']
            if texts:
                for i, text in enumerate(texts):
                    _set_text(text, value if i == 0 else '')
            else:
                text = doc.createElementNS(_W, 'w:t')
                _set_text(text, value)
                if field['simple'] is not None:
                    run = doc.createElementNS(_W, 'w:r')
                    run.appendChild(text)
                    field['simple'].appendChild(run)
                elif field['instructions']:
                    instruction = field['instructions'][0]
                    instruction.parentNode.insertBefore(text, instruction)
                else:
                    raise d.TemplateValidationError(f'{part_name}: merge field has no usable text position.')
            for n in field['instructions'] + field['controls']:
                n.parentNode.removeChild(n)
            if field['simple'] is not None:
                node = field['simple']
                for child in list(node.childNodes):
                    node.parentNode.insertBefore(child, node)
                node.parentNode.removeChild(node)
            changes['Converted native merge fields to library placeholders and removed cached values'] += 1
            changed = True
        elif normalized != field['code'].strip():
            if field['simple'] is not None:
                field['simple'].setAttributeNS(_W, 'w:instr', normalized)
            else:
                for i, n in enumerate(field['instructions']):
                    _set_text(n, normalized if i == 0 else ' ')
            changed = True
    if not changed:
        return xml, changes
    # Keep namespaces and layout nodes; normalize only Word prefixes because the
    # existing merge renderer deliberately recognizes the canonical w: encoding.
    word_namespace = next((n.namespaceURI for n in nodes if _word(n)), _W)
    doc.documentElement.setAttribute('xmlns:w', word_namespace)
    for n in list(_elements(doc)):
        if _word(n):
            doc.renameNode(n, word_namespace, 'w:' + n.localName)
        for attr in list(n.attributes.values()):
            if attr.namespaceURI in d._WORD_NAMESPACES:
                value, name = attr.value, attr.localName
                n.removeAttributeNode(attr)
                n.setAttributeNS(word_namespace, 'w:' + name, value)
    return doc.toxml(encoding='utf-8'), changes


def _convert_legacy(data):
    if not data.startswith(b'\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1'):
        raise d.TemplateValidationError('This is not a readable legacy Word .doc file. Save it as .docx in Word.')
    import olefile
    try:
        with olefile.OleFileIO(io.BytesIO(data)) as compound:
            names = compound.listdir()
            if any(any(part.casefold() in {'macros', 'vba', '_vba_project', 'objectpool', 'encryptedpackage', 'encryptioninfo'} for part in name) for name in names):
                raise d.TemplateValidationError('The legacy Word file contains macros, embedded objects, or encryption and requires review.')
            if not compound.exists('WordDocument'):
                raise d.TemplateValidationError('This compound file is not a Word document.')
            if sum(compound.get_size(name) for name in names) > d.MAX_UNCOMPRESSED_BYTES:
                raise d.TemplateValidationError('The expanded legacy Word file is too large.')
            header = compound.openstream('WordDocument').read(12)
            if len(header) < 12 or int.from_bytes(header[10:12], 'little') & 0x8100:
                raise d.TemplateValidationError('The legacy Word file is encrypted. Save an unlocked .docx copy in Word.')
    except (OSError, IOError, ValueError) as exc:
        if isinstance(exc, d.TemplateValidationError):
            raise
        raise d.TemplateValidationError('The legacy Word container is damaged. Save a new .docx copy in Word.') from exc
    executable = shutil.which('libreoffice') or shutil.which('soffice')
    if not executable or sys.platform != 'linux':
        raise d.TemplateValidationError('Legacy Word conversion is unavailable on this server. Save the file as .docx in Word.')
    if not _CONVERSION_LOCK.acquire(blocking=False):
        raise d.TemplateValidationError('The Word converter is busy. Please retry this file shortly.')
    try:
        with tempfile.TemporaryDirectory(prefix='word-import-') as folder:
            root = Path(folder)
            source = root / 'source.doc'
            source.write_bytes(data)
            # Dedicated profile: do not execute macros or refresh external links.
            profile = root / 'profile' / 'user'
            profile.mkdir(parents=True)
            (profile / 'registrymodifications.xcu').write_text('''<?xml version="1.0" encoding="UTF-8"?>
<oor:items xmlns:oor="http://openoffice.org/2001/registry">
<item oor:path="/org.openoffice.Office.Common/Security/Scripting"><prop oor:name="MacroSecurityLevel" oor:op="fuse"><value>3</value></prop></item>
<item oor:path="/org.openoffice.Office.Writer/Content/Update"><prop oor:name="Link" oor:op="fuse"><value>2</value></prop><prop oor:name="Field" oor:op="fuse"><value>false</value></prop></item>
</oor:items>''')
            env = {'PATH': '/usr/bin:/bin', 'HOME': folder, 'TMPDIR': folder, 'LANG': 'C.UTF-8'}
            worker = str(Path(__file__).with_name('word_converter_worker.py'))
            try:
                process = subprocess.Popen(
                    [sys.executable, worker, executable, folder], cwd=folder, env=env,
                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    start_new_session=True,
                )
                returncode = process.wait(timeout=40)
            except subprocess.TimeoutExpired:
                os.killpg(process.pid, signal.SIGKILL)
                process.wait()
                raise d.TemplateValidationError('Legacy Word conversion timed out. Save the file as .docx in Word.') from None
            output = root / 'source.docx'
            if returncode == 78:
                raise d.TemplateValidationError('The secure Word converter is unavailable on this server. Please contact the administrator or save a .docx copy in Word.')
            if returncode or not output.is_file():
                raise d.TemplateValidationError('Legacy Word conversion failed or the document is password-protected. Save an unlocked .docx copy in Word.')
            if output.stat().st_size > d.MAX_TEMPLATE_BYTES:
                raise d.TemplateValidationError('The converted Word file exceeds the 15 MB limit.')
            return output.read_bytes()
    finally:
        _CONVERSION_LOCK.release()


def prepare_template(data: bytes, filename: str) -> tuple[bytes, list[str]]:
    """Inspect -> repair unambiguous structures -> validate -> return for storage."""
    if not data or len(data) > d.MAX_TEMPLATE_BYTES:
        raise d.TemplateValidationError('Word templates must contain data and be 15 MB or smaller.')
    changes = Counter()
    if filename.casefold().endswith('.doc'):
        data = _convert_legacy(data)
        changes['Converted legacy Word .doc to .docx'] += 1
    sanitized = d.sanitize_docx(data)
    if sanitized != data:
        changes['Removed stale mail-merge data-source connections'] += 1
    # Full package/security preflight except field grammar, which is inspected
    # structurally below. Final validation has no exceptions or repair flags.
    d.validate_docx(sanitized, _check_fields=False)
    output = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(sanitized)) as source, zipfile.ZipFile(output, 'w', zipfile.ZIP_DEFLATED) as target:
        for info in source.infolist():
            xml = source.read(info)
            if d._DOCUMENT_PART_RE.match(d._normalized_package_path(info.filename)):
                xml, repaired = _repair_story(xml, info.filename)
                changes.update(repaired)
            target.writestr(info, xml)
    result = output.getvalue()
    d.validate_docx(result)
    return result, [f'{message} ({count})' for message, count in changes.items()]
