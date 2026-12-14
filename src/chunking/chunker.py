"""Segmentação estrutural sem overlap; tokenizer BERT exclusivamente offline."""

from __future__ import annotations

from dataclasses import dataclass
import math
import re


class TokenCounter:
    def __init__(self, tokenizer=None, *, offline=True):
        self.tokenizer = tokenizer
        if tokenizer is None and offline:
            try:
                from transformers import AutoTokenizer
                self.tokenizer = AutoTokenizer.from_pretrained('bert-base-uncased', local_files_only=True)
            except (ImportError, OSError, ValueError):
                pass
        self.method = 'bert-base-uncased:offline' if self.tokenizer is not None else 'ceil(words*1.35)'

    def __call__(self, text):
        if self.tokenizer is not None:
            return len(self.tokenizer.encode(text, add_special_tokens=True, truncation=False, verbose=False))
        return math.ceil(len(text.split()) * 1.35)


@dataclass
class ChunkResult:
    passages: list[dict]
    full_text: str
    structure_fallback: bool
    source_format: str


def clean_text(text: str) -> str:
    text = text.replace('\x00', '').replace('\\r\\n','\n').replace('\\n','\n').replace('\\t','\t')
    text = text.replace('\r\n', '\n').replace('\r', '\n')
    fr = bool(re.search(r'\[Federal Register Volume|\[FR Doc|Federal Register\s*/\s*Vol\.', text, re.I))
    department = re.search(r'(?m)^DEPARTMENT OF [A-Z ]+\s*$',text) if fr else None
    if department: text=text[department.start():]
    lines = []
    online = False
    for line in text.splitlines():
        stripped = line.strip()
        if fr:
            if stripped.startswith('From the Federal Register Online'):
                online = ']' not in stripped
                continue
            if online:
                if ']' in stripped:
                    online = False
                continue
            if re.match(r'^(?:\[Federal Register Volume|\[(?:Rules and Regulations|Proposed Rules|Notices|Pages?\b|FR Doc\b)|\[\[Page\b|BILLING CODE\b|Federal Register\s*/\s*Vol\.)', stripped, re.I):
                continue
            if re.fullmatch(r'[=_-]{4,}', stripped) or stripped in ('www.gpo.gov', 'www.govinfo.gov', ']'):
                continue
        lines.append(line.rstrip())
    return '\n'.join(lines).strip()


def plain(value):
    return isinstance(value, str) and value.strip() and not value.lstrip().startswith(('http://', 'https://'))


LETTER = re.compile(r'(?m)^[ \t]*\(([a-z])\)[ \t]+')
NUMBERED = re.compile(r'(?m)^[ \t]*(?:(?i:CHAPTER|SECTION|PART)\s+(\d+(?:\.\d+)*|[A-Z])\b[^\n]*|'
                      r'(\d+(?:[.-]\d+)*)[.)][ \t]+[^\n]*|'
                      r'(\d{1,2}(?:[.-]\d+)*)[ \t]+(?!(?i:CFR|FR)\b)(?=[A-Z])[^\n]*)')
SC_BODY = re.compile(r'(?im)^\s*(?:the\s+)?(?:proposed\s+)?special conditions?\s*:?\s*$')
PROPOSED = re.compile(r'(?im)^\s*(?:the\s+)?proposed (?:amendments|rules?)\s*:?\s*$')
PROPOSED_SECTION = re.compile(r'(?m)^[ \t]*(?:§\s*|Sec\.\s*)(\d{1,3}\.\d+)\b')


def segments(text, pattern, base, kind, prefix_kind='header'):
    matches = list(pattern.finditer(text))
    if pattern is LETTER:
        outer=[];previous=None
        for i,match in enumerate(matches):
            label=match.group(1)
            following=text[match.end():matches[i+1].start() if i+1<len(matches) else len(text)]
            roman_subitem=(label in 'ivxl' and previous is not None and label!=previous
                           and ord(label)!=ord(previous)+1 and (
                               re.search(r'(?m)^\s*\((?:ii|iii|iv|vi|vii|viii|ix|xi)\)\s',following)
                               or (label=='i' and previous in 'abcdefg')))
            if roman_subitem:continue
            outer.append(match);previous=label
        matches=outer
    if not matches:
        return [(base, kind, text)]
    result = []
    if text[:matches[0].start()].strip():
        result.append((base + '/header', prefix_kind if kind != 'correction' else kind, text[:matches[0].start()]))
    for i, match in enumerate(matches):
        label = next((group for group in match.groups() if group), str(i + 1))
        position = f'{base}({label})' if pattern is LETTER else f'{base}/{label}'
        result.append((position, kind, text[match.start():matches[i+1].start() if i+1<len(matches) else len(text)]))
    return result


