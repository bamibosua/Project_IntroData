"""Milestone 2, member 2: cleanup, math normalization, and smallest elements.

Input is the ACTUAL output of member 1, not a hypothetical nested tree:
  outline.json: {publication_key, version, nodes, body_segments, ...}
  merged.tex: original text; body_segments[*].span are CHARACTER offsets.

Output: same flat node schema (node_id, kind, parent_id, order, ...), with added
paragraph, list, item, sentence, block_formula, figure nodes. Tables are figures
with subtype='table'. Member 4 owns citation key replacement, dedup, and IDs.
"""
from __future__ import annotations

import argparse
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
import uuid
from typing import Any

if __package__:
    from .source_repairs import apply_source_repairs
    from .tex_syntax import (
        BODY_DEFINITION_RE,
        CITATION_RE,
        HEADER_SIGNATURES,
        MATH_ENVS,
        OPAQUE_ENVS,
        _EXTRA_BOXES,
        _EXTRA_OPAQUE,
        _EXTRA_PROSE,
        _IGNORED_ENVS,
        _PAREN_ALIASES,
        arg_at,
        declared_verbatim_environments,
        definition_end,
        discarded_end,
        document_boundary,
        find_env_end,
        header_command_end,
        macro_end,
        strip_comments,
    )
    from .math_normalization import (
        canonical_math,
        declaration_aliases,
        expand_declaration_aliases,
        expand_math_closers,
        math_aliases,
        math_closing_macros,
        math_token,
    )
    from .text_splitting import (
        normalize_prose_macros,
        normalize_text,
        paragraph_chunks,
        rendered_tex,
        text_macro_definitions,
    )
    from .leaf_builder import (
        _Builder,
        _transform,
        validate_outline,
    )
else:
    from source_repairs import apply_source_repairs
    from tex_syntax import (
        BODY_DEFINITION_RE,
        CITATION_RE,
        HEADER_SIGNATURES,
        MATH_ENVS,
        OPAQUE_ENVS,
        _EXTRA_BOXES,
        _EXTRA_OPAQUE,
        _EXTRA_PROSE,
        _IGNORED_ENVS,
        _PAREN_ALIASES,
        arg_at,
        declared_verbatim_environments,
        definition_end,
        discarded_end,
        document_boundary,
        find_env_end,
        header_command_end,
        macro_end,
        strip_comments,
    )
    from math_normalization import (
        canonical_math,
        declaration_aliases,
        expand_declaration_aliases,
        expand_math_closers,
        math_aliases,
        math_closing_macros,
        math_token,
    )
    from text_splitting import (
        normalize_prose_macros,
        normalize_text,
        paragraph_chunks,
        rendered_tex,
        text_macro_definitions,
    )
    from leaf_builder import (
        _Builder,
        _transform,
        validate_outline,
    )


