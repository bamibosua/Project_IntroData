"""Hierarchy outline builder and leaf-level AST validation."""
from __future__ import annotations

from collections import Counter
import hashlib
from typing import Any

if __package__:
    from .source_repairs import apply_source_repairs
    from .tex_syntax import (
        ALGORITHM_ENVS,
        BOX_ENVS,
        CITATION_RE,
        CMD_RE,
        ENV_RE,
        FLOAT_ENVS,
        INLINE_TEXT_ARITY,
        ITEM_RE,
        LIST_ENVS,
        MATH_ENVS,
        PROSE_RUN_RE,
        ROOT_METADATA_OPTIONS,
        SKIP_MACROS,
        _EXTRA_BOXES,
        _PAREN_ALIASES,
        arg_at,
        box_open_end,
        command_args_end,
        definition_end,
        discarded_end,
        document_boundary,
        extract_labels,
        find_env_end,
        header_command_end,
        layout_command_end,
        macro_end,
        metadata_end,
        opaque_envs,
        prose_envs,
        strip_comments,
        verb_end,
    )
    from .math_normalization import (
        canonical_math,
        declaration_aliases,
        expand_declaration_aliases,
        expand_math_aliases,
        expand_math_closers,
        math_aliases,
        math_closing_macros,
        math_token,
    )
    from .text_splitting import (
        normalize_text,
        paragraph_chunks,
        rendered_tex,
        sentence_split,
    )
else:
    from source_repairs import apply_source_repairs
    from tex_syntax import (
        ALGORITHM_ENVS,
        BOX_ENVS,
        CITATION_RE,
        CMD_RE,
        ENV_RE,
        FLOAT_ENVS,
        INLINE_TEXT_ARITY,
        ITEM_RE,
        LIST_ENVS,
        MATH_ENVS,
        PROSE_RUN_RE,
        ROOT_METADATA_OPTIONS,
        SKIP_MACROS,
        _EXTRA_BOXES,
        _PAREN_ALIASES,
        arg_at,
        box_open_end,
        command_args_end,
        definition_end,
        discarded_end,
        document_boundary,
        extract_labels,
        find_env_end,
        header_command_end,
        layout_command_end,
        macro_end,
        metadata_end,
        opaque_envs,
        prose_envs,
        strip_comments,
        verb_end,
    )
    from math_normalization import (
        canonical_math,
        declaration_aliases,
        expand_declaration_aliases,
        expand_math_aliases,
        expand_math_closers,
        math_aliases,
        math_closing_macros,
        math_token,
    )
    from text_splitting import (
        normalize_text,
        paragraph_chunks,
        rendered_tex,
        sentence_split,
    )