def fallback_blocks(text, size):
    blocks, current = [], ''
    for paragraph in re.split(r'\n\s*\n', text):
        if current and len(current) + len(paragraph) + 2 > size:
            blocks.append(current)
            current = ''
        current = (current + '\n\n' + paragraph).strip()
    if current:
        blocks.append(current)
    return blocks


def split_limited(text, position, counter, max_words, max_tokens):
    """Paragraph boundaries first; oversized paragraphs are cut without overlap."""
    parts, current = [], ''

    def prefix():
        return f'({position}, continuation) ' if parts else ''

    def fits(value):
        value = prefix() + value
        return len(value.split()) <= max_words and counter(value) <= max_tokens

    def emit():
        nonlocal current
        if current.strip():
            parts.append(prefix() + current.strip())
            current = ''

    for paragraph in re.split(r'\n\s*\n', text.strip()):
        paragraph = paragraph.strip()
        if not paragraph:
            continue
        combined = (current + '\n\n' + paragraph).strip()
        if fits(combined):
            current = combined
            continue
        emit()
        if fits(paragraph):
            current = paragraph
            continue
        words = paragraph.split()
        while words:
            low, high = 0, min(len(words), max_words)
            while low < high:
                middle = (low + high + 1) // 2
                if fits(' '.join(words[:middle])):
                    low = middle
                else:
                    high = middle - 1
            if low:
                current = ' '.join(words[:low])
                words = words[low:]
            else:
                # A single exceptionally long token must still respect the limit.
                word = words[0]
                low, high = 0, len(word)
                while low < high:
                    middle = (low + high + 1) // 2
                    if fits(word[:middle]): low = middle
                    else: high = middle - 1
                if not low:
                    raise ValueError(f'Continuation prefix exceeds passage limit: {position}')
                current = word[:low]
                if low == len(word): words.pop(0)
                else: words[0] = word[low:]
            if words:
                emit()
    emit()
    return parts


def ac_groups(units):
    """Chapter/section fences survive passage splitting and repeated headings."""
    chapter = None
    chapter_sequence = 0
    groups = []
    for position, _, text in units:
        heading = re.match(r'\s*CHAPTER\s+(\d+|[A-Z])\b', text, re.I)
        if heading:
            chapter_sequence += 1
            chapter = heading.group(1).upper()
        label = position.removeprefix('section/').split('_')[0]
        root = re.split(r'[.-]', label)[0]
        if '/header' in position or position.startswith('block/'):
            groups.append(('isolated', position))
        elif chapter is not None:
            groups.append(('chapter', chapter_sequence, chapter))
        else:
            groups.append(('section', root))
    return groups


def merge_ac_passages(passages, groups, counter, max_words, max_tokens):
    merged = []
    current = None
    for passage, group in zip(passages, groups):
        label = passage['position'].removeprefix('section/')
        combined = current['text'] + '\n\n' + passage['text'] if current else ''
        if (current and current['group'] == group and current['kind'] == passage['kind']
                and len(combined.split()) <= max_words and counter(combined) <= max_tokens):
            current['text'] = combined
            current['last'] = label
        else:
            if current:
                merged.append(current)
            current = {**passage, 'first': label, 'last': label, 'group': group}
    if current:
        merged.append(current)
    result, used = [], set()
    for item in merged:
        position = item['first'] if item['first'] == item['last'] else item['first'] + '..' + item['last']
        unique, suffix = position, 2
        while unique in used:
            unique = f'{position}_{suffix}'
            suffix += 1
        used.add(unique)
        result.append({'position': unique, 'kind': item['kind'], 'text': item['text']})
    return result