def transform(merged: str | None, outline: dict[str, Any]) -> dict[str, Any]:
    """Apply document-local declarations without leaking state between papers."""
    text = strip_comments(merged or '')
    extra = set(re.findall(r'\\lstnewenvironment\s*\{([A-Za-z0-9*@_-]+)\}', text))
    for alias, base in re.findall(
            r'\\(?:Define|Recustom)VerbatimEnvironment\s*\{([A-Za-z0-9*@_-]+)\}\s*\{([A-Za-z0-9*@_-]+)\}', text):
        if base in OPAQUE_ENVS: extra.add(alias)
    extra.update(declared_verbatim_environments(text))
    boundary = document_boundary(text)
    preamble = text[:boundary[0]] if boundary else text
    theorem_envs = {name.rstrip('*') for name in re.findall(
        r'\\newtheorem\*?\s*\{([A-Za-z0-9*@_-]+)\}', preamble)} - MATH_ENVS
    # Only zero-argument box declarations have a known signature here.
    boxes = set(re.findall(r'\\newtcolorbox\s*(?:\[[^\]]*\])?\s*\{([A-Za-z0-9*@_-]+)\}\s*(?:\[0\]\s*)?\{', preamble))
    # Like Verbatim, the standard comment environment can be supplied by a
    # package loaded indirectly by a class. Honor an explicit include override.
    ignored = {'comment'}
    if re.search(r'\\includecomment\s*\{comment\}', preamble):
        ignored.clear()
    if re.search(r'\\(?:re)?newenvironment\*?\s*\{comment\}', preamble):
        ignored.clear()
    parens = {}
    for match in re.finditer(
            r'\\(?:def\s*(\\[()])|(?:re)?newcommand\s*\{\s*(\\[()])\s*\})\s*'
            r'\{\s*\\(left|right)\s*([()])\s*\}', preamble):
        name = match.group(1) or match.group(2)
        if (name, match.group(3), match.group(4)) in {(r'\(', 'left', '('), (r'\)', 'right', ')')}:
            parens[name] = '\\' + match.group(3) + match.group(4)
    opaque_token = _EXTRA_OPAQUE.set(frozenset(extra))
    paren_token = _PAREN_ALIASES.set(parens)
    ignored_token = _IGNORED_ENVS.set(frozenset(ignored))
    prose_token = _EXTRA_PROSE.set(frozenset(theorem_envs))
    boxes_token = _EXTRA_BOXES.set(frozenset(boxes))
    try:
        result = _transform(merged, outline)
        aliases = text_macro_definitions(merged or '')
        counts = Counter()
        candidates = [r'(?:url|nolinkurl|href)(?![A-Za-z@])', r'[%&#_$]']
        candidates.extend(re.escape(name[1:]) + r'(?![A-Za-z@])' for name in aliases)
        candidate = re.compile(r'\\(?:' + '|'.join(candidates) + ')')
        cache = {}
        for node in result['nodes']:
            if node['kind'] in {'document', 'block_formula'} or node.get('subtype') == 'listing': continue
            content = node.get('content')
            if content and candidate.search(content):
                if content not in cache:
                    changes = Counter()
                    cache[content] = (normalize_prose_macros(content, aliases, changes), changes)
                node['content'], changes = cache[content]
                counts.update(changes)
        result['text_macro_normalization'] = {'resolved_definitions': aliases,
                                               'replacements_including_aggregate_nodes': dict(counts)}
        return result
    finally:
        _EXTRA_BOXES.reset(boxes_token)
        _EXTRA_PROSE.reset(prose_token)
        _IGNORED_ENVS.reset(ignored_token)
        _PAREN_ALIASES.reset(paren_token)
        _EXTRA_OPAQUE.reset(opaque_token)

def summarize(results: list[dict[str, Any]]) -> dict[str, Any]:
    stats = Counter()
    papers = set()
    keys = set()
    per_version = []
    for result in results:
        paper = result['publication_key']; version = result['version']
        if (paper, version) in keys:
            raise ValueError(f'Duplicate paper version in input: {paper} v{version}')
        keys.add((paper, version)); papers.add(paper)
        c = result['leaf_counts']
        stats.update(c)
        per_version.append({'publication_key':paper,'version':version,'status':result['status'],
                            **c,'total_leaves':result['total_leaves'],
                            **{key: result[key] for key in ('run_id', 'cleanup_status', 'output_file', 'output_sha256')
                               if key in result}})
    return {'documents':len(results), 'publications':len(papers),
            'empty_versions':sum(x['status'] != 'ok' for x in results),
            'leaf_counts':{k:stats[k] for k in ('sentence','block_formula','figure','table')},
            'total_leaves':sum(stats.values()),'per_version':sorted(per_version,key=lambda x:(x['publication_key'],x['version'])),
            'count_stage':'before_content_deduplication'}

def discover(root: Path, *, allow_empty: bool = False) -> list[tuple[Path, Path | None]]:
    """Find every outline file below root, including v2/v3 and empty versions."""
    if not root.is_dir(): raise FileNotFoundError(f'Input directory does not exist: {root}')
    outlines = sorted(root.rglob('outline.json'))
    if not outlines and not allow_empty: raise FileNotFoundError(f'No outline.json found below {root}')
    return [(p, p.with_name('merged.tex') if p.with_name('merged.tex').exists() else None) for p in outlines]