class _Builder:
    def __init__(self, outline: dict[str, Any]):
        self.outline = outline
        self.root = outline['root_node_id']
        self.prefix = f"{outline['publication_key']}@v{outline['version']}"
        self.counts: Counter[str] = Counter()
        self.nodes: list[dict[str, Any]] = [dict(node) for node in outline['nodes']]
        self.temp_ids = {x['node_id'] for x in self.nodes}
        self.generated_index = 0
        self.diagnostics: list[str] = []
        self.macro_definitions: list[dict[str, Any]] = []
        self.source_repairs: list[dict[str, Any]] = []
        self.heading_text: dict[str, str] = {}

    def add(self, kind: str, parent: str, content: str = "", subtype: str | None = None,
            source_segment_span: list[int] | None = None,
            labels: list[str] | None = None) -> str:
        self.generated_index += 1
        nid = f"{self.prefix}#m2_{self.generated_index:06d}"
        while nid in self.temp_ids:
            # Input IDs may already use the m2_ prefix: never crash on assert.
            self.generated_index += 1
            nid = f"{self.prefix}#m2_{self.generated_index:06d}"
        self.temp_ids.add(nid)
        node: dict[str, Any] = {"node_id": nid, "kind": kind, "parent_id": parent,
                                "content": content, "order": 0}
        if subtype is not None: node['subtype'] = subtype
        if labels: node['labels'] = labels
        if source_segment_span is not None: node['source_segment_span'] = source_segment_span
        self.nodes.append(node)
        self.counts[kind if kind != "figure" else ('table' if subtype == 'table' else 'figure')] += 1
        return nid

    def make_paragraph(self, parent: str, content: str, origin: list[int]) -> None:
        clean = normalize_text(content)
        if not clean: return
        sentences = sentence_split(clean)
        if not sentences: return
        p = self.add('paragraph', parent, content=clean, source_segment_span=origin)
        for sentence in sentences:
            self.add('sentence', p, sentence, source_segment_span=origin)

    def consume_list(self, parent: str, env_text: str, env: str, origin: list[int]) -> None:
        r"""List is a branch, each \item another branch. Handle nested lists."""
        begin = ENV_RE.match(env_text)
        endpos = find_env_end(env_text, 0, env)
        if not begin or endpos is None:
            self.diagnostics.append(f'Unclosed list environment {env}'); return
        inside = env_text[begin.end():endpos[0]]
        list_id = self.add('list', parent, content=normalize_text(inside),
                           subtype=env, source_segment_span=origin)
        items: list[str] = []
        boundaries: list[int] = []
        i = 0
        while i < len(inside):
            literal_end = verb_end(inside, i) if inside[i] == '\\' else None
            opaque_end = (metadata_end(inside, i)
                          if inside[i] == '\\' and CITATION_RE.match(inside, i) else None)
            if opaque_end is not None:
                i = opaque_end; continue
            math = math_token(inside, i)
            if literal_end is not None or math is not None:
                i = literal_end if literal_end is not None else math[0]
                continue
            tok = ENV_RE.match(inside, i)
            if tok and tok.group(1) == 'begin':
                end = find_env_end(inside, i, tok.group(2))
                if end: i = end[1]; continue
            m = ITEM_RE.match(inside, i)
            if m:
                boundaries.append(i)
                i = m.end()
                while i < len(inside) and inside[i].isspace(): i += 1
                label = arg_at(inside, i, '[', ']')
                if label: i = label[1]
                continue
            if inside[i] == '\\':
                i = definition_end(inside, i) or macro_end(inside, i)
                continue
            i += 1
        if not boundaries:
            self.consume(list_id, inside, origin)
            return
        for index, start in enumerate(boundaries):
            token = ITEM_RE.match(inside, start)
            assert token
            nextpos = boundaries[index+1] if index+1 < len(boundaries) else len(inside)
            body_start = token.end()
            while body_start < nextpos and inside[body_start].isspace(): body_start += 1
            label = arg_at(inside, body_start, '[', ']')
            if label: body_start = label[1]
            body = inside[body_start:nextpos]
            label_text = normalize_text(label[0]) if label else ''
            # A description label is semantic content, not just metadata; the
            # eventual elements table only guarantees a `content` column.
            semantic_body = body
            if env == 'description' and label_text:
                semantic_body = label_text + (': ' + body.lstrip() if body.strip() else '')
            item_id = self.add('item', list_id, content=normalize_text(semantic_body), source_segment_span=origin)
            if label:
                self.nodes[-1]['item_label'] = label_text
            self.consume(item_id, semantic_body, origin)

    def consume(self, parent: str, text: str, origin: list[int]) -> None:
        """Scan prose/paragraphs, math blocks, floats and lists in source order."""
        if not text or not text.strip(): return
        text = rendered_tex(strip_comments(text))
        # Paragraphs require genuine blank lines (not physical LaTeX line wraps).
        chunks: list[str] = []

        def flush() -> None:
            if chunks:
                part = "".join(chunks)
                chunks.clear()
                for paragraph in paragraph_chunks(part):
                    if paragraph.strip(): self.make_paragraph(parent, paragraph, origin)

        i = 0
        while i < len(text):
            if (run := PROSE_RUN_RE.match(text, i)) is not None:
                chunks.append(run.group()); i = run.end(); continue
            # Consume a line break as one token, never scan its second slash
            # as the start of an environment or another control word.
            if text.startswith('\\\\', i):
                chunks.append(text[i:i+2]); i += 2; continue
            if (end := discarded_end(text, i)) is not None:
                chunks.append(' '); i = end; continue
            opaque = ENV_RE.match(text, i)
            if opaque and opaque.group(1) == 'begin' and opaque.group(2) in opaque_envs():
                ending = find_env_end(text, i, opaque.group(2))
                if ending:
                    flush()
                    # Code listings are an opaque non-prose object. We retain the
                    # source as one atomic node in the allowed 3-leaf taxonomy.
                    self.add('figure', parent, text[i:ending[1]], subtype='listing', source_segment_span=origin)
                    i = ending[1]; continue
            if text[i] == "\\" and (end := verb_end(text, i)) is not None:
                chunks.append(text[i:end]); i = end; continue
            if (text[i] == '\\' and CITATION_RE.match(text, i)
                    and (end := metadata_end(text, i)) is not None):
                chunks.append(text[i:end]); i = end; continue
            declaration = definition_end(text, i)
            if declaration is not None:
                self.macro_definitions.append({'source': text[i:declaration],
                                               'source_segment_span': origin})
                chunks.append(' '); i = declaration; continue
            if (end := header_command_end(text, i)) is not None:
                chunks.append(' '); i = end; continue
            layout_end = layout_command_end(text, i)
            if layout_end is not None:
                chunks.append(' '); i = layout_end; continue
            if (math := math_token(text, i)) is not None:
                end, form, body = math
                if form != 'inline':
                    flush()
                    self.add('block_formula', parent, canonical_math(form, body)[1], source_segment_span=origin,
                             labels=extract_labels(body)[1])
                else:
                    chunks.append(canonical_math(form, body)[1])
                i = end; continue
            m = ENV_RE.match(text, i)
            if m and m.group(1) == 'begin':
                env = m.group(2)
                if env in MATH_ENVS:
                    raise ValueError(f'Unclosed math environment {env} in segment {origin}')
                if env == 'thebibliography':
                    flush()
                    end = find_env_end(text, i, env)
                    if end is None:
                        self.diagnostics.append('Unclosed thebibliography; remaining reference text excluded')
                        return
                    i = end[1]; continue
                if env in FLOAT_ENVS | LIST_ENVS | ALGORITHM_ENVS:
                    end = find_env_end(text, i, env)
                    if end:
                        flush()
                        if env in LIST_ENVS:
                            self.consume_list(parent, text[i:end[1]], env, origin)
                        else:
                            blob = text[i:end[1]]
                            # Placement option has no semantic value.
                            self.add('figure', parent, normalize_text(blob),
                                     subtype=('algorithm' if env in ALGORITHM_ENVS else
                                              'table' if env.startswith(('table', 'tabular', 'longtable')) else 'figure'),
                                     source_segment_span=origin, labels=extract_labels(blob)[1])
                        i = end[1]; continue
                    self.diagnostics.append(f'Unclosed {env} environment in segment {origin}')
                if (box_end := box_open_end(text, i)) is not None:
                    flush(); i = box_end; continue
                if env.rstrip('*') in prose_envs():
                    flush()
                    i = m.end()
                    # An optional theorem/proof title is semantic text.
                    j = i
                    while j < len(text) and text[j].isspace(): j += 1
                    title = arg_at(text, j, '[', ']')
                    if title:
                        chunks.append(title[0] + ': '); i = title[1]
                    continue
            if m and m.group(1) == 'end' and (m.group(2).rstrip('*') in prose_envs() or m.group(2) in BOX_ENVS | _EXTRA_BOXES.get()):
                flush(); i = m.end(); continue
            cmd = CMD_RE.match(text, i)
            if cmd and parent == self.root and cmd.group(1) in ROOT_METADATA_OPTIONS:
                # Metadata has one required argument. Extra braced groups
                # belong to following prose and must remain in the input.
                end = command_args_end(text, cmd.end(),
                                       optional=ROOT_METADATA_OPTIONS[cmd.group(1)], required=1)
                if end is not None:
                    i = end
                    continue
            if cmd and cmd.group(1) == 'includegraphics':
                # graphicx has one optional group; graphics also accepts two
                # for the legacy bounding-box syntax. Both take one filename.
                end = command_args_end(text, cmd.end(), optional=2, required=1)
                if end is not None:
                    flush()
                    self.add('figure', parent, normalize_text(text[i:end]),
                             subtype='figure', source_segment_span=origin)
                    i = end
                    continue
            if cmd and cmd.group(1) in INLINE_TEXT_ARITY:
                name = cmd.group(1)
                end = command_args_end(text, cmd.end(),
                                       optional=int(name in {'footnote', 'textcolor'}),
                                       required=INLINE_TEXT_ARITY[name])
                if end is not None:
                    # Keep inline arguments with their command. An apparent
                    # graphics command inside e.g. texttt is not a standalone figure.
                    chunks.append(text[i:end])
                    i = end
                    continue
            if cmd and cmd.group(1) in SKIP_MACROS:
                i = cmd.end()
                while i < len(text) and text[i] in ' \t': i += 1
                if i < len(text) and text[i] == '{':
                    arg = arg_at(text, i)
                    if arg: i = arg[1]
                continue
            chunks.append(text[i]); i += 1
        flush()

    def finish(self, merged_length: int) -> dict[str, Any]:
        # Restore natural child order across headings and generated leaves.
        # The source span identifies the segment (coarse for generated leaves),
        # so within the same segment retain creation order.
        def source_key(node: dict[str, Any]) -> int:
            span = node.get('span') or node.get('source_segment_span')
            return int(span[0]) if span else 0
        self.nodes.sort(key=source_key)
        siblings: Counter[str] = Counter()
        for pos, node in enumerate(self.nodes):
            node['node_role'] = ('content' if node['kind'] in {'sentence', 'block_formula', 'figure'}
                                 else 'structure')
            node['content_role'] = ('atomic' if node['node_role'] == 'content' else
                                    'aggregate' if node['kind'] in {'paragraph', 'list', 'item'} else 'title')
            # The output table needs a string content even on non-leaf nodes.
            if node['kind'] == 'heading':
                node['content'] = normalize_text(self.heading_text.get(
                    node['node_id'], node.get('title_raw', node.get('content', ''))))
            elif node['kind'] == 'document':
                node['content'] = f"Version {self.outline['version']} root"
            if 'order' in node: node['outline_order'] = node['order']
            parent = node.get('parent_id')
            node['order'] = siblings[parent]
            siblings[parent] += 1
            node['m2_traversal_index'] = pos
        out = {k: v for k, v in self.outline.items() if k not in {'nodes', 'body_segments', 'source_map', 'source_hashes'}}
        out['stage'] = 'cleanup_leaves'
        out['source_stage'] = self.outline.get('stage', 'outline')
        out['nodes'] = self.nodes
        out['macro_definitions'] = self.macro_definitions
        if self.source_repairs:
            out['source_repairs'] = self.source_repairs
        out['source_merged_length'] = merged_length
        out['leaf_counts'] = {k: self.counts[k] for k in ('sentence', 'block_formula', 'figure', 'table')}
        out['total_leaves'] = sum(out['leaf_counts'].values())
        out['diagnostics'] = [*self.outline.get('diagnostics', []), *self.diagnostics]
        out['input_status'] = self.outline['status']
        out['cleanup_status'] = ('empty' if self.outline['status'] != 'ok' else
                                 'completed_with_warnings' if self.diagnostics else 'completed')
        return out

