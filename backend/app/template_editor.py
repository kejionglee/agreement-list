"""Bounded, formatting-preserving text editing and field inspection for DOCX."""
from __future__ import annotations

import hashlib
import io
import re
import zipfile
from difflib import SequenceMatcher

from app import document_templates as doc

MAX_BLOCKS = 4000
MAX_BLOCK_CHARS = 20000
# Deliberately keep tabs, line breaks, drawings and Word layout outside edits.
_BOUNDARY = re.compile(rb'<w:(?:tab|br|cr)\b[^>]*?/\s*>')
_PARAGRAPH = re.compile(rb'</?w:p\b[^>]*>')
_ALT_TAG = re.compile(rb'</?(?:[A-Za-z_][A-Za-z0-9_.-]*:)?(AlternateContent|Choice|Fallback)\b[^>]*>')
_COMPANY_TENANT_RE = re.compile(r'\bcompany\s*\(?\s*tenant\s*\)?\b', re.IGNORECASE)
_COMPANY_OWNER_RE = re.compile(r'\bcompany\s*\(?\s*(?:owner|landlord)\s*\)?\b', re.IGNORECASE)


def revision(data: bytes, name: str, category: str = "") -> str:
    payload = name.encode() + b'\0' + (category.encode() + b'\0' if category else b'') + data
    return hashlib.sha256(payload).hexdigest()


def _paragraph_spans(xml: bytes):
    """Return every w:p span as (start, end, direct_child_p_spans) in document order."""
    stack = []
    paragraphs = []
    for match in _PARAGRAPH.finditer(xml):
        tag = match.group()
        if tag.startswith(b'</'):
            if stack:
                start, children = stack.pop()
                end = match.end()
                paragraphs.append((start, end, children))
                if stack:
                    stack[-1][1].append((start, end))
        elif not tag.endswith(b'/>'):
            stack.append((match.start(), []))
    paragraphs.sort(key=lambda item: item[0])
    return paragraphs


def _raw_segments(xml: bytes):
    """Yield direct text segments for every paragraph, including outer paragraphs that hold floating text boxes."""
    segments = []
    for p_start, p_end, children in _paragraph_spans(xml):
        cursor = p_start
        regions = []
        for c_start, c_end in sorted(children):
            if cursor < c_start:
                regions.append((cursor, c_start))
            cursor = max(cursor, c_end)
        if cursor < p_end:
            regions.append((cursor, p_end))
        for reg_start, reg_end in regions:
            seg_cursor = reg_start
            for boundary in _BOUNDARY.finditer(xml, reg_start, reg_end):
                if seg_cursor < boundary.start():
                    segments.append((p_start, seg_cursor, boundary.start()))
                seg_cursor = boundary.end()
            if seg_cursor < reg_end:
                segments.append((p_start, seg_cursor, reg_end))
    segments.sort(key=lambda item: item[1])
    raw = []
    for p_start, start, end in segments:
        fragment = xml[start:end]
        nodes = list(doc._TEXT_RE.finditer(fragment))
        if not nodes:
            continue
        text = ''.join(doc._decode_xml_text(node.group('content')) for node in nodes)
        raw.append({'p_start': p_start, 'start': start, 'end': end, 'nodes': nodes, 'text': text})
    return raw


def _alternate_content_pairs(xml: bytes):
    """Return (choice_span, fallback_span) for each mc:AlternateContent with both branches."""
    ac_stack = []
    branch_stack = []
    pairs = []
    for match in _ALT_TAG.finditer(xml):
        tag = match.group()
        kind = match.group(1)
        is_close = tag.startswith(b'</')
        is_self = tag.endswith(b'/>')
        if kind == b'AlternateContent':
            if is_close:
                if ac_stack:
                    item = ac_stack.pop()
                    if item['choice'] and item['fallback']:
                        pairs.append((item['choice'], item['fallback']))
            elif not is_self:
                ac_stack.append({'depth': len(ac_stack), 'choice': None, 'fallback': None})
        elif ac_stack:
            key = 'choice' if kind == b'Choice' else 'fallback'
            if is_close:
                if branch_stack and branch_stack[-1][0] == key:
                    _, b_start, ac_item = branch_stack.pop()
                    if ac_item[key] is None:
                        ac_item[key] = (b_start, match.end())
            elif not is_self:
                branch_stack.append((key, match.start(), ac_stack[-1]))
    return pairs