def run_pairs(pairs: list[tuple[Path, Path | None]], output_dir: Path) -> dict[str, Any]:
    """Process a batch without misclassifying upstream failures as PDF-only.

    Successful/explicitly empty versions appear in per_version. Upstream parse
    failures and bad input pairs appear separately in failed_records and never
    contribute to the leaf counts or empty-version counts.
    """
    output_dir.mkdir(parents=True, exist_ok=True)
    # Old backups are not part of any current dataset. Remove only this exact
    # generated filename below the explicitly selected output directory.
    resolved_output = output_dir.resolve()
    for old_backup in output_dir.glob('*/v*/cleaned_nodes.previous.json'):
        if not old_backup.resolve().is_relative_to(resolved_output):
            raise ValueError(f'Backup path escapes output directory: {old_backup}')
        old_backup.unlink()
    results: list[dict[str, Any]] = []
    failures: list[dict[str, Any]] = []
    next_progress = 10
    run_id = uuid.uuid4().hex
    seen: dict[tuple[str, int], Path] = {}
    for outline_file, merged_file in pairs:
        outline: dict[str, Any] = {}
        out: Path | None = None
        try:
            outline = json.loads(outline_file.read_text(encoding='utf-8'))
            if not isinstance(outline, dict):
                outline = {}
                raise ValueError('Outline must be a JSON object')
            paper = outline.get('publication_key')
            version = outline.get('version')
            if (not isinstance(paper, str) or not paper or paper in {'.', '..'}
                    or any(ch in paper for ch in '/\\:') or type(version) is not int or version < 1):
                raise ValueError('Invalid publication_key or version in outline')
            out = output_dir / paper / f'v{version}' / 'cleaned_nodes.json'
            out.parent.mkdir(parents=True, exist_ok=True)
            identity = (paper, version)
            if identity in seen:
                # Invalidate the first result too: neither input is authoritative.
                prior = next((r for r in results if (r['publication_key'], r['version']) == identity), None)
                if prior is not None:
                    results.remove(prior)
                    # This was written by the current run.
                    out.unlink(missing_ok=True)
                    failures.append({'outline': str(seen[identity]), 'publication_key': paper,
                                     'version': version, 'input_status': prior['status'],
                                     'reason': 'Duplicate publication/version in batch',
                                     'upstream_diagnostics': []})
                raise ValueError(f'Duplicate publication/version in batch: {paper} v{version}')
            seen[identity] = outline_file
            write_run_record(out, run_id, 'processing')
            # Invalidate stale results before processing. Failed reruns must
            # not leave old data at the canonical path or produce a backup.
            out.unlink(missing_ok=True)
            # Avoid trying to parse an outline whose gathering stage has failed.
            # This is not equivalent to a PDF-only (empty/no_tex) version.
            if outline.get('status') == 'failed':
                raise ValueError('upstream gathering/parsing status is failed')
            merged = merged_file.read_text(encoding='utf-8') if merged_file else None
            parsed = transform(merged, outline)
            parsed['run_id'] = run_id
            # Write silently, replacing a previous result for this paper/version.
            payload = json.dumps(parsed, ensure_ascii=False, indent=2).encode('utf-8')
            atomic_write(out, payload)
            digest = hashlib.sha256(payload).hexdigest()
            write_run_record(out, run_id, parsed['cleanup_status'], output_sha256=digest)
            # Summary needs only these fields; release each full tree after writing.
            results.append({key: parsed[key] for key in
                            ('publication_key', 'version', 'status', 'leaf_counts', 'total_leaves',
                             'cleanup_status', 'run_id')} | {'output_file': str(out.resolve()), 'output_sha256': digest})
        except (ValueError, TypeError, KeyError, FileNotFoundError, OSError) as error:
            record = {
                'outline': str(outline_file),
                'publication_key': outline.get('publication_key', outline_file.parent.parent.name),
                'version': outline.get('version', outline_file.parent.name),
                'input_status': outline.get('status', 'unknown'),
                'reason': str(error),
                'upstream_diagnostics': outline.get('diagnostics', []),
            }
            failures.append(record)
            if out is not None:
                try:
                    write_run_record(out, run_id, 'failed', reason=str(error))
                except OSError as status_error:
                    record['run_record_error'] = str(status_error)
        completed = len(results) + len(failures)
        while next_progress <= 100 and completed * 100 >= len(pairs) * next_progress:
            print(f"[{next_progress}%] {completed}/{len(pairs)} IDs/versions processed "
                  f"(successful/empty: {len(results)}, failed: {len(failures)})", flush=True)
            next_progress += 10
    summary = summarize(results)
    summary['attempted_versions'] = len(pairs)
    summary['failed_versions'] = len(failures)
    summary['failed_records'] = failures
    summary['successful_or_empty_versions'] = len(results)
    summary['run_id'] = run_id
    summary['run_status'] = 'failed' if failures else 'completed'
    (output_dir / 'summary.json').write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding='utf-8')
    return summary

