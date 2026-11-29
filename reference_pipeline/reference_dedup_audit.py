"""Audit reference exports and report papers with zero extracted references.

Put this file in reference_pipeline/ beside reference_deduplicator.py,
reference_normalizer.py, reference_parser.py and papers_bib_loader.py.

Usage (from the workspace root):
    python Project_IntroData/reference_pipeline/reference_dedup_audit.py --output reference_output
    Use --root to run the detailed source and deduplication audit.

The audit DOES NOT modify the original reference_deduplicator.py or paper outputs.
Results are stored in a separate folder (--report-dir, default dedup_audit_reports).
"""
from __future__ import annotations

import argparse
import csv
import json
import re
import tempfile
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from stat import S_ISREG
from time import monotonic
from typing import Any

from reference_deduplicator import deduplicate_references, build_cite_map
from reference_normalizer import normalize_reference, normalize_doi, normalize_arxiv_id, normalize_text
from reference_extractor import extract_bibitems, remove_latex_comments, REF_HEADING_RE
from reference_parser import parse_reference
from reference_exporter import _make_key, export_bibtex

try:
    from papers_bib_loader import find_papers_bib_files, iter_papers_bib_file, parse_papers_bib_file
except ImportError:
    find_papers_bib_files = None
    iter_papers_bib_file = None
    parse_papers_bib_file = None


def fixture(key: str, title: str | None = None, *, doi: str | None = None,
            authors: list[str] | None = None, year: int | None = 2023,
            arxiv_id: str | None = None, raw: str | None = None) -> dict:
    """Tạo reference được chuẩn hóa đúng qua normalizer thật của nhóm."""
    return normalize_reference({
        'citation_key': key,
        'title': title,
        'authors': authors or [],
        'author_text': ' and '.join(authors or []),
        'doi': doi,
        'arxiv_id': arxiv_id,
        'year': year,
        'raw_content': raw if raw is not None else f'{key}: {title or ""} ({year})',
        'source_file': '<synthetic-test>',
    })


def test_fixtures() -> list[dict[str, Any]]:
    """Các trường hợp có thể kiểm chứng; không giả định có lỗi nếu không có dữ liệu."""
    same_doi = {
        'v1': [fixture('first', 'Alpha study', doi='10.1000/xyz')],
        'v2': [fixture('second', 'Revised heading', doi='https://doi.org/10.1000/xyz')],
    }
    return [
        {
            'id': 'T01', 'name': 'Cùng DOI khác key: phải gộp', 'versions': same_doi,
            'expected': 'unique=1, key second->first',
            'check': lambda u, m, c, a: len(u) == 1 and m['v2'].get('second') == 'first',
            'explain': 'DOI nên là tín hiệu trùng mạnh, cần remap key.',
        },
        {
            'id': 'T02', 'name': 'Title giống nhau, tác giả khác: không tự gộp',
            'versions': {
                'v1': [fixture('a', 'Introduction to Machine Learning', authors=['Alice Jones'])],
                'v2': [fixture('b', 'Introduction to Machine Learning', authors=['Bob Green'])],
            },
            'expected': 'unique=2 hoặc gắn cờ mơ hồ để review',
            'check': lambda u, m, c, a: len(u) == 2 or bool(a),
            'explain': 'Trùng title không đủ chứng minh cùng công trình nếu tác giả khác biệt.',
        },
        {
            'id': 'T03', 'name': 'DOI mới từ v2 phải được dùng để so v3',
            'versions': {
                'v1': [fixture('a', 'Initial title')],
                'v2': [fixture('b', 'Initial title', doi='10.1000/xyz')],
                'v3': [fixture('c', 'Corrected title', doi='10.1000/xyz')],
            },
            'expected': 'unique=1 và normalized_doi cập nhật',
            'check': lambda u, m, c, a: len(u) == 1 and u[0]['normalized_doi'] == '10.1000/xyz',
            'explain': 'Metadata union mà không cập nhật trường normalized_* có thể làm miss trùng.',
        },
        {
            'id': 'T04', 'name': 'Raw content giống hệt nhưng thiếu title',
            'versions': {
                'v1': [fixture('a', raw='A. Smith, Example manuscript, 2020.')],
                'v2': [fixture('b', raw='A. Smith, Example manuscript, 2020.')],
            },
            'expected': 'unique=1 nếu raw chuẩn hóa giống nhau',
            'check': lambda u, m, c, a: len(u) == 1,
            'explain': 'Các reference không parse được title dễ bị bỏ qua trong dedup.',
        },
        {
            'id': 'T05', 'name': 'Hai công trình khác nhau dùng chung key trong 1 version',
            'versions': {
                'v1': [fixture('same', 'First study', doi='10.1000/first'),
                       fixture('same', 'Second study', doi='10.1000/second')],
            },
            'expected': 'phải phát hiện xung đột citation key',
            'check': lambda u, m, c, a: len(u) == 2 and bool(a),
            'explain': 'Mapping dict hiện có thể ghi đè silently; exporter tự đổi key _2.',
        },
        {
            'id': 'T06', 'name': 'Field union bổ sung metadata từ version sau',
            'versions': {
                'v1': [fixture('a', 'Same study', doi='10.1000/union', authors=[])],
                'v2': [fixture('b', 'Same study', doi='10.1000/union', authors=['Alice Jones'])],
            },
            'expected': 'unique=1, có authors',
            'check': lambda u, m, c, a: len(u) == 1 and u[0]['authors'] == ['Alice Jones'],
            'explain': 'Metadata thiếu từ version trước phải được bổ sung.',
        },
        {
            'id': 'T07', 'name': 'Hai DOI khác nhau không tự gộp',
            'versions': {
                'v1': [fixture('a', 'Generic study', doi='10.1000/A')],
                'v2': [fixture('b', 'Generic study', doi='10.1000/B')],
            },
            'expected': 'unique=2',
            'check': lambda u, m, c, a: len(u) == 2,
            'explain': 'DOI xung đột là tín hiệu không được gộp theo title.',
        },
        {
            'id': 'T08', 'name': 'Title trùng nhưng năm xung đột',
            'versions': {
                'v1': [fixture('a', 'Specific article', year=2015)],
                'v2': [fixture('b', 'Specific article', year=2024)],
            },
            'expected': 'unique=2',
            'check': lambda u, m, c, a: len(u) == 2,
            'explain': 'Không nên tự gộp theo title nếu year mâu thuẫn.',
        },
    ]


def issue(issues: list[dict], paper: str, version: str, severity: str,
          code: str, message: str, evidence: Any = None) -> None:
    issues.append({
        'paper': paper, 'version': version, 'severity': severity,
        'code': code, 'message': message,
        'evidence': evidence,
    })


def run_synthetic(issues: list[dict]) -> list[dict]:
    """Run cases against the current deduplicator and keep evidence for the reports."""
    out = []
    for test in test_fixtures():
        entry = {'id': test['id'], 'name': test['name'], 'expected': test['expected']}
        try:
            unique, mapping = deduplicate_references(test['versions'])
            flat, ambiguous = build_cite_map(mapping)
            passed = bool(test['check'](unique, mapping, flat, ambiguous))
            entry.update({
                'status': 'PASS' if passed else 'FAIL',
                'unique_actual': len(unique),
                'mapping_actual': mapping,
                'ambiguous_actual': ambiguous,
                'actual_records': [{
                    'canonical_key': u.get('canonical_key'),
                    'title': u.get('title'),
                    'authors': u.get('authors'),
                    'doi': u.get('doi'),
                    'normalized_doi': u.get('normalized_doi'),
                    'citation_keys': u.get('citation_keys'),
                    'metadata_conflicts': u.get('metadata_conflicts'),
                } for u in unique],
                'input': test['versions'],
                'explain': test['explain'],
            })
            if not passed:
                issue(issues, '<synthetic>', test['id'], 'FAIL', 'SYNTHETIC_TEST_FAILED',
                      test['name'], {'expected': test['expected'],
                                     'unique_actual': len(unique), 'mapping': mapping,
                                     'ambiguous': ambiguous})
        except Exception as exc:
            entry['status'] = 'ERROR'
            entry['exception'] = f'{type(exc).__name__}: {exc}'
            issue(issues, '<synthetic>', test['id'], 'ERROR', 'EXCEPTION', entry['exception'])
        out.append(entry)
    # [SỬA] Thay log từng test bằng một dòng tổng hợp.
    counts = Counter(row['status'] for row in out)
    print(f"[TESTS] PASS={counts['PASS']} FAIL={counts['FAIL']} ERROR={counts['ERROR']}")
    return out