def validate_outline(outline: dict[str, Any], merged_length: int) -> None:
    """Require one connected tree and disjoint source slices before generating leaves."""
    nodes = outline['nodes']
    ids = [n['node_id'] for n in nodes]
    if any(not isinstance(nid, str) or not nid for nid in ids):
        raise ValueError('Node IDs must be nonempty strings')
    if len(set(ids)) != len(ids): raise ValueError('Duplicate node_id in outline')
    by_id = {n['node_id']: n for n in nodes}
    root = outline['root_node_id']
    if root not in by_id or by_id[root].get('kind') != 'document':
        raise ValueError('root_node_id must identify a document node')
    if by_id[root].get('parent_id') is not None:
        raise ValueError('Root must have no parent')
    connected = {root}
    for nid in ids:
        path = set()
        current = nid
        while current not in connected:
            if current in path: raise ValueError('Cycle in outline parents')
            path.add(current)
            parent = by_id[current].get('parent_id')
            if parent not in by_id: raise ValueError(f'Unknown parent_id {parent}')
            current = parent
        connected.update(path)
    spans = []
    for seg in outline['body_segments']:
        if seg['parent_id'] not in by_id:
            raise ValueError(f'Unknown parent_id {seg["parent_id"]}')
        span = seg['span']
        if (not isinstance(span, (list, tuple)) or len(span) != 2
                or any(type(x) is not int for x in span)
                or not 0 <= span[0] <= span[1] <= merged_length):
            raise ValueError(f'Invalid span {span}')
        if span[0] != span[1]: spans.append(tuple(span))
    previous_end = -1
    for a, b in sorted(spans):
        if a < previous_end: raise ValueError('Overlapping or duplicate body segment spans')
        previous_end = b