def atomic_write(path: Path, payload: bytes) -> None:
    """Publish complete bytes by replacing a temp file on the same filesystem."""
    temp_path = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix=f'.{path.name}.',
                                         suffix='.tmp', delete=False) as handle:
            temp_path = Path(handle.name)
            handle.write(payload)
        os.replace(temp_path, path)
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)

def write_run_record(out: Path, run_id: str, status: str, **extra: Any) -> None:
    """Record whether the output is valid for the current run."""
    record = {'run_id': run_id, 'status': status,
              'valid_for_run': status in {'completed', 'completed_with_warnings', 'empty'},
              'output_file': str(out.resolve()), **extra}
    atomic_write(out.with_name('cleanup_run.json'),
                 json.dumps(record, ensure_ascii=False, indent=2).encode('utf-8'))

def _make_empty_outline(publication_key: str, version: int, status: str) -> dict[str, Any]:
    """Document-only skeleton for a version explicitly declared PDF-only."""
    root = f'{publication_key}@v{version}#document'
    return {'schema_version': 1, 'stage': 'outline',
            'publication_key': publication_key, 'version': version,
            'status': status, 'root_node_id': root,
            'nodes': [{'node_id': root, 'kind': 'document', 'parent_id': None,
                       'order': 0, 'span': [0, 0]}],
            'body_segments': [], 'diagnostics': ['no LaTeX source available']}