def _load_bbl(bbl_dir: Path | None, paper: str, version: str) -> tuple[list[dict], str]:
    """Mirror thứ tự ưu tiên trong main.py: version dir rồi paper dir."""
    if bbl_dir is None:
        return [], 'none'
    root = bbl_dir / paper
    if not root.is_dir():
        return [], 'none'
    dirs = ([root / version] if (root / version).is_dir() else []) + [root]
    for d in dirs:
        bib_files = sorted(d.glob('*.bib'))
        if bib_files and parse_papers_bib_file is not None:
            refs = [r for p in bib_files for r in parse_papers_bib_file(p)]
            if refs:
                return refs, 'bbl_dir/.bib'
        bbl_files = sorted(d.glob('*.bbl'))
        if bbl_files:
            refs = [r for p in bbl_files for r in extract_bibitems(p)]
            if refs:
                return refs, 'bbl_dir/.bbl'
    return [], 'none'


def _effective_key_collisions(unique_refs: list[dict]) -> list[dict]:
    """Check exporter silently suffixes keys but cannot make cite_map unambiguous."""
    result = []
    seen: set[str] = set()
    for i, ref in enumerate(unique_refs):
        original = ref.get('citation_key') or f'ref{i}'
        exported = _make_key(ref, i, seen)
        if exported != re.sub(r'[\s,{}]', '', original):
            result.append({'original_key': original, 'exported_key': exported,
                           'title': ref.get('title'), 'doi': ref.get('doi')})
    return result


def validate_paper(paper: str, versions: dict[str, list[dict]],
                   unique: list[dict], mapping: dict[str, dict[str, str]],
                   issues: list[dict], output_dir: Path | None = None) -> None:
    """Static and consistency checks; suspicious metadata marked WARN, not proven ERROR."""
    for version, refs in versions.items():
        by_key: dict[str, list[dict]] = defaultdict(list)
        for r in refs:
            key = r.get('citation_key') or ''
            if not key:
                issue(issues, paper, version, 'WARN', 'EMPTY_CITATION_KEY',
                      'Reference co citation_key rong, exporter se tu sinh key.',
                      {'title': r.get('title'), 'doi': r.get('doi')})
            else:
                by_key[key].append(r)
        for key, group in by_key.items():
            identities = {(r.get('normalized_doi') or '', r.get('normalized_arxiv_id') or '',
                           r.get('normalized_title') or '') for r in group}
            if len(identities) > 1:
                # Distinct DOI/arXiv IDs are stronger evidence of a real key collision;
                # title-only differences could be harmless spelling/version changes.
                doi_ids = {r.get('normalized_doi') for r in group if r.get('normalized_doi')}
                arxiv_ids = {r.get('normalized_arxiv_id') for r in group if r.get('normalized_arxiv_id')}
                confirmed = len(doi_ids) > 1 or len(arxiv_ids) > 1
                issue(issues, paper, version, 'ERROR' if confirmed else 'WARN',
                      'SAME_KEY_CONFLICTING_IDENTIFIERS' if confirmed else 'SAME_KEY_METADATA_VARIANTS',
                      f'Citation key {key!r} xuat hien voi metadata khac nhau; can doi chieu.',
                      {'key': key, 'references': [
                          {'doi': r.get('doi'), 'arxiv_id': r.get('arxiv_id'),
                           'title': r.get('title'), 'source_file': r.get('source_file')}
                          for r in group[:10]]})

    by_doi: dict[str, list[int]] = defaultdict(list)
    by_arxiv: dict[str, list[int]] = defaultdict(list)
    by_raw: dict[str, list[int]] = defaultdict(list)
    for i, r in enumerate(unique):
        doi = normalize_doi(r.get('doi'))
        arxiv = normalize_arxiv_id(r.get('arxiv_id'))
        title = normalize_text(r.get('title'))
        for field, calc in [('normalized_doi', doi), ('normalized_arxiv_id', arxiv),
                            ('normalized_title', title)]:
            if (r.get(field) or '') != calc:
                issue(issues, paper, '*', 'ERROR', 'STALE_NORMALIZED_FIELD',
                      f'{field} khong khop metadata sau field union; anh huong dedup cac version sau.',
                      {'key': r.get('canonical_key'), 'field': field,
                       'stored': r.get(field), 'should_be': calc})
        if doi:
            by_doi[doi].append(i)
        if arxiv:
            by_arxiv[arxiv].append(i)
        raw = re.sub(r'\s+', ' ', r.get('raw_content') or '').strip().casefold()
        if raw:
            by_raw[raw].append(i)
        conflicts = r.get('metadata_conflicts') or []
        for c in conflicts:
            if c.get('field') in {'title', 'authors', 'author_text', 'year', 'doi', 'arxiv_id'}:
                issue(issues, paper, '*', 'WARN', 'MERGED_METADATA_CONFLICT',
                      f"Merged record {r.get('canonical_key')!r} co xung dot {c.get('field')}.",
                      c)
    for identifier, positions in by_doi.items():
        if len(positions) > 1:
            issue(issues, paper, '*', 'ERROR', 'DUPLICATE_DOI_AFTER_DEDUP',
                  f'Van con {len(positions)} records cung DOI {identifier}.',
                  {'keys': [unique[i].get('canonical_key') for i in positions]})
    for identifier, positions in by_arxiv.items():
        if len(positions) > 1:
            # Different DOI could signal different works: don't call this proven error.
            issue(issues, paper, '*', 'WARN', 'DUPLICATE_ARXIV_AFTER_DEDUP',
                  f'Van con {len(positions)} records cung arXiv ID {identifier}.',
                  {'keys': [unique[i].get('canonical_key') for i in positions]})
    for raw, positions in by_raw.items():
        if len(positions) > 1:
            issue(issues, paper, '*', 'ERROR', 'IDENTICAL_RAW_LEFT_UNMERGED',
                  f'{len(positions)} reference co raw_content giong het nhung chua dedup.',
                  {'keys': [unique[i].get('canonical_key') for i in positions],
                   'raw_preview': raw[:160]})

    collisions = _effective_key_collisions(unique)
    for c in collisions:
        issue(issues, paper, '*', 'ERROR', 'EXPORT_KEY_RENAMED_SILENTLY',
              'Exporter phai them hau to key, nhung cite_map khong biet key moi.', c)

    _, ambiguous = build_cite_map(mapping)
    for key, targets in ambiguous.items():
        issue(issues, paper, '*', 'WARN', 'AMBIGUOUS_CITE_MAPPING',
              f'Key {key} co nhieu canonical targets; khong the map phang an toan.',
              {'targets': targets})

    if output_dir:
        paper_dir = output_dir / paper
        bib = paper_dir / 'references.bib'
        cm = paper_dir / 'cite_map.json'
        if not bib.exists():
            issue(issues, paper, '*', 'ERROR', 'MISSING_EXPORTED_BIB',
                  'Khong co references.bib trong reference_output.')
        elif parse_papers_bib_file is not None:
            try:
                actual = parse_papers_bib_file(bib)
                if len(actual) != len(unique):
                    issue(issues, paper, '*', 'WARN', 'EXPORTED_COUNT_MISMATCH',
                          'So entry .bib tren dia khac so unique khi kiem tra lai.',
                          {'on_disk': len(actual), 'recomputed': len(unique)})
            except Exception as exc:
                issue(issues, paper, '*', 'ERROR', 'EXPORTED_BIB_READ_FAILED',
                      f'{type(exc).__name__}: {exc}')
        if not cm.exists():
            issue(issues, paper, '*', 'ERROR', 'MISSING_CITE_MAP', 'Khong co cite_map.json.')
        else:
            try:
                parsed = json.loads(cm.read_text(encoding='utf-8'))
                if not isinstance(parsed, dict):
                    issue(issues, paper, '*', 'ERROR', 'INVALID_CITE_MAP',
                          'cite_map.json khong phai JSON object.')
            except (OSError, json.JSONDecodeError) as exc:
                issue(issues, paper, '*', 'ERROR', 'INVALID_CITE_MAP',
                      f'{type(exc).__name__}: {exc}')