def _transform(merged: str | None, outline: dict[str, Any]) -> dict[str, Any]:
    """Transform one publication version. No deduplication across versions."""
    for required in ('publication_key', 'version', 'status', 'root_node_id', 'nodes', 'body_segments'):
        if required not in outline: raise ValueError(f'Missing outline field: {required}')
    builder = _Builder(outline)
    if outline['status'] != 'ok':
        # Only explicit no-source statuses are empty. Parse/IO failures must
        # remain visible, rather than inflating PDF-only coverage statistics.
        if outline['status'] not in {'empty', 'empty_no_tex', 'no_tex', 'pdf_only',
                                     'no_source', 'missing_source'}:
            raise ValueError(f"Non-empty error status: {outline['status']}")
        builder.nodes = []
        return builder.finish(len(merged or ''))
    if merged is None:
        raise FileNotFoundError('Status is ok but merged.tex is missing')
    validate_outline(outline, len(merged))
    actual_hash = hashlib.sha256(merged.encode('utf-8')).hexdigest()
    if outline.get('merged_sha256') and actual_hash != outline['merged_sha256']:
        raise ValueError('merged.tex SHA256 differs from outline.json: mismatched input pair')
    # A few verified corrections occur in heading arguments rather than body
    # segments. Keep title_raw untouched and record exact original coordinates.
    for node in builder.nodes:
        if node.get('kind') != 'heading': continue
        title = node.get('title_raw', node.get('content', ''))
        span = node.get('span')
        if not title or not span: continue
        position = merged.find(title, span[0], span[1])
        if position < 0: continue
        fixed, repairs = apply_source_repairs(title, outline['publication_key'],
                                             outline['version'], position)
        if repairs:
            builder.heading_text[node['node_id']] = fixed
            builder.source_repairs.extend(repairs)
            builder.diagnostics.extend('Applied source repair: ' + r['code'] for r in repairs)
    # Reference headings and their descendants are excluded; starred appendix
    # and acknowledgement headings remain ordinary hierarchy components.
    excluded = {n['node_id'] for n in builder.nodes
                if n.get('kind') == 'heading' and
                normalize_text(builder.heading_text.get(
                    n['node_id'], n.get('title_raw', n.get('content', '')))).casefold().rstrip(' \t\n:.;!?：')
                in {'references', 'bibliography', 'references and notes', 'literature cited', 'works cited'}}
    children: dict[str, list[str]] = {}
    for node in builder.nodes:
        children.setdefault(node.get('parent_id'), []).append(node['node_id'])
    pending = list(excluded)
    while pending:
        for child in children.get(pending.pop(), []):
            if child not in excluded:
                excluded.add(child); pending.append(child)
    builder.nodes = [n for n in builder.nodes if n['node_id'] not in excluded]
    valid_ids = {n['node_id'] for n in outline['nodes']}
    boundary = document_boundary(merged)
    declarations = declaration_aliases(merged)
    if declarations:
        expanded = expand_declaration_aliases(merged, declarations)
        # Some sources declare macros after \begin{document}. Read the explicit
        # declarations too, without ever treating their bodies as live formulas.
        aliases = math_aliases(expanded, len(expanded))
    else:
        expanded = merged
        aliases = math_aliases(merged, boundary[0] if boundary else len(merged))
    closers = math_closing_macros(expanded)
    aliases.update(_PAREN_ALIASES.get())
    for seg in outline['body_segments']:
        parent = seg['parent_id']
        if parent in excluded: continue
        a,b = seg['span']
        if parent not in valid_ids: raise ValueError(f'Unknown parent_id {parent}')
        if not (0 <= a <= b <= len(merged)): raise ValueError(f'Invalid span {seg["span"]}')
        # Use original source coordinates, never an opener-shaped string in a
        # normalized slice. Retain the upstream segment span as provenance.
        start = max(a, boundary[1]) if boundary and parent == builder.root else a
        if start < b:
            segment, repairs = apply_source_repairs(merged[start:b], outline['publication_key'],
                                                    outline['version'], start)
            builder.source_repairs.extend(repairs)
            for repair in repairs:
                builder.diagnostics.append(f"Source repair {repair['code']} at original span {repair['source_span']}")
            segment = expand_declaration_aliases(segment, declarations)
            segment = expand_math_closers(segment, closers)
            builder.consume(parent, expand_math_aliases(segment, aliases), [a,b])
    return builder.finish(len(merged))