def _blocks(xml: bytes, part: str):
    raw = _raw_segments(xml)
    paired_with = {}
    absorbed = set()
    for (c_start, c_end), (f_start, f_end) in _alternate_content_pairs(xml):
        c_idxs = [i for i, seg in enumerate(raw) if i not in absorbed and i not in paired_with and c_start <= seg['start'] and seg['end'] <= c_end]
        f_idxs = [i for i, seg in enumerate(raw) if i not in absorbed and i not in paired_with and f_start <= seg['start'] and seg['end'] <= f_end]
        if c_idxs and len(c_idxs) == len(f_idxs):
            for c_idx, f_idx in zip(c_idxs, f_idxs):
                paired_with[c_idx] = f_idx
                absorbed.add(f_idx)
    index = 0
    for i, seg in enumerate(raw):
        if i in absorbed:
            continue
        if i in paired_with:
            fallback_seg = raw[paired_with[i]]
            targets = [seg, fallback_seg]
            display_text = fallback_seg['text']
        else:
            targets = [seg]
            display_text = seg['text']
        yield {'id': f'{part}:{index}', 'part': part, 'text': display_text}, targets
        index += 1


def read_blocks(data: bytes) -> list[dict]:
    doc.validate_docx(data)
    blocks = []
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        for info in archive.infolist():
            if doc._DOCUMENT_PART_RE.match(info.filename):
                for block, *_ in _blocks(archive.read(info), info.filename):
                    if len(block['text']) > MAX_BLOCK_CHARS:
                        raise doc.TemplateValidationError('A text section is too long for the editor. Edit this file in Word.')
                    blocks.append(block)
                    if len(blocks) > MAX_BLOCKS:
                        raise doc.TemplateValidationError('This document has too many text sections for the editor. Edit this file in Word.')
    return blocks


def _edit_fragment(fragment: bytes, nodes, replacement: str) -> bytes:
    texts = [doc._decode_xml_text(node.group('content')) for node in nodes]
    original = ''.join(texts)
    lengths = [len(text) for text in texts]
    # Keep the run formatting of unchanged characters; new text inherits the
    # run at its insertion point. Reverse edits leave original offsets stable.
    for op, a, b, c, d in reversed(SequenceMatcher(None, original, replacement, autojunk=True).get_opcodes()):
        if op == 'equal':
            continue
        if a == b:
            if a == len(original):
                i, offset = len(texts) - 1, len(texts[-1])
            else:
                i, offset = doc._locate_text_node(lengths, a)
            texts[i] = texts[i][:offset] + replacement[c:d] + texts[i][offset:]
        else:
            i, offset = doc._locate_text_node(lengths, a)
            j, finish = doc._locate_text_node(lengths, b - 1)
            tail = texts[j][finish + 1:]
            texts[i] = texts[i][:offset] + replacement[c:d]
            if i == j:
                texts[i] += tail
            else:
                for k in range(i + 1, j):
                    texts[k] = ''
                texts[j] = tail
    for node, value in reversed(list(zip(nodes, texts))):
        whole = node.group()
        opening = whole[:whole.find(b'>') + 1]
        if b'xml:space=' not in opening:
            opening = opening[:-1] + b' xml:space="preserve">'
        new = opening + doc._encode_xml_text(value) + b'</w:t>'
        fragment = fragment[:node.start()] + new + fragment[node.end():]
    return fragment


def edit_blocks(data: bytes, changes: dict[str, str]) -> bytes:
    existing = {block['id']: block for block in read_blocks(data)}
    if set(changes) - existing.keys():
        raise doc.TemplateValidationError('A text section no longer exists. Reload the template before editing.')
    if len(changes) > MAX_BLOCKS or sum(len(v) for v in changes.values()) > 500000:
        raise doc.TemplateValidationError('Too much text was changed in one save.')
    for value in changes.values():
        if len(value) > MAX_BLOCK_CHARS or any(ord(c) < 32 or 0xD800 <= ord(c) <= 0xDFFF or ord(c) in (0xFFFE, 0xFFFF) for c in value):
            raise doc.TemplateValidationError('Text sections must be single lines, at most 20,000 characters. Existing Word line breaks are preserved.')
    output = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(data)) as source, zipfile.ZipFile(output, 'w', zipfile.ZIP_DEFLATED) as target:
        for info in source.infolist():
            xml = source.read(info)
            if doc._DOCUMENT_PART_RE.match(info.filename):
                pending = []
                for block, targets in _blocks(xml, info.filename):
                    value = changes.get(block['id'])
                    if value is not None:
                        for target_seg in targets:
                            if value != target_seg['text']:
                                pending.append((target_seg['start'], target_seg['end'], target_seg['nodes'], value))
                for start, end, nodes, value in sorted(pending, key=lambda item: item[0], reverse=True):
                    xml = xml[:start] + _edit_fragment(xml[start:end], nodes, value) + xml[end:]
            target.writestr(info, xml)
    result = output.getvalue()
    doc.validate_docx(result)
    doc.extract_placeholders(result)
    return result