# ============================================================================
# NO-REFERENCES DIAGNOSTICS: inspect all three sources, even when the pipeline
# uses only one of them as its fallback source.
# ============================================================================

def _source_result(name: str, paths: list[Path] | None = None, status: str = 'NO_FILE') -> dict:
    return {'source': name, 'status': status, 'files': [str(p) for p in (paths or [])],
            'reference_count': 0, 'raw_references': [], 'errors': [], 'signals': {}}


def _safe_text(path: Path) -> str:
    return path.read_text(encoding='utf-8-sig', errors='replace')


# [THÊM] Dùng heading nguyên cụm và dấu hiệu trong nội dung để tìm reference viết tay.
_REFERENCE_TITLES = r'(?:references?(?: and notes)?|bibliography|works cited|literature cited|reference list)'
_MANUAL_HEADING_RE = re.compile(
    r'^[ \t]*(?:(?:\\(?:chapter|section|subsection|subsubsection|paragraph|textbf|textsc|centerline)'
    r'\*?(?:\[[^\]\n]*\])?[ \t]*\{|\{[ \t]*\\(?:bfseries|bf|large)\b)'
    rf'[ \t]*(?P<wrapped>{_REFERENCE_TITLES})[ \t]*\}}'
    rf'|(?P<plain>{_REFERENCE_TITLES})[ \t]*:?[ \t]*$)',
    re.IGNORECASE | re.MULTILINE,
)
_MANUAL_STOP_RE = re.compile(
    r'^[ \t]*\\(?:chapter|section|subsection|subsubsection|appendix)\b|\\end[ \t]*\{document\}',
    re.MULTILINE,
)
_STRUCTURED_REF_RE = re.compile(
    r'\\(?:bibitem|harvarditem|reference|refitem|bib|bibliography|addbibresource|printbibliography)\b'
    r'|^[ \t]*@[a-z][\w-]*[ \t]*[{(]',
    re.IGNORECASE | re.MULTILINE,
)
_MANUAL_LABEL_RE = re.compile(
    r'^[ \t]*(?:\\item\b|(?:\[\s*\d+\s*\]|\(\s*\d+\s*\)|\d+[.)])(?=[ \t]+))',
    re.MULTILINE,
)
_REF_IDENTIFIER_RE = re.compile(
    r'\b10\.\d{4,9}/[^\s{}]+|\barxiv(?:\s*:[ \t]*|\.org/(?:abs|pdf)/)\d{4}\.\d{4,5}\b',
    re.IGNORECASE,
)
_AUTHOR_START_RE = re.compile(
    r'^[ \t]*(?:(?:[A-Z]\.[ \t]*)+[^\W\d_][\w’\x27.-]+'
    r'|[A-Z][\w’\x27.-]+(?:[ \t]+[A-Z][\w’\x27.-]+){0,2}'
    r'(?:[ \t]*,[ \t]*[A-Z]|[ \t]+(?:et al\.[ \t]*)?\((?:19|20)\d{2}))',
)
_REF_YEAR_RE = re.compile(r'\b(?:19|20)\d{2}[a-z]?\b')


# [THÊM] Xác định key thực sự được trích dẫn để audit thư viện .bib lớn.
_CITATION_KEYS_RE = re.compile(
    r'\\(?:cite[a-zA-Z]*|nocite|autocite|parencite|textcite|footcite)\b'
    r'\*?\s*(?:\[[^\]]*\]\s*){0,2}\{([^{}]*)\}',
    re.IGNORECASE,
)


def _citation_keys_in_text(text: str) -> set[str]:
    return {
        key.strip()
        for group in _CITATION_KEYS_RE.findall(text)
        for key in group.split(',')
        if key.strip()
    }


def _manual_reference_evidence(text: str) -> dict:
    """Return review evidence for a likely hand-written bibliography block."""
    for heading in _MANUAL_HEADING_RE.finditer(text):
        boundary = _MANUAL_STOP_RE.search(text, heading.end())
        block = text[heading.end():boundary.start() if boundary else len(text)]
        if _STRUCTURED_REF_RE.search(block):
            continue
        label_count = sum(1 for _ in _MANUAL_LABEL_RE.finditer(block))
        identifier_count = sum(1 for _ in _REF_IDENTIFIER_RE.finditer(block))
        # [THÊM] Nhận cả mục xuống dòng giữa tên tác giả và năm.
        lines = block.splitlines()
        author_year_lines = sum(
            bool(_AUTHOR_START_RE.match(line) and any(
                _REF_YEAR_RE.search(part) for part in lines[index:index + 2]
            ))
            for index, line in enumerate(lines)
        )
        if label_count or identifier_count or author_year_lines:
            return {
                'heading': heading.group('wrapped') or heading.group('plain'),
                'heading_line': text.count('\n', 0, heading.start()) + 1,
                'label_count': label_count,
                'identifier_count': identifier_count,
                'author_year_lines': author_year_lines,
                'preview': ' '.join(block.lstrip()[:330].split()),
            }
    return {}


def inspect_merged_source(tex_path: Path) -> dict:
    result = _source_result('parsed_structure/merged.tex', [tex_path] if tex_path.is_file() else [])
    if not tex_path.is_file():
        return result
    try:
        text = remove_latex_comments(_safe_text(tex_path))
        cited_keys = _citation_keys_in_text(text)
        signals = {
            'has_reference_heading': bool(REF_HEADING_RE.search(text)),
            'manual_reference_evidence': _manual_reference_evidence(text),  # [THÊM]
            # [THÊM] nocite{*} chọn toàn bộ thư viện; giữ nguyên phạm vi đó.
            'citation_keys': cited_keys if cited_keys and '*' not in cited_keys else None,
            'nocite_all': '*' in cited_keys,
            'has_bibitem_command': bool(re.search(r'\\(?:bibitem|harvarditem|reference|refitem)\b', text)),
            'declares_bib_resource': bool(re.search(
                r'\\(?:bibliography|addbibresource|printbibliography)\b', text)),
            'has_citation_command': bool(re.search(
                r'\\(?:cite[a-zA-Z]*|nocite|autocite|parencite|textcite|footcite)\b', text)),
            'file_size_bytes': tex_path.stat().st_size,
        }
        result['signals'] = signals
        refs = extract_bibitems(tex_path)  # Actual extractor, no guessed counts.
        result.update(status='OK' if refs else 'NO_MATCH',
                      reference_count=len(refs), raw_references=refs)
    except Exception as exc:
        result['status'] = 'READ_ERROR'
        result['errors'].append(f'{type(exc).__name__}: {exc}')
    return result