def chunk_record(doc_type: str, record: dict, counter=None, settings=None) -> ChunkResult:
    counter = counter or TokenCounter()
    settings = settings or {}
    max_words, max_tokens = settings.get('max_words',300), settings.get('max_estimated_tokens',450)
    fallback_chars = settings.get('fallback_chars',2500)
    if not 10 <= max_words <= 300 or not 10 <= max_tokens <= 450:
        raise ValueError('Passage limits must be within 300 words and 450 estimated tokens')
    units, main, fallback = [], '', False
    source_format = 'drs_text'
    section = str(record.get('section') or record.get('sc_number') or record.get('notice_number') or doc_type)
    if doc_type in ('FAR','CAR_4B'):
        main = clean_text(record.get('rule_text') or '')
        units = segments(main, LETTER, '§'+section, 'body') if main else []
        if doc_type == 'CAR_4B': source_format = 'ocr_text'
    elif doc_type in ('SC','NPRM'):
        original = record.get('rule_text' if doc_type=='SC' else 'regulatory_text')
        full = record.get('full_text')
        if plain(full):
            main = clean_text(full)
            source_format = 'federal_register_text'
            marker = SC_BODY if doc_type=='SC' else PROPOSED
            match = marker.search(main)
            if not match and doc_type=='NPRM': match = PROPOSED_SECTION.search(main)
            if match:
                units = [('header','header',main[:match.start()])]
                body = main[match.start():]
                units += segments(body, NUMBERED if doc_type=='SC' else PROPOSED_SECTION, 'body', 'body','body')
            else:
                units = [('header' if doc_type=='NPRM' else 'body', 'header' if doc_type=='NPRM' else 'body',main)]
                if doc_type=='SC':fallback=True
        elif doc_type=='NPRM' or plain(original):
            body=clean_text(original) if plain(original) else ''
            headers = [clean_text(record.get(key) or '') for key in ('summary','supplementary' if doc_type=='SC' else 'supplementary_info')]
            headers=list(dict.fromkeys(value for value in headers if value and value!=body))
            units = [(f'header/{i+1}','header',value) for i,value in enumerate(headers) if value]
            if plain(original):
                units += segments(body, NUMBERED if doc_type=='SC' else PROPOSED_SECTION,'body','body','body')
            main = '\n\n'.join(unit[2] for unit in units if unit[2].strip())
        if main:
            for correction in record.get('full_text_corrections') or []:
                units.append(('correction:'+correction['fr_document_number'],'correction',clean_text(correction['text'])))
    else:
        key = {'AC':'conteudo_ac','ELOS':'conteudo_elos','EXEMPTION':'conteudo_exemption','AIR_POLICY':'conteudo_policy'}[doc_type]
        main = clean_text(record.get(key) or '')
        filename = str(record.get('filename') or record.get('doc_name') or '').lower()
        source_format = 'html_text' if filename.endswith(('.html','.htm')) else 'pdf_text'
        if doc_type == 'ELOS' and record.get('source_format') in ('ocr', 'pdf_text'):
            source_format = record['source_format']
        if main and NUMBERED.search(main):
            units = segments(main, NUMBERED, 'section', 'body')
        elif main:
            fallback = True
            units = [(f'block/{i+1}','body',value) for i,value in enumerate(fallback_blocks(main,fallback_chars))]
    passages, used, groups = [], set(), []
    unit_groups = ac_groups(units) if doc_type == 'AC' else [None] * len(units)
    for (position, kind, text), group in zip(units, unit_groups):
        if not text.strip(): continue
        for piece in split_limited(text, position, counter,max_words,max_tokens):
            unique, suffix = position, 2
            while unique in used:
                unique = f'{position}_{suffix}'; suffix += 1
            used.add(unique)
            passages.append({'position':unique,'kind':kind,'text':piece})
            groups.append(group)
    if doc_type == 'AC' and settings.get('merge_ac_neighbors', True):
        passages = merge_ac_passages(passages, groups, counter, max_words, max_tokens)
    if any(len(p['text'].split())>300 or counter(p['text'])>450 for p in passages):
        raise ValueError('Passage exceeds hard limits')
    return ChunkResult(passages,main,fallback,source_format)