def sync_alternate_content(data: bytes) -> tuple[bytes, bool]:
    """Sync mc:Choice text boxes to match mc:Fallback when an older browser edit diverged them."""
    doc.validate_docx(data)
    changed = False
    output = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(data)) as source, zipfile.ZipFile(output, 'w', zipfile.ZIP_DEFLATED) as target:
        for info in source.infolist():
            xml = source.read(info)
            if doc._DOCUMENT_PART_RE.match(info.filename):
                pending = []
                for _, targets in _blocks(xml, info.filename):
                    if len(targets) == 2 and targets[0]['text'] != targets[1]['text']:
                        choice_seg, fallback_seg = targets
                        pending.append((choice_seg['start'], choice_seg['end'], choice_seg['nodes'], fallback_seg['text']))
                if pending:
                    changed = True
                    for start, end, nodes, value in sorted(pending, key=lambda item: item[0], reverse=True):
                        xml = xml[:start] + _edit_fragment(xml[start:end], nodes, value) + xml[end:]
            target.writestr(info, xml)
    if not changed:
        return data, False
    result = output.getvalue()
    doc.validate_docx(result)
    return result, True


def canonicalize_alias_placeholders(data: bytes) -> tuple[bytes, bool]:
    """Rewrite legacy alias placeholders (e.g. {{deposit}}) to canonical merge keys."""
    doc.validate_docx(data)
    changes = {}
    for block in read_blocks(data):
        updated = doc._PLACEHOLDER_RE.sub(
            lambda m: '{{' + doc._NATIVE_FIELD_ALIASES.get(m.group(1).casefold(), m.group(1)) + '}}',
            block['text'],
        )
        if updated != block['text']:
            changes[block['id']] = updated
    if not changes:
        return data, False
    return edit_blocks(data, changes), True


def audit(data: bytes, agreement=None, template_name: str = "") -> dict:
    blocks = read_blocks(data)
    placeholders = doc.extract_placeholders(data)
    custom = doc.custom_placeholders(placeholders)
    malformed = []
    for block in blocks:
        remaining = doc._PLACEHOLDER_RE.sub('', block['text'])
        if '{{' in remaining or '}}' in remaining:
            malformed.append({'block_id': block['id'], 'text': block['text'][:240]})
    values = doc.agreement_merge_values(agreement) if agreement is not None else None
    missing = sorted(key for key in placeholders if key not in custom and values is not None and not values.get(key, '').strip())
    occurrences = {key: [] for key in placeholders}
    for block in blocks:
        for key in set(doc._PLACEHOLDER_RE.findall(block['text'])):
            occurrences[key].append(block['id'])
    identity_warnings = []
    for pattern, company_label, pairs in (
        (_COMPANY_TENANT_RE, 'company tenant', [('tenant', 'tenant_company'), ('tenant_ic', 'tenant_co_no')]),
        (_COMPANY_OWNER_RE, 'company owner', [('landlord', 'l_company'), ('landlord_ic', 'l_co_no')]),
    ):
        if pattern.search(template_name):
            for field, suggestion in pairs:
                if field in placeholders:
                    identity_warnings.append({'field': field, 'suggestion': suggestion,
                        'reason': f'This is labelled for a {company_label}, but {field} is a personal field and is blank for companies. Review the company or representative field.'})
    return {
        'identity_warnings': identity_warnings,
        'placeholders': placeholders, 'custom_fields': custom,
        'malformed_tags': malformed, 'missing_values': missing,
        'no_fields': not placeholders, 'occurrences': occurrences,
        'status': 'needs_review' if custom or malformed or missing or identity_warnings or not placeholders else 'mapped',
        'agreement_id': agreement.id if agreement is not None else None,
    }


def preview_document(data: bytes) -> bytes:
    """Add transient paragraph anchors for the formatted browser canvas only.

    These bookmarks never enter a saved template or generated download.
    Each anchor points to the matching existing text block, without rewriting
    paragraph styles, text runs, images, headers, or tables.
    """
    read_blocks(data)
    result = io.BytesIO()
    block_index = 0
    next_anchor_id = 0
    with zipfile.ZipFile(io.BytesIO(data)) as source, zipfile.ZipFile(result, 'w', zipfile.ZIP_DEFLATED) as target:
        for info in source.infolist():
            xml = source.read(info)
            if doc._DOCUMENT_PART_RE.match(info.filename):
                marks_by_pos: dict[int, list[bytes]] = {}
                for _, targets in _blocks(xml, info.filename):
                    for target_seg in targets:
                        position = xml.find(b'>', target_seg['p_start']) + 1
                        anchor_id = 1000000 + next_anchor_id
                        next_anchor_id += 1
                        marks_by_pos.setdefault(position, []).append(
                            f'<w:bookmarkStart w:id="{anchor_id}" w:name="merge_edit_{block_index}"/><w:bookmarkEnd w:id="{anchor_id}"/>'.encode()
                        )
                    block_index += 1
                for position in sorted(marks_by_pos, reverse=True):
                    xml = xml[:position] + b''.join(marks_by_pos[position]) + xml[position:]
            target.writestr(info, xml)
    rendered = result.getvalue()
    doc.validate_docx(rendered)
    return rendered