def inspect_papers_source(
    papers_dir: Path | None, paper: str, version: str,
    *, citation_keys: set[str] | None = None,
    nocite_all: bool = False,
) -> dict:
    result = _source_result('papers/*.bib')
    if papers_dir is None:
        result['status'] = 'NOT_CONFIGURED'
        return result
    if not papers_dir.is_dir():
        result['status'] = 'MISSING_DIR'
        return result
    if find_papers_bib_files is None or parse_papers_bib_file is None:
        result['status'] = 'READ_ERROR'
        result['errors'].append('papers_bib_loader.py not available')
        return result
    try:
        paths = find_papers_bib_files(papers_dir, paper, version)
        result['files'] = [str(p) for p in paths]
    except Exception as exc:
        result['status'] = 'READ_ERROR'
        result['errors'].append(f'Lookup: {type(exc).__name__}: {exc}')
        return result
    if not paths:
        return result
    # [THÊM] Nếu merged.tex thiếu key, tìm trong LaTeX gốc của đúng phiên bản.
    if citation_keys is None and not nocite_all:
        original_keys: set[str] = set()
        for paper_name in {paper, paper.replace('-', '.', 1)}:
            for tex_path in (papers_dir / paper_name / version).rglob('*.tex'):
                try:
                    original_keys.update(_citation_keys_in_text(remove_latex_comments(_safe_text(tex_path))))
                except OSError as exc:
                    result['errors'].append(f'{tex_path}: {type(exc).__name__}: {exc}')
        if original_keys and '*' not in original_keys:
            citation_keys = original_keys
            result['signals']['citation_keys_from_original'] = original_keys
    marker_count = 0
    for path in paths:
        try:
            content = _safe_text(path)
            marker_count += len(re.findall(r'(?m)^\s*@[A-Za-z][\w-]*\s*[\{(]', content))
            result['raw_references'].extend(parse_papers_bib_file(path, citation_keys=citation_keys))
        except Exception as exc:
            result['errors'].append(f'{path}: {type(exc).__name__}: {exc}')
    result['reference_count'] = len(result['raw_references'])
    result['signals']['bib_entry_markers'] = marker_count
    result['signals']['filtered_by_citation_keys'] = citation_keys is not None  # [THÊM]
    if result['errors']:
        result['status'] = 'READ_ERROR'  # Partial success is still reported.
    else:
        result['status'] = 'OK' if result['reference_count'] else 'NO_MATCH'
    return result


def inspect_bbl_conversion(path: Path, paper: str, version: str) -> tuple[list[dict], dict]:
    """Check one .bbl through the ACTUAL extractor -> parser -> BibTeX exporter.

    No output is written to reference_output. A temporary .bib is written and
    parsed again, then removed. The audit does not silently use another source.
    """
    row = {
        'paper': paper, 'version': version, 'file': str(path),
        'status': 'OK', 'file_size_bytes': 0, 'bibitem_markers': 0,
        'raw_count': 0, 'parsed_count': 0, 'exported_count': 0,
        'roundtrip_count': 0, 'error_codes': [], 'error_details': [],
    }
    raw_refs: list[dict] = []

    def flag(code: str, message: str, *, fatal: bool = True):
        row['error_codes'].append(code)
        row['error_details'].append(message)
        if fatal:
            row['status'] = 'FAIL'
        elif row['status'] != 'FAIL':
            row['status'] = 'WARN'

    try:
        text = _safe_text(path)
        row['file_size_bytes'] = path.stat().st_size
        # Count commands AFTER removing LaTeX comments to avoid false markers.
        clean_text = remove_latex_comments(text)
        row['bibitem_markers'] = len(re.findall(r'\\bibitem\b', clean_text))
        has_bibliography_marker = bool(re.search(
            r'\\(?:bibitem|harvarditem|refitem|reference|bib)\b|'
            r'\\begin\s*\{(?:thebibliography|references|biblist)\}',
            clean_text, re.I))
        if not clean_text.strip():
            flag('BBL_EMPTY_FILE', '.bbl rong; khong co noi dung de chuyen doi.', fatal=False)
            return raw_refs, row
        try:
            raw_refs = extract_bibitems(path)
        except Exception as exc:
            flag('BBL_EXTRACT_EXCEPTION', f'extract_bibitems: {type(exc).__name__}: {exc}')
            return [], row
        row['raw_count'] = len(raw_refs)
        if not raw_refs:
            if has_bibliography_marker:
                flag('BBL_EXTRACT_FAILED', 'Co lenh/moi truong bibliography nhung extractor tra ve 0.')
            else:
                flag('BBL_UNRECOGNIZED_FORMAT',
                     'File khong rong nhung khong co dau hieu bibliography duoc ho tro.', fatal=False)
            return [], row
        empty_content = [i for i, item in enumerate(raw_refs, 1) if not
                         str(item.get('raw_content') or '').strip()]
        if empty_content:
            flag('BBL_EMPTY_REFERENCE_ENTRY',
                 f'Entries {empty_content[:10]} co citation key nhung raw_content rong.')
        if row['bibitem_markers'] > len(raw_refs):
            flag('BBL_PARTIAL_EXTRACTION',
                 f"Tim thay {row['bibitem_markers']} lenh bibitem, nhung chi lay duoc {len(raw_refs)} entry.",
                 fatal=False)

        normalized: list[dict] = []
        for i, item in enumerate(raw_refs, 1):
            try:
                normalized.append(normalize_reference(parse_reference(item)))
            except Exception as exc:
                flag('BBL_PARSE_EXCEPTION', f'Entry #{i}: {type(exc).__name__}: {exc}')
        row['parsed_count'] = len(normalized)
        if not normalized:
            flag('BBL_PARSE_FAILED', 'Co raw reference nhung khong parse duoc entry nao.')
            return raw_refs, row
        if len(normalized) != len(raw_refs):
            flag('BBL_PARTIAL_PARSE',
                 f"Parsed {len(normalized)}/{len(raw_refs)} extracted references.")

        # A structurally valid @misc can still lose important bibliographic fields.
        # This is a data-quality warning, NOT automatically a conversion failure.
        uninformative = [i for i, ref in enumerate(normalized, 1) if not any(
            ref.get(field) for field in ('title', 'authors', 'author_text', 'year', 'doi',
                                          'arxiv_id', 'journal', 'booktitle', 'url'))]
        if uninformative:
            flag('BBL_METADATA_INCOMPLETE',
                 f'{len(uninformative)} entry(s) thieu tat ca cac metadata chinh; vi tri: {uninformative[:10]}',
                 fatal=False)

        # Verify that exporter can actually generate a valid, readable .bib.
        try:
            with tempfile.TemporaryDirectory(prefix='bbl_conversion_audit_') as temp_dir:
                bib_path = Path(temp_dir) / 'converted.bib'
                export_bibtex(normalized, bib_path)
                exported = bib_path.read_text(encoding='utf-8')
                row['exported_count'] = len(re.findall(r'(?m)^\s*@[A-Za-z][\w-]*\s*\{', exported))
                if not exported.strip():
                    flag('BBL_BIB_EXPORT_EMPTY', 'Exporter tao file .bib rong du raw reference > 0.')
                    return raw_refs, row
                if row['exported_count'] != len(normalized):
                    flag('BBL_EXPORT_COUNT_MISMATCH',
                         f"Exported markers={row['exported_count']}, parsed refs={len(normalized)}.")
                if parse_papers_bib_file is None:
                    flag('BBL_OUTPUT_VALIDATION_UNAVAILABLE',
                         'Khong co papers_bib_loader.py de kiem tra doc nguoc .bib.', fatal=False)
                else:
                    try:
                        roundtrip = parse_papers_bib_file(bib_path)
                        row['roundtrip_count'] = len(roundtrip)
                        if len(roundtrip) != len(normalized):
                            flag('BBL_BIB_ROUNDTRIP_MISMATCH',
                                 f"Doc nguoc duoc {len(roundtrip)}/{len(normalized)} entries tu .bib vua xuat.")
                    except Exception as exc:
                        flag('BBL_BIB_INVALID',
                             f'Parser khong doc duoc .bib vua xuat: {type(exc).__name__}: {exc}')
        except Exception as exc:
            flag('BBL_EXPORT_EXCEPTION', f'export_bibtex: {type(exc).__name__}: {exc}')
    except Exception as exc:
        flag('BBL_READ_ERROR', f'{type(exc).__name__}: {exc}')
    return raw_refs, row