def add_manifest_empties(summary: dict[str, Any], output_dir: Path, manifest_file: Path) -> dict[str, Any]:
    """Include PDF-only versions missing outline.json; do not invent missing data.

    Manifest: [{"publication_key":"2511-11709","version":2,
                "status":"empty_no_tex"}, ...].
    Only explicitly non-ok records may be synthesized. All 'ok' versions must
    have been discovered from their genuine outline/merged.tex pair.
    """
    raw = json.loads(manifest_file.read_text(encoding='utf-8'))
    records = raw['versions'] if isinstance(raw, dict) and 'versions' in raw else raw
    if not isinstance(records, list): raise ValueError('Expected a list of manifest version records')
    existing_rows = {(x['publication_key'], x['version']): x for x in summary['per_version']}
    existing = set(existing_rows)
    publications = {x['publication_key'] for x in summary['per_version']}
    summary.setdefault('run_id', uuid.uuid4().hex)
    summary.setdefault('run_status', 'failed' if summary.get('failed_versions') else 'completed')
    failed = {(x['publication_key'], str(x['version'])) for x in summary.get('failed_records', [])}
    # Validate the complete inventory before creating any new empty outputs.
    # A bad later record must not leave partially updated coverage statistics.
    pending = []
    manifest_ids: set[tuple[str, int]] = set()
    for row in records:
        if not isinstance(row, dict): raise ValueError('Manifest records must be JSON objects')
        paper = row['publication_key']; version = row['version']
        if (not isinstance(paper, str) or not paper or paper in {'.', '..'}
                or any(ch in paper for ch in '/\\:') or type(version) is not int or version < 1):
            raise ValueError('Invalid publication_key or version in manifest')
        status = row['status']
        identity = (paper, version)
        if identity in manifest_ids:
            raise ValueError(f'Duplicate manifest version: {paper} v{version}')
        manifest_ids.add(identity)
        if identity in existing:
            previous = existing_rows[identity]
            if (status == 'ok') != (previous['status'] == 'ok'):
                raise ValueError(f'Manifest conflicts with processed input: {paper} v{version}')
            if status != 'ok': transform(None, _make_empty_outline(paper, version, status))
            continue
        if (paper, str(version)) in failed:
            raise ValueError(f'Manifest conflicts with failed input: {paper} v{version}')
        if status == 'ok': raise ValueError(f'Missing files for declared TeX version: {paper} v{version}')
        parsed = transform(None, _make_empty_outline(paper, version, status))
        pending.append((paper, version, status, parsed))
    for paper, version, status, parsed in pending:
        out = output_dir / paper / f'v{version}' / 'cleaned_nodes.json'
        out.parent.mkdir(parents=True, exist_ok=True)
        parsed['run_id'] = summary['run_id']
        payload = json.dumps(parsed, ensure_ascii=False, indent=2).encode('utf-8')
        atomic_write(out, payload)
        digest = hashlib.sha256(payload).hexdigest()
        write_run_record(out, summary['run_id'], 'empty', output_sha256=digest)
        summary['per_version'].append({'publication_key': paper, 'version': version, 'status': status,
                  **parsed['leaf_counts'], 'total_leaves': 0, 'cleanup_status': 'empty',
                  'run_id': summary['run_id'], 'output_file': str(out.resolve()), 'output_sha256': digest})
        summary['documents'] += 1
        summary['empty_versions'] += 1
        summary['attempted_versions'] = summary.get('attempted_versions', len(existing)) + 1
        summary['successful_or_empty_versions'] = len(summary['per_version'])
        publications.add(paper)
        summary['publications'] = len(publications)
        existing.add((paper, version))
    summary['successful_or_empty_versions'] = len(summary['per_version'])
    summary['publications'] = len({x['publication_key'] for x in summary['per_version']})
    summary['per_version'].sort(key=lambda x:(x['publication_key'],x['version']))
    (output_dir / 'summary.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding='utf-8')
    return summary

def main() -> int:
    p=argparse.ArgumentParser(description='Member 2: parse actual merged.tex + outline.json')
    g=p.add_mutually_exclusive_group(required=True)
    g.add_argument('--input-root',type=Path,help='Folder containing paper/version/outline.json + merged.tex')
    g.add_argument('--outline',type=Path,help='Single outline.json file')
    p.add_argument('--merged',type=Path,help='Single merged.tex (not required for empty versions)')
    p.add_argument('--output-dir',type=Path,required=True)
    p.add_argument('--manifest',type=Path,help='Optional explicit version inventory including PDF-only records')
    opts=p.parse_args()
    if opts.outline:
        candidate=opts.merged or opts.outline.with_name('merged.tex')
        pairs=[(opts.outline,candidate if candidate.exists() else None)]
    else: pairs=discover(opts.input_root, allow_empty=opts.manifest is not None)
    summary=run_pairs(pairs, opts.output_dir)
    if opts.manifest:
        try:
            summary=add_manifest_empties(summary, opts.output_dir, opts.manifest)
        except (ValueError, KeyError, TypeError, OSError) as exc:
            summary['run_status'] = 'failed'
            summary['manifest_error'] = str(exc)
            (opts.output_dir / 'summary.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding='utf-8')
            print(f'Manifest error: {exc}')
            return 1
    if summary.get('failed_versions', 0) > 0:
        print(f"{summary['failed_versions']} error version . Detail is saved at {(opts.output_dir / 'summary.json')}")
        return 1
    return 0


if __name__ == "__main__":
    main()