def inspect_bbl_source(
    bbl_dir: Path | None, paper: str, version: str,
    *, citation_keys: set[str] | None = None,
) -> dict:
    result = _source_result('bbl/*.bib or *.bbl')
    if bbl_dir is None:
        result['status'] = 'NOT_CONFIGURED'
        return result
    if not bbl_dir.is_dir():
        result['status'] = 'MISSING_DIR'
        return result
    root = bbl_dir / paper
    if not root.is_dir():
        # Follow the current main.py behavior, which expects bbl/PAPER/.
        return result
    v_root = root / version
    folders = ([v_root] if v_root.is_dir() else []) + [root]
    # Report/inspect every candidate for coverage; for the effective fallback
    # still use the first nonempty directory/format exactly like main.py.
    marker_count = 0
    result['bbl_audits'] = []  # Report every .bbl, even if merged.tex/.bib succeeds.
    candidates: list[tuple[str, list[Path]]] = []
    for folder in folders:
        candidates.append(('bib', sorted(p for p in folder.glob('*.bib') if p.is_file())))
        candidates.append(('bbl', sorted(p for p in folder.glob('*.bbl') if p.is_file())))
    result['files'] = [str(p) for _, paths in candidates for p in paths]
    if not result['files']:
        return result
    fallback_refs: list[dict] = []
    for kind, paths in candidates:
        parsed_here: list[dict] = []
        for path in paths:
            try:
                if kind == 'bib':
                    text = _safe_text(path)
                    marker_count += len(re.findall(r'(?m)^\s*@[A-Za-z][\w-]*\s*[\{(]', text))
                    if parse_papers_bib_file is None:
                        raise ImportError('papers_bib_loader.py missing')
                    parsed_here.extend(parse_papers_bib_file(path, citation_keys=citation_keys))
                else:
                    # Test .bbl independently even if .bib fallback already works.
                    bbl_refs, bbl_row = inspect_bbl_conversion(path, paper, version)
                    result['bbl_audits'].append(bbl_row)
                    marker_count += bbl_row['bibitem_markers']
                    parsed_here.extend(bbl_refs)
            except Exception as exc:
                result['errors'].append(f'{path}: {type(exc).__name__}: {exc}')
        # The effective pipeline fallback reads the first nonempty group.
        if parsed_here and not fallback_refs:
            fallback_refs = parsed_here
            result['signals']['selected_extension'] = kind
    result['raw_references'] = fallback_refs
    result['reference_count'] = len(fallback_refs)
    result['signals']['reference_markers'] = marker_count
    if result['errors']:
        result['status'] = 'READ_ERROR'
    else:
        result['status'] = 'OK' if result['reference_count'] else 'NO_MATCH'
    return result


def _reason_no_refs(tex: dict, papers: dict, bbl: dict, raw_count: int) -> tuple[str, str]:
    """Reason codes are diagnostic hypotheses, not proof that a paper has no refs."""
    srcs = [tex, papers, bbl]
    if raw_count:
        return 'ALL_REFERENCE_PARSING_FAILED', 'Co raw references nhung parse/normalize khong ra record.'
    if any(x['errors'] for x in srcs):
        return 'SOURCE_READ_OR_EXTRACT_ERROR', 'Co loi doc/extract file; xem truong errors.'
    # First prioritize concrete evidence of unparsed external bibliography files.
    if papers['files'] and papers['status'] == 'NO_MATCH':
        if papers['signals'].get('filtered_by_citation_keys') and papers['signals'].get('bib_entry_markers', 0):
            return 'PAPERS_BIB_CITATION_KEYS_NOT_FOUND', 'Co entry .bib nhung khong khop key duoc trich dan.'
        if papers['signals'].get('bib_entry_markers', 0):
            return 'PAPERS_BIB_REGEX_NOT_MATCHED', 'Co @entry trong papers/*.bib nhung parser tra 0.'
        return 'PAPERS_BIB_EMPTY_OR_UNRECOGNIZED', 'Tim thay .bib nhung khong co entry nhan dien duoc.'
    if bbl['files'] and bbl['status'] == 'NO_MATCH':
        if bbl['signals'].get('reference_markers', 0):
            return 'BBL_REFERENCE_REGEX_NOT_MATCHED', 'Co lenh/entry bibliography trong bbl nhung extractor tra 0.'
        return 'BBL_EMPTY_OR_UNRECOGNIZED', 'Tim thay .bbl/.bib nhung khong co entry nhan dien duoc.'
    if tex['signals'].get('has_bibitem_command'):
        return 'BIBITEM_REGEX_NOT_MATCHED', 'Co lenh bibitem/reference nhung extractor tra 0.'
    # [SỬA] Chỉ chẩn đoán reference viết tay khi phần dưới heading có bằng chứng.
    if tex['signals'].get('manual_reference_evidence'):
        return 'MANUAL_REFERENCE_NOT_MATCHED', 'Co dau hieu reference viet tay duoi heading nhung extractor tra 0.'
    if tex['signals'].get('declares_bib_resource'):
        return 'BIB_RESOURCE_NOT_RESOLVED', 'TeX co bibliography/addbibresource nhung khong trich xuat duoc.'
    if tex['signals'].get('has_citation_command'):
        return 'CITATIONS_BUT_NO_REFERENCES', 'Co lenh cite nhung ca 3 nguon khong cho ra entry.'
    if not any(x['files'] for x in srcs):
        return 'NO_SOURCE_FILES', 'Khong tim duoc merged.tex, papers/.bib hay bbl/.bib/.bbl.'
    if papers['status'] in ('NOT_CONFIGURED', 'MISSING_DIR') or bbl['status'] in ('NOT_CONFIGURED', 'MISSING_DIR'):
        return 'SOURCES_NOT_FULLY_CHECKED', 'Chua kiem tra du ca 3 thu muc do thieu tham so/duong dan.'
    return 'NO_REFERENCE_SIGNAL', 'Khong thay dau hieu bibliography duoc ho tro; co the that su khong co references.'


def _paper_key(value: str) -> tuple[str, str | None] | None:
    """Read arXiv folder names incl 2511.12345v2 and 2511-12345_v2."""
    m = re.fullmatch(r'(\d{4})[-.](\d{4,5})(?:[_-]?(v\d+))?', value, re.I)
    if not m:
        return None
    return f'{m[1]}-{m[2]}', m[3].lower() if m[3] else None


def _discover_papers(root: Path, papers_dir: Path | None, bbl_dir: Path | None) -> tuple[list[str], dict]:
    paper_ids = {p.name for p in root.iterdir() if p.is_dir()}
    ext_versions: dict[str, set[str]] = defaultdict(set)
    for base in (papers_dir, bbl_dir):
        if base is None or not base.is_dir():
            continue
        for folder in base.iterdir():
            if not folder.is_dir():
                continue
            item = _paper_key(folder.name)
            if item is None:
                continue
            paper, version = item
            paper_ids.add(paper)
            if version:
                ext_versions[paper].add(version)
            for child in folder.iterdir():
                if child.is_dir() and re.fullmatch(r'v\d+', child.name, re.I):
                    ext_versions[paper].add(child.name.lower())
    return sorted(paper_ids), ext_versions


def run_corpus(root: Path, papers_dir: Path | None, bbl_dir: Path | None,
               output_dir: Path | None, max_papers: int | None,
               only_paper: str | None, issues: list[dict],
               version_audit: list[dict] | None = None,
               no_ref_rows: list[dict] | None = None,
               bbl_audit_rows: list[dict] | None = None) -> dict:
    if not root.is_dir():
        raise FileNotFoundError(f'Khong tim thay --root: {root}')
    if version_audit is None:
        version_audit = []
    if no_ref_rows is None:
        no_ref_rows = []
    if bbl_audit_rows is None:
        bbl_audit_rows = []
    paper_ids, external_versions = _discover_papers(root, papers_dir, bbl_dir)
    if only_paper:
        normal = _paper_key(only_paper)
        target = normal[0] if normal else only_paper
        paper_ids = [p for p in paper_ids if p == target or p == only_paper]
        if not paper_ids:
            raise ValueError(f'Paper khong ton tai o ca 3 nguon: {only_paper}')
    if max_papers is not None:
        paper_ids = paper_ids[:max_papers]

    # [SỬA] Gom cảnh báo để in sau khi quét, kể cả lỗi BBL, NO_REF và reference viết tay.
    print(f'[AUDIT] {len(paper_ids):,} papers', flush=True)
    stats = Counter()
    next_progress = monotonic()
    for index, paper in enumerate(paper_ids, start=1):
        paper_path = root / paper
        has_parsed_paper = paper_path.is_dir()
        if not has_parsed_paper:
            stats['papers_only_external'] += 1
        versions = set(external_versions.get(paper, set()))
        if has_parsed_paper:
            versions.update(p.name for p in paper_path.iterdir() if p.is_dir())
        if not versions:
            # No version label is discoverable, avoid inventing v1.
            versions.add('unknown')
        normalized_by_version: dict[str, list[dict]] = {}
        for version in sorted(versions):
            stats['versions'] += 1
            tex = inspect_merged_source(paper_path / version / 'merged.tex')
            # [SỬA] Chỉ parse mục .bib được trích dẫn khi có tập key tường minh.
            citation_keys = tex['signals'].get('citation_keys')
            papers = inspect_papers_source(
                papers_dir, paper, version, citation_keys=citation_keys,
                nocite_all=tex['signals'].get('nocite_all', False),
            )
            original_keys = papers['signals'].get('citation_keys_from_original')
            if original_keys:
                citation_keys = original_keys
            bbl = inspect_bbl_source(bbl_dir, paper, version, citation_keys=citation_keys)
            for bbl_row in bbl.get('bbl_audits', []):
                bbl_audit_rows.append(bbl_row)
                stats['bbl_files_audited'] += 1
                if bbl_row['status'] == 'FAIL':
                    stats['bbl_conversion_failed'] += 1
                for code, detail in zip(bbl_row['error_codes'], bbl_row['error_details']):
                    severity = ('WARN' if code in {
                        'BBL_EMPTY_FILE', 'BBL_UNRECOGNIZED_FORMAT',
                        'BBL_PARTIAL_EXTRACTION', 'BBL_METADATA_INCOMPLETE',
                        'BBL_OUTPUT_VALIDATION_UNAVAILABLE',
                    } else 'ERROR')
                    issue(issues, paper, version, severity, code, detail,
                          {'source_file': bbl_row['file'],
                           'raw_count': bbl_row['raw_count'],
                           'parsed_count': bbl_row['parsed_count'],
                           'exported_count': bbl_row['exported_count'],
                           'roundtrip_count': bbl_row['roundtrip_count']})
            candidates = [tex, papers, bbl]
            # Same fallback priority as main.py. All sources are inspected for audit.
            chosen = next((s for s in candidates if s['raw_references']), None)
            raw = chosen['raw_references'] if chosen else []
            selected_source = chosen['source'] if chosen else 'none'
            normalized: list[dict] = []
            parse_errors: list[str] = []
            for ri, ref in enumerate(raw):
                try:
                    normalized.append(normalize_reference(parse_reference(ref)))
                except Exception as exc:
                    parse_errors.append(f'entry#{ri}: {type(exc).__name__}: {exc}')
                    issue(issues, paper, version, 'ERROR', 'PARSE_EXCEPTION', parse_errors[-1])
            normalized_by_version[version] = normalized
            stats['raw_refs'] += len(normalized)
            for src in candidates:
                stats[f"{src['source']}_with_refs"] += bool(src['reference_count'])
            if normalized:
                stats['versions_with_refs'] += 1
            # [THÊM] Audit độc lập với lý do NO_REF chính để giữ được bằng chứng từ merged.tex.
            manual = tex['signals'].get('manual_reference_evidence', {})
            manual_code = ''
            if manual:
                if not normalized:
                    manual_code = 'MANUAL_REFERENCES_NOT_EXTRACTED'
                elif manual['label_count'] > len(normalized):
                    manual_code = 'MANUAL_REFERENCES_POSSIBLY_INCOMPLETE'
            if manual_code:
                stats['manual_reference_issues'] += 1
                evidence = {
                    **manual,
                    'source_file': tex['files'][0],
                    'selected_source': selected_source,
                    'normalized_selected': len(normalized),
                }
                issue(issues, paper, version, 'WARN', manual_code,
                      'Dau hieu bibliography viet tay; kiem tra ran gioi tung reference.', evidence)
            errors = [f"{src['source']}: {e}" for src in candidates for e in src['errors']] + parse_errors
            for src in candidates:
                for error in src['errors']:
                    issue(issues, paper, version, 'ERROR', 'SOURCE_EXCEPTION',
                          f"{src['source']}: {error}", {'files': src['files']})
            reason, reason_detail = ('', '')
            if not normalized:
                stats['versions_without_refs'] += 1
                reason, reason_detail = _reason_no_refs(tex, papers, bbl, len(raw))
                missing_config = any(s['status'] in ('MISSING_DIR', 'NOT_CONFIGURED') for s in (papers, bbl))
                severity = 'ERROR' if errors else 'WARN'
                issue(issues, paper, version, severity, 'NO_REFERENCES_ALL_SOURCES',
                      f'{reason}: {reason_detail}', {
                          'merged': {'status': tex['status'], 'count': tex['reference_count']},
                          'papers': {'status': papers['status'], 'count': papers['reference_count']},
                          'bbl': {'status': bbl['status'], 'count': bbl['reference_count']},
                          'full_three_sources_checked': not missing_config,
                      })
            row = {
                'paper': paper, 'version': version,
                'in_parsed_structure': has_parsed_paper,
                'parsed_status': tex['status'], 'parsed_count': tex['reference_count'],
                'papers_status': papers['status'], 'papers_count': papers['reference_count'],
                'bbl_status': bbl['status'], 'bbl_count': bbl['reference_count'],
                'selected_source': selected_source,
                'all_three_sources_configured': all(x['status'] not in ('NOT_CONFIGURED', 'MISSING_DIR') for x in candidates),
                'raw_selected': len(raw), 'normalized_selected': len(normalized),
                'primary_reason': reason, 'reason_detail': reason_detail,
                'has_cite': bool(tex['signals'].get('has_citation_command')),
                'has_ref_heading': bool(tex['signals'].get('has_reference_heading')),
                'manual_reference_issue': manual_code,  # [THÊM]
                'manual_reference_evidence': manual,  # [THÊM]
                'declares_bib_resource': bool(tex['signals'].get('declares_bib_resource')),
                'bibtex_citation_keys': len(citation_keys) if citation_keys is not None else None,
                'bibtex_key_source': 'original_tex' if original_keys else (
                    'merged.tex' if citation_keys is not None else 'all_entries'
                ),
                'source_files': {s['source']: s['files'] for s in candidates},
                'errors': errors,
            }
            version_audit.append(row)
            if not normalized:
                no_ref_rows.append(row)
        # Duplicate tests on chosen fallback refs (not the combination of 3 sources).
        try:
            unique, mapping = deduplicate_references(normalized_by_version)
            validate_paper(paper, normalized_by_version, unique, mapping, issues, output_dir)
            stats['unique_refs'] += len(unique)
            stats['papers'] += 1
            if unique:
                stats['papers_with_refs'] += 1
            else:
                stats['papers_without_refs'] += 1
        except Exception as exc:
            issue(issues, paper, '*', 'ERROR', 'DEDUP_EXCEPTION',
                  f'{type(exc).__name__}: {exc}')
        # [SỬA] In sớm sau bài đầu tiên và cập nhật tiến độ theo thời gian.
        now = monotonic()
        if index < len(paper_ids) and now >= next_progress:
            print(f'[PROGRESS] {index:,}/{len(paper_ids):,} papers | last={paper}', flush=True)
            next_progress = now + 15
    print(f"[CORPUS] versions={stats['versions']:,} | "
          f"no_refs={stats['versions_without_refs']:,} | "
          f"refs={stats['raw_refs']:,} -> {stats['unique_refs']:,}")
    return dict(stats)


# [THÊM] Mỗi mã lỗi in một dòng, kèm số lần gặp và một vị trí đại diện.
def _print_issue_summary(issues: list[dict], limit: int) -> None:
    severity_order = {'ERROR': 0, 'FAIL': 1, 'WARN': 2, 'INFO': 3}
    counts_by_code: dict[str, Counter[str]] = defaultdict(Counter)
    examples: dict[str, dict] = {}
    for entry in issues:
        code = entry['code']
        level = entry['severity']
        counts_by_code[code][level] += 1
        current = examples.get(code)
        if current is None or severity_order.get(level, 4) < severity_order.get(current['severity'], 4):
            examples[code] = entry

    ordered_codes = sorted(
        counts_by_code,
        key=lambda code: (severity_order.get(examples[code]['severity'], 4),
                          -counts_by_code[code].total(), code),
    )
    print(f'[ISSUES] {len(issues):,} occurrences | {len(ordered_codes)} codes')
    for code in ordered_codes[:limit]:
        counts = counts_by_code[code]
        severity_counts = ' '.join(
            f'{level}={counts[level]:,}' for level in sorted(counts, key=lambda level: severity_order.get(level, 4))
        )
        example = examples[code]
        location = example['paper']
        if example['version'] not in ('', '*'):
            location += f"/{example['version']}"
        print(f'[ISSUE] {code} | {severity_counts} | example={location}')
    if len(ordered_codes) > limit:
        print(f'[ISSUES] {len(ordered_codes) - limit} more codes in dedup_issues.csv')


def save_reports(report_dir: Path, synthetics: list[dict], issues: list[dict], corpus: dict | None,
                 version_audit: list[dict] | None = None,
                 no_ref_rows: list[dict] | None = None,
                 bbl_audit_rows: list[dict] | None = None) -> None:
    report_dir.mkdir(parents=True, exist_ok=True)
    with (report_dir / 'synthetic_tests.json').open('w', encoding='utf-8') as f:
        json.dump(synthetics, f, ensure_ascii=False, indent=2)
    with (report_dir / 'dedup_issues.json').open('w', encoding='utf-8') as f:
        json.dump(issues, f, ensure_ascii=False, indent=2, default=str)
    with (report_dir / 'dedup_issues.csv').open('w', newline='', encoding='utf-8-sig') as f:
        writer = csv.DictWriter(f, fieldnames=['paper', 'version', 'severity', 'code', 'message', 'evidence'])
        writer.writeheader()
        for r in issues:
            writer.writerow({**r, 'evidence': json.dumps(r.get('evidence'), ensure_ascii=False, default=str)})
    # Every version's individual results and the NO_REF-only subset.
    version_audit = version_audit or []
    no_ref_rows = no_ref_rows or []
    bbl_audit_rows = bbl_audit_rows or []
    bbl_fields = ['paper', 'version', 'file', 'status', 'file_size_bytes',
                  'bibitem_markers', 'raw_count', 'parsed_count', 'exported_count',
                  'roundtrip_count', 'error_codes', 'error_details']
    for filename, records in (
        ('bbl_file_audit.csv', bbl_audit_rows),
        ('bbl_conversion_failures.csv', [r for r in bbl_audit_rows if r['status'] == 'FAIL']),
    ):
        with (report_dir / filename).open('w', newline='', encoding='utf-8-sig') as f:
            writer = csv.DictWriter(f, fieldnames=bbl_fields)
            writer.writeheader()
            for r in records:
                writer.writerow({k: json.dumps(r[k], ensure_ascii=False) if isinstance(r[k], list)
                                 else r[k] for k in bbl_fields})
    (report_dir / 'bbl_file_audit.json').write_text(
        json.dumps(bbl_audit_rows, ensure_ascii=False, indent=2), encoding='utf-8')
    (report_dir / 'bbl_conversion_summary.json').write_text(
        json.dumps({
            'files_checked': len(bbl_audit_rows),
            'ok': sum(r['status'] == 'OK' for r in bbl_audit_rows),
            'warn': sum(r['status'] == 'WARN' for r in bbl_audit_rows),
            'failed': sum(r['status'] == 'FAIL' for r in bbl_audit_rows),
            'issue_codes': dict(Counter(code for r in bbl_audit_rows for code in r['error_codes'])),
        }, ensure_ascii=False, indent=2), encoding='utf-8')
    audit_fields = [
        'paper', 'version', 'in_parsed_structure', 'parsed_status', 'parsed_count',
        'papers_status', 'papers_count', 'bbl_status', 'bbl_count',
        'selected_source', 'all_three_sources_configured', 'raw_selected', 'normalized_selected',
        'primary_reason', 'reason_detail', 'has_cite', 'has_ref_heading',
        'manual_reference_issue', 'manual_reference_evidence',  # [THÊM]
        'declares_bib_resource', 'bibtex_citation_keys', 'bibtex_key_source', 'source_files', 'errors',
    ]
    for filename, records in (
        ('reference_source_coverage.csv', version_audit),
        ('no_reference_versions.csv', no_ref_rows),
    ):
        with (report_dir / filename).open('w', newline='', encoding='utf-8-sig') as f:
            writer = csv.DictWriter(f, fieldnames=audit_fields)
            writer.writeheader()
            for item in records:
                writer.writerow({k: (json.dumps(item.get(k), ensure_ascii=False)
                                     if isinstance(item.get(k), (list, dict)) else item.get(k))
                                 for k in audit_fields})
    (report_dir / 'no_reference_versions.json').write_text(
        json.dumps(no_ref_rows, ensure_ascii=False, indent=2), encoding='utf-8')
    papers_with_refs = {r['paper'] for r in version_audit if r['normalized_selected'] > 0}
    papers_without_refs = {r['paper'] for r in version_audit} - papers_with_refs
    # [SỬA] Lập chỉ mục một lần để ghi báo cáo khi corpus có nhiều bài NO_REF.
    no_ref_rows_by_paper: dict[str, list[dict]] = defaultdict(list)
    for row in no_ref_rows:
        no_ref_rows_by_paper[row['paper']].append(row)
    no_ref_papers = []
    for paper in sorted(papers_without_refs):
        rows = no_ref_rows_by_paper.get(paper, [])
        no_ref_papers.append({
            'paper': paper,
            'versions_checked': len(rows),
            'versions': [r['version'] for r in rows],
            'reasons': sorted({r['primary_reason'] for r in rows}),
            'has_any_merged_tex': any(r['parsed_status'] != 'NO_FILE' for r in rows),
            'has_any_papers_bib': any(r['papers_status'] != 'NO_FILE' for r in rows),
            'has_any_bbl_files': any(r['bbl_status'] != 'NO_FILE' for r in rows),
        })
    (report_dir / 'no_reference_papers.json').write_text(
        json.dumps(no_ref_papers, ensure_ascii=False, indent=2), encoding='utf-8')
    with (report_dir / 'no_reference_papers.csv').open('w', newline='', encoding='utf-8-sig') as f:
        writer = csv.DictWriter(f, fieldnames=[
            'paper', 'versions_checked', 'versions', 'reasons',
            'has_any_merged_tex', 'has_any_papers_bib', 'has_any_bbl_files'])
        writer.writeheader()
        for r in no_ref_papers:
            writer.writerow({k: json.dumps(v, ensure_ascii=False) if isinstance(v, list) else v
                             for k, v in r.items()})
    no_ref_summary = {
        'versions_checked': len(version_audit),
        'versions_without_refs': len(no_ref_rows),
        'versions_with_all_three_configured': sum(bool(r['all_three_sources_configured']) for r in version_audit),
        'papers_without_refs': len(papers_without_refs),
        'reasons': dict(Counter(r['primary_reason'] for r in no_ref_rows)),
        'source_states': {
            label: dict(Counter(r[f'{key}_status'] for r in version_audit))
            for key, label in (('parsed', 'parsed_structure'), ('papers', 'papers'), ('bbl', 'bbl'))
        },
        'requires_review': [f"{r['paper']}/{r['version']}" for r in no_ref_rows],
    }
    (report_dir / 'no_reference_summary.json').write_text(
        json.dumps(no_ref_summary, ensure_ascii=False, indent=2), encoding='utf-8')
    summary = {
        'synthetic': {
            'total': len(synthetics),
            'pass': sum(x['status'] == 'PASS' for x in synthetics),
            'fail': sum(x['status'] == 'FAIL' for x in synthetics),
            'error': sum(x['status'] == 'ERROR' for x in synthetics),
        },
        'corpus': corpus,
        'issue_count': len(issues),
        'issue_by_code': dict(Counter(i['code'] for i in issues)),
        'issue_by_severity': dict(Counter(i['severity'] for i in issues)),
    }
    (report_dir / 'dedup_summary.json').write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding='utf-8')
    # [SỬA] In thư mục một lần. Nội dung chi tiết đã nằm trong CSV/JSON.
    print('[REPORT]', report_dir.resolve())


# [THÊM] Dừng sau entry đầu tiên để kiểm tra từng file xuất.
def _check_exported_bib(folder: Path) -> tuple[Path, str | None, str | None]:
    bib = folder / 'references.bib'
    try:
        info = bib.stat()
        if not S_ISREG(info.st_mode):
            raise OSError('references.bib is not a regular file')
        if info.st_size == 0:
            return bib, 'EMPTY_REFERENCES_BIB', None
        if next(iter_papers_bib_file(bib), None) is None:
            return bib, 'NO_BIBTEX_ENTRIES', None
    except FileNotFoundError:
        return bib, 'MISSING_REFERENCES_BIB', None
    except OSError as exc:
        return bib, None, f'{type(exc).__name__}: {exc}'
    return bib, None, None


# [THÊM] Đếm bài có 0 entry trực tiếp từ các file xuất; không chạy lại extractor/dedup.
def audit_exported_references(
    output_dir: Path, report_dir: Path, *,
    max_papers: int | None = None, only_paper: str | None = None,
) -> Path:
    if iter_papers_bib_file is None:
        raise ImportError('papers_bib_loader.py is required to audit exported references')
    output_dir = output_dir.resolve()
    if not output_dir.is_dir():
        raise FileNotFoundError(f'Reference output directory not found: {output_dir}')
    report_dir = report_dir.resolve()
    folders = sorted(folder for folder in output_dir.iterdir() if folder.is_dir()
                     and (not report_dir.is_relative_to(folder) or _paper_key(folder.name) is not None))
    if only_paper:
        normalized_id = _paper_key(only_paper)
        folders = [folder for folder in folders if folder.name == only_paper
                   or (normalized_id is not None and _paper_key(folder.name) == normalized_id)]
        if not folders:
            raise ValueError(f'Paper directory not found in reference output: {only_paper}')
    folders = folders[:max_papers]

    without_refs = []
    read_errors = []
    with_refs = 0
    print(f'[AUDIT] Checking {len(folders):,} exported papers', flush=True)
    next_progress = monotonic() + 15
    # [SỬA] Chồng thời gian chờ I/O khi quét nhiều file. map giữ thứ tự báo cáo.
    with ThreadPoolExecutor(max_workers=8) as workers:
        for index, (bib, reason, error) in enumerate(workers.map(_check_exported_bib, folders), start=1):
            row = {'paper': bib.parent.name, 'file': bib.relative_to(output_dir).as_posix()}
            if reason:
                without_refs.append({**row, 'reason': reason})
            elif error:
                read_errors.append({**row, 'error': error})
            else:
                with_refs += 1
            now = monotonic()
            if index < len(folders) and now >= next_progress:
                print(f'[PROGRESS] {index:,}/{len(folders):,} papers', flush=True)
                next_progress = now + 15

    report_dir.mkdir(parents=True, exist_ok=True)
    path = report_dir / 'no_reference_papers_from_output.json'
    report = {
        'reference_output': str(output_dir),
        'scope': {'max_papers': max_papers, 'only_paper': only_paper},
        'summary': {
            'papers_checked': len(folders),
            'papers_with_refs': with_refs,
            'papers_without_refs': len(without_refs),
            'papers_with_read_errors': len(read_errors),
            'reasons': dict(sorted(Counter(row['reason'] for row in without_refs).items())),
        },
        'papers_without_refs': without_refs,
        'read_errors': read_errors,
    }
    temporary_path = None
    try:
        with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8',
                                         dir=report_dir, delete=False) as temporary:
            temporary_path = Path(temporary.name)
            json.dump(report, temporary, ensure_ascii=False, indent=2)
            temporary.write('\n')
        temporary_path.replace(path)
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)
    print(f'[AUDIT] papers={len(folders):,} | with_refs={with_refs:,} | '
          f'no_refs={len(without_refs):,} | read_errors={len(read_errors):,}')
    print('[REPORT]', path)
    return path


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--root', type=Path, default=None,
                    help='Run the detailed source audit against parsed_structure')
    ap.add_argument('--papers-dir', type=Path, default=None)
    ap.add_argument('--bbl-dir', type=Path, default=None)
    ap.add_argument('--output', type=Path, default=None,
                    help='Exported reference directory (default: reference_output in export-only mode)')
    ap.add_argument('--report-dir', type=Path, default=Path('dedup_audit_reports'))
    ap.add_argument('--max-papers', type=int, default=None)
    ap.add_argument('--only-paper', type=str, default=None)
    ap.add_argument('--print-limit', type=int, default=50,
                    help='Maximum number of representative issue codes to print')
    ap.add_argument('--skip-synthetic', action='store_true',
                    help='Khong chay 8 test nhan tao, chi audit corpus')
    args = ap.parse_args()
    if args.max_papers is not None and args.max_papers < 1:
        ap.error('--max-papers must be >= 1')
    if args.print_limit < 0:
        ap.error('--print-limit must be >= 0')
    # [SỬA] Chế độ mặc định chỉ nhận reference_output và ghi một JSON các bài 0 ref.
    if args.root is None:
        try:
            audit_exported_references(args.output or Path('reference_output'), args.report_dir,
                                      max_papers=args.max_papers, only_paper=args.only_paper)
        except (ImportError, OSError, ValueError) as exc:
            ap.error(str(exc))
        return
    if args.papers_dir and (find_papers_bib_files is None or parse_papers_bib_file is None):
        ap.error('Thieu papers_bib_loader.py trong cung folder reference_pipeline/')
    issues: list[dict] = []
    if args.root and (args.papers_dir is None or args.bbl_dir is None):
        print('[WARN] Source coverage is incomplete. Check --papers-dir and --bbl-dir.')
    synthetic = [] if args.skip_synthetic else run_synthetic(issues)
    corpus = None
    version_audit: list[dict] = []
    no_ref_rows: list[dict] = []
    bbl_audit_rows: list[dict] = []
    if args.root:
        corpus = run_corpus(args.root, args.papers_dir, args.bbl_dir, args.output,
                            args.max_papers, args.only_paper, issues,
                            version_audit, no_ref_rows, bbl_audit_rows)
    save_reports(args.report_dir, synthetic, issues, corpus, version_audit,
                 no_ref_rows, bbl_audit_rows)
    _print_issue_summary(issues, args.print_limit)


if __name__ == '__main__':
    main()
