"""LaTeX text cleanup, prose macro normalization, sentence, and paragraph splitting."""
from __future__ import annotations

from collections import Counter
import re

if __package__:
    from .tex_syntax import (
        ABBR_RE,
        ALGORITHM_ENVS,
        BODY_DEFINITION_RE,
        BOUNDARY_SPACE_RE,
        BOX_ENVS,
        CITATION_RE,
        CMD_RE,
        ENV_RE,
        FIGURE_DOT_RE,
        FLOAT_ENVS,
        HEADER_SIGNATURES,
        INITIALISM_RE,
        INLINE_TEXT_ARITY,
        JOURNAL_VOLUME_RE,
        LATEX_ET_AL_RE,
        LAYOUT_SPACE_COMMANDS,
        LENGTH_COMMANDS,
        MACRO_RE,
        PHYS_REV_RE,
        PHYS_REV_SERIES_RE,
        PHYS_REV_SUFFIX_RE,
        PROSE_RUN_RE,
        REF_COMMAND_RE,
        ROOT_METADATA_OPTIONS,
        SKIP_MACROS,
        STYLE_STANDALONE,
        STYLE_WRAPPERS,
        TAG_RE,
        TEXT_RUN_RE,
        URL_RE,
        _EXTRA_BOXES,
        _PAREN_ALIASES,
        arg_at,
        box_open_end,
        command_args_end,
        definition_end,
        discarded_end,
        document_boundary,
        header_command_end,
        layout_command_end,
        macro_end,
        metadata_end,
        prose_envs,
        strip_comments,
        verb_end,
    )
    from .math_normalization import (
        canonical_math,
        expand_math_aliases,
        math_token,
    )
else:
    from tex_syntax import (
        ABBR_RE,
        ALGORITHM_ENVS,
        BODY_DEFINITION_RE,
        BOUNDARY_SPACE_RE,
        BOX_ENVS,
        CITATION_RE,
        CMD_RE,
        ENV_RE,
        FIGURE_DOT_RE,
        FLOAT_ENVS,
        HEADER_SIGNATURES,
        INITIALISM_RE,
        INLINE_TEXT_ARITY,
        JOURNAL_VOLUME_RE,
        LATEX_ET_AL_RE,
        LAYOUT_SPACE_COMMANDS,
        LENGTH_COMMANDS,
        MACRO_RE,
        PHYS_REV_RE,
        PHYS_REV_SERIES_RE,
        PHYS_REV_SUFFIX_RE,
        PROSE_RUN_RE,
        REF_COMMAND_RE,
        ROOT_METADATA_OPTIONS,
        SKIP_MACROS,
        STYLE_STANDALONE,
        STYLE_WRAPPERS,
        TAG_RE,
        TEXT_RUN_RE,
        URL_RE,
        _EXTRA_BOXES,
        _PAREN_ALIASES,
        arg_at,
        box_open_end,
        command_args_end,
        definition_end,
        discarded_end,
        document_boundary,
        header_command_end,
        layout_command_end,
        macro_end,
        metadata_end,
        prose_envs,
        strip_comments,
        verb_end,
    )
    from math_normalization import (
        canonical_math,
        expand_math_aliases,
        math_token,
    )


def _clean_text_segment(text: str) -> str:
    """Conservative semantic cleanup without altering unknown/macro math syntax."""
    out = []
    table_layout = bool(re.search(r'\\begin\s*\{(?:tabular\*?|tabularx|tabulary|longtable)\}', text))
    i = 0
    while i < len(text):
        if text[i] not in "\\${}":
            run = TEXT_RUN_RE.match(text, i)
            out.append(run.group()); i = run.end(); continue
        if (end := discarded_end(text, i)) is not None:
            out.append(' '); i = end; continue
        if (end := verb_end(text, i)) is not None:
            out.append(text[i:end]); i = end; continue
        if text[i] == '\\' and (end := metadata_end(text, i)) is not None:
            out.append(text[i:end]); i = end; continue
        if (end := header_command_end(text, i)) is not None:
            out.append(' '); i = end; continue
        if table_layout and text.startswith('$$', i) and re.match(r'[ \t]*(?:&|\\\\)', text[i+2:]):
            prefix = text[:i].rstrip(' \t')
            if not prefix or prefix.endswith(('\n', '&', '}', r'\\')):
                i += 2; continue
        if (math := math_token(text, i)) is not None:
            end, kind, body = math
            out.append(canonical_math(kind, body)[1]); i = end; continue
        removed = definition_end(text, i) or layout_command_end(text, i)
        if removed is not None:
            out.append(' '); i = removed; continue
        if text[i] in '{}':
            # Plain grouping braces affect scope, not prose semantics.
            i += 1; continue
        env = ENV_RE.match(text, i)
        if env:
            if env.group(1) == 'begin' and (box_end := box_open_end(text, i)) is not None:
                out.append(' '); i = box_end; continue
            if env.group(2).rstrip('*') in prose_envs() or (env.group(1) == 'end' and env.group(2) in BOX_ENVS | _EXTRA_BOXES.get()):
                out.append(' '); i = env.end(); continue
            out.append(env.group()); i = env.end()
            if env.group(1) == 'begin' and env.group(2) in FLOAT_ENVS | ALGORITHM_ENVS:
                option_start = i
                while option_start < len(text) and text[option_start].isspace():
                    option_start += 1
                option = arg_at(text, option_start, '[', ']')
                if option and re.fullmatch(r'[!Hhtpb\s]+', option[0]):
                    i = option[1]
            # Keep environment arguments (column specs, widths, list options).
            if env.group(1) == 'begin':
                while i < len(text):
                    gap = i
                    while gap < len(text) and text[gap].isspace(): gap += 1
                    if gap >= len(text) or text[gap] not in '{[': break
                    opening = text[gap]
                    arg = arg_at(text, gap, opening, '}' if opening == '{' else ']')
                    if not arg: break
                    out.append(text[i:arg[1]]); i = arg[1]
            continue
        m = CMD_RE.match(text, i)
        if not m:
            # A TeX line break is layout only in prose.
            if text.startswith("\\\\", i):
                out.append("\\\\" if table_layout else " "); i += 2; continue
            if text[i] == '\\' and i + 1 < len(text):
                out.append(text[i:i+2]); i += 2; continue
            out.append(text[i]); i += 1; continue
        cmd = m.group(1); j = m.end()
        if cmd in {'scalebox', 'resizebox'}:
            # These layout boxes contain rendered content in their final
            # argument. Clean that argument too, including nested tables.
            args = []
            cursor = j
            for _ in range(2 if cmd == 'scalebox' else 3):
                gap = cursor
                while gap < len(text) and text[gap].isspace(): gap += 1
                arg = arg_at(text, gap)
                if arg is None: break
                args.append((gap, arg))
                cursor = arg[1]
            if len(args) == (2 if cmd == 'scalebox' else 3):
                gap, arg = args[-1]
                out.append(text[i:gap+1] + _clean_text_segment(arg[0]) + '}')
                i = cursor; continue
        if cmd in {'caption', 'footnote', 'title', 'author', 'thanks'}:
            pieces = [text[i:j]]
            while j < len(text):
                gap = j
                while gap < len(text) and text[gap].isspace(): gap += 1
                if gap >= len(text) or text[gap] not in '{[': break
                opening = text[gap]
                closing = '}' if opening == '{' else ']'
                arg = arg_at(text, gap, opening, closing)
                if not arg: break
                pieces.append(text[j:gap] + opening + _clean_text_segment(arg[0]) + closing)
                j = arg[1]
            out.extend(pieces); i = j; continue
        if cmd in STYLE_WRAPPERS | {'textcolor', 'label', 'index', 'vspace', 'hspace', 'cline'}:
            while j < len(text) and text[j].isspace(): j += 1
        if cmd in STYLE_STANDALONE:
            out.append(" " if cmd in {"noindent", "smallskip", "medskip", "bigskip", "newpage", "clearpage"} | LAYOUT_SPACE_COMMANDS else "")
            i = j; continue
        if cmd in STYLE_WRAPPERS and j < len(text) and text[j] == "{":
            arg = arg_at(text, j)
            if arg:
                out.append(_clean_text_segment(arg[0])); i = arg[1]; continue
        if cmd == "textcolor" and j < len(text) and text[j] == "{":
            color = arg_at(text, j)
            if color:
                content = arg_at(text, color[1])
                if content:
                    out.append(_clean_text_segment(content[0])); i = content[1]; continue
        if cmd in {"label", "index"} and j < len(text) and text[j] == "{":
            arg = arg_at(text, j)
            if arg: i = arg[1]; continue
        if cmd in SKIP_MACROS:
            while j < len(text) and text[j] in ' \t': j += 1
            if j < len(text) and text[j] == "{":
                arg = arg_at(text, j)
                if arg: i = arg[1]; continue
            i = j; continue
        if cmd in {"vspace", "hspace", "cline"}:
            if j < len(text) and text[j] == "*": j += 1
            arg = arg_at(text, j)
            if arg: i = arg[1]; continue
        # Preserve content-bearing unknown LaTeX macros: \cite, \ref, \url, \S, etc.
        # Keep semantic/custom macro arguments and citation keys intact.
        while j < len(text):
            gap = j
            while gap < len(text) and text[gap] in ' \t': gap += 1
            if gap >= len(text) or text[gap] not in '{[': break
            opening = text[gap]
            arg = arg_at(text, gap, opening, '}' if opening == '{' else ']')
            if not arg: break
            j = arg[1]
        out.append(text[i:j]); i = j
    return "".join(out)

def _squash_prose(text: str) -> str:
    # This is only called on prose; math blocks were extracted separately.
    text = re.sub(r"\s+", " ", text)
    return text.strip()

def rendered_tex(text: str) -> str:
    r"""Select the printed argument of \texorpdfstring, excluding PDF metadata."""
    if r'\texorpdfstring' not in text and r'\twocolumn' not in text: return text
    out = []
    i = 0
    while i < len(text):
        if text[i] != '\\':
            out.append(text[i]); i += 1; continue
        end = verb_end(text, i) or definition_end(text, i) or metadata_end(text, i)
        if end is not None:
            out.append(text[i:end]); i = end; continue
        token = MACRO_RE.match(text, i)
        if token and token.group() == r'\twocolumn':
            j = token.end()
            while j < len(text) and text[j].isspace(): j += 1
            printed = arg_at(text, j, '[', ']')
            if printed:
                out.append(' ' + rendered_tex(printed[0]) + ' ')
                i = printed[1]; continue
        if token and token.group() == r'\texorpdfstring':
            j = token.end()
            while j < len(text) and text[j].isspace(): j += 1
            printed = arg_at(text, j)
            if printed:
                j = printed[1]
                while j < len(text) and text[j].isspace(): j += 1
                bookmark = arg_at(text, j)
                if bookmark:
                    out.append(rendered_tex(printed[0])); i = bookmark[1]; continue
        end = token.end() if token else i + 1
        out.append(text[i:end]); i = end
    return ''.join(out)

def normalize_text(text: str) -> str:
    """Normalize prose spacing without collapsing math/verbatim payloads."""
    text = rendered_tex(text)
    text = expand_math_aliases(text, _PAREN_ALIASES.get())
    clean = _clean_text_segment(strip_comments(text))
    parts = []
    prose = []
    i = 0
    while i < len(clean):
        if (run := PROSE_RUN_RE.match(clean, i)) is not None:
            prose.append(run.group()); i = run.end(); continue
        end = verb_end(clean, i) if clean[i] == '\\' else None
        if end is None and clean[i] == '\\':
            end = metadata_end(clean, i)
        if end is None and (token := math_token(clean, i)) is not None:
            end = token[0]
        if end is not None:
            parts.append(re.sub(r'\s+', ' ', ''.join(prose)))
            prose.clear()
            parts.append(clean[i:end]); i = end
        else:
            prose.append(clean[i]); i += 1
    parts.append(re.sub(r'\s+', ' ', ''.join(prose)))
    return ''.join(parts).strip()

def _tex_abbreviation_dots(scan: str, subs: dict[str, str]) -> set[int]:
    """Match abbreviations in a same-length view; never rewrite the leaf text."""
    view = scan.translate(str.maketrans({"~": " ", "{": " ", "}": " "}))
    view = TAG_RE.sub(
        lambda m: " " * len(m.group())
        if BOUNDARY_SPACE_RE.fullmatch(subs.get(m.group(), "")) else m.group(),
        view,
    )
    dots = {m.end() - 1 for m in LATEX_ET_AL_RE.finditer(view)}
    for journal in PHYS_REV_RE.finditer(view):
        dots.add(journal.start() + len("Phys"))
        # "Rev." may itself end a sentence. Protect it before a recognized
        # journal suffix or a volume. A single letter alone is ambiguous.
        series = PHYS_REV_SERIES_RE.match(view, journal.end())
        suffix = PHYS_REV_SUFFIX_RE.match(view, journal.end())
        if suffix or series or JOURNAL_VOLUME_RE.match(view, journal.end()):
            dots.add(journal.end() - 1)
        if series and series.group("dot"):
            dots.add(series.start("dot"))
        if suffix:
            start, end = suffix.span("suffix")
            followed_by_volume = JOURNAL_VOLUME_RE.match(view, end)
            dots.update(i for i in range(start, end) if view[i] == "."
                        and (i != end - 1 or followed_by_volume))
    return dots

def sentence_split(text: str) -> list[str]:
    """Split on period/question/exclamation, protecting math, URLs, macros, decimals."""
    masked = []
    subs: dict[str, str] = {}
    i = 0
    while i < len(text):
        end = None
        if text[i] == "\\":
            end = verb_end(text, i)
        if end is None and (math := math_token(text, i)) is not None:
            end = math[0]
        if end is None and (url := URL_RE.match(text, i)) is not None:
            end = url.end()
            while end > i and text[end-1] in ".,;:!?": end -= 1
        if end is None and text[i] == "\\":
            macro = MACRO_RE.match(text, i)
            if macro:
                end = macro.end()
                while end < len(text):
                    gap = end
                    while gap < len(text) and text[gap] in " \t": gap += 1
                    if gap < len(text) and text[gap] in "{[":
                        delim = text[gap]
                        arg = arg_at(text, gap, delim, "}" if delim == "{" else "]")
                        if arg: end = arg[1]; continue
                    break
        if end is not None and end > i:
            tag = f"\ue000{len(subs)}\ue001"
            subs[tag] = text[i:end]
            masked.append(tag)
            i = end
        else:
            masked.append(text[i]); i += 1
    scan = "".join(masked)
    protected_dots = _tex_abbreviation_dots(scan, subs)
    for match in FIGURE_DOT_RE.finditer(scan):
        following = scan[match.end():].lstrip()
        tag = TAG_RE.match(following)
        reference = subs.get(tag.group(), '') if tag else ''
        if re.match(r'\d', following) or REF_COMMAND_RE.match(reference):
            protected_dots.add(match.end() - 1)
    for pat in (ABBR_RE, INITIALISM_RE):
        for m in pat.finditer(scan):
            protected_dots.update(k for k in range(m.start(), m.end()) if scan[k] == ".")
    result = []
    start = 0
    for k, ch in enumerate(scan):
        if ch not in ".!?" or k in protected_dots: continue
        if ch == "." and 0 < k < len(scan)-1 and scan[k-1].isdigit() and scan[k+1].isdigit():
            continue
        next_i = k+1
        while next_i < len(scan) and scan[next_i] in "\"'”’)]}": next_i += 1
        # A citation attached to punctuation starts a chain. Allow whitespace
        # between its members, but do not pull a citation-led new sentence back.
        cursor = next_i
        while (tag := TAG_RE.match(scan, cursor)) is not None:
            citation = subs.get(tag.group(), '')
            if not CITATION_RE.match(citation):
                break
            next_i = tag.end()
            while next_i < len(scan) and scan[next_i] in "\"'”’)]}":
                next_i += 1
            cursor = next_i
            while cursor < len(scan) and scan[cursor].isspace():
                cursor += 1
        if next_i < len(scan) and not scan[next_i].isspace(): continue
        part = scan[start:next_i].strip()
        if part:
            part = TAG_RE.sub(lambda m: subs.get(m.group(), m.group()), part)
            result.append(part)
        start = next_i
    rem = scan[start:].strip()
    if rem:
        rem = TAG_RE.sub(lambda m: subs.get(m.group(), m.group()), rem)
        result.append(rem)
    return result

def paragraph_chunks(text: str) -> list[str]:
    """Blank lines split prose only, never a complete formula/literal/macro."""
    boundary = re.compile(r'\\|\$|\n[ \t\r]*\n')
    parts = []
    start = i = 0
    while (match := boundary.search(text, i)) is not None:
        i = match.start()
        if text[i] == '\n':
            parts.append(text[start:i])
            start = i = match.end()
            continue
        end = verb_end(text, i) if text[i] == '\\' else None
        if end is None:
            math = math_token(text, i)
            if math is not None: end = math[0]
        if end is None and text[i] == '\\':
            # Ordinary prose commands can contain several paragraphs. Protect
            # declarations/metadata, but do not swallow the whole prose argument.
            end = definition_end(text, i) or metadata_end(text, i)
            index = re.match(r'\\index(?![A-Za-z@])', text[i:])
            if end is None and index:
                end = command_args_end(text, i + index.end(), optional=0, required=1)
            if end is None:
                token = MACRO_RE.match(text, i)
                if token: end = token.end()
        i = end if end is not None else i + 1
    parts.append(text[start:])
    return parts

class _ProseMacroAliases(dict):
    """Constant replacement strings with document-local xspace semantics."""

def text_macro_definitions(merged: str) -> dict[str, str]:
    """Resolve only constant, unambiguous prose macros declared in the preamble.

    Math, parameters, assignments and unknown commands are never executed.
    A subsequent body declaration disables expansion of that name entirely.
    """
    boundary = document_boundary(merged)
    stop = boundary[0] if boundary else 0
    preamble = strip_comments(merged[:stop])
    raw = {}
    blocked = set()
    reserved = (STYLE_WRAPPERS | STYLE_STANDALONE | SKIP_MACROS | LENGTH_COMMANDS |
                set(INLINE_TEXT_ARITY) | set(ROOT_METADATA_OPTIONS) |
                set(HEADER_SIGNATURES) |
                {'begin', 'end', 'ref', 'label', 'xspace', 'protect', 'caption', 'path'})
    i = 0
    unscanned = ''
    while i < len(preamble):
        if preamble[i] == '{':
            group = arg_at(preamble, i)
            if group: i = group[1]; continue
        control = re.search(r'[\\{]', preamble[i:])
        if not control: break
        i += control.start()
        if preamble[i] == '{':
            group = arg_at(preamble, i)
            i = group[1] if group else i + 1
            continue
        literal = verb_end(preamble, i)
        if literal is not None: i = literal; continue
        declaration = BODY_DEFINITION_RE.match(preamble, i)
        end = definition_end(preamble, i)
        if declaration and end is not None:
            j = declaration.end()
            name_arg = arg_at(preamble, j)
            if name_arg:
                name, j = name_arg
                name = name.strip()
            else:
                token = MACRO_RE.match(preamble, j)
                if token is None: i = end; continue
                name, j = token.group(), token.end()
            command = declaration.group().strip().rstrip('*')
            while j < end and preamble[j].isspace(): j += 1
            if preamble.startswith('[0]', j):
                j += 3
                while j < end and preamble[j].isspace(): j += 1
            body = arg_at(preamble, j)
            value = body[0] if (body and body[1] == end and command in {
                r'\newcommand', r'\renewcommand', r'\providecommand',
                r'\DeclareRobustCommand', r'\def', r'\gdef'}) else None
            if re.fullmatch(r'\\[A-Za-z@]+', name) and name[1:] not in reserved:
                if command == r'\providecommand' and name in raw:
                    i = end; continue
                if value is None or (name in raw and raw[name] != value): blocked.add(name)
                raw[name] = value
            i = end; continue
        token = MACRO_RE.match(preamble, i)
        # Unknown conditional scope cannot establish which definition is live.
        if token and token.group().startswith(r'\if'):
            # Keep only declarations before this point: conservative but safe.
            unscanned = preamble[i:]
            break
        i = macro_end(preamble, i) if token else i + 1
    for remaining in (unscanned, merged[stop:]):
        for match in BODY_DEFINITION_RE.finditer(remaining):
            name = re.match(r'(?:\{\s*(\\[A-Za-z@]+)\s*\}|(\\[A-Za-z@]+))', remaining[match.end():])
            if name: blocked.add(name.group(1) or name.group(2))

    resolved = {}
    xspace = set()
    def resolve(name, stack):
        if name in resolved: return resolved[name]
        if name in blocked or name in stack or len(stack) >= 16: return None
        body = raw.get(name)
        if body is None or len(body) > 4096: return None
        uses_xspace = False
        def plain(text):
            nonlocal uses_xspace
            out = []; pos = 0
            while pos < len(text):
                ch = text[pos]
                if ch in '$#&^_~': return None
                if ch == '{':
                    group = arg_at(text, pos)
                    if group is None: return None
                    value = plain(group[0])
                    if value is None: return None
                    out.append(value); pos = group[1]; continue
                if ch == '}': return None
                if ch != '\\': out.append(ch); pos += 1; continue
                token = MACRO_RE.match(text, pos)
                if token is None: return None
                command = token.group(); pos = token.end()
                if command == r'\xspace': uses_xspace = True; continue
                if command == r'\protect': continue
                if command in {r'\%', r'\&', r'\_', r'\#', r'\$', r'\{', r'\}'}:
                    out.append(command[1:]); continue
                if command[1:] in STYLE_WRAPPERS:
                    while pos < len(text) and text[pos].isspace(): pos += 1
                    group = arg_at(text, pos)
                    if group is None: return None
                    value = plain(group[0]); pos = group[1]
                else:
                    value = resolve(command, stack | {name})
                    if command in xspace: uses_xspace = True
                    if text.startswith('{}', pos): pos += 2
                if value is None: return None
                out.append(value)
            value = ''.join(out)
            return value if len(value) <= 4096 else None
        value = plain(body)
        if value is not None:
            resolved[name] = value
            if uses_xspace: xspace.add(name)
        return value
    for name in raw: resolve(name, set())
    result = _ProseMacroAliases({name: value for name, value in resolved.items() if value.strip()})
    result.xspace = frozenset(xspace)
    return result

def normalize_prose_macros(text: str, aliases: dict[str, str], counts=None) -> str:
    """Render known prose only, after parsing; never rescan rendered URL dollars."""
    counts = counts if counts is not None else Counter()
    out = []; i = 0
    while i < len(text):
        control = re.search(r'[\\$]', text[i:])
        if control is None: out.append(text[i:]); break
        pos = i + control.start(); out.append(text[i:pos]); i = pos
        literal = verb_end(text, i) if text[i] == '\\' else None
        metadata = metadata_end(text, i) if text[i] == '\\' else None
        if literal is not None or metadata is not None:
            end = literal if literal is not None else metadata
            out.append(text[i:end]); i = end; continue
        try:
            math = math_token(text, i)
        except ValueError:
            # This final text pass cannot establish a boundary: preserve the
            # entire remaining payload, without changing parser success status.
            out.append(text[i:]); break
        if math is not None:
            out.append(text[i:math[0]]); i = math[0]; continue
        token = MACRO_RE.match(text, i)
        if token is None: out.append(text[i]); i += 1; continue
        name = token.group(); end = token.end()
        if name in aliases:
            if text.startswith('{}', end): end += 2
            value = aliases[name]
            if (name in getattr(aliases, 'xspace', ()) and end < len(text)
                    and text[end].isalnum() and value[-1:].isalnum()): value += ' '
            out.append(value); counts[name] += 1; i = end; continue
        if name in {r'\url', r'\nolinkurl', r'\href'}:
            j = end
            if name == r'\href':
                while j < len(text) and text[j].isspace(): j += 1
                option = arg_at(text, j, '[', ']')
                if option: j = option[1]
            args = []
            for _ in range(2 if name == r'\href' else 1):
                while j < len(text) and text[j].isspace(): j += 1
                group = arg_at(text, j)
                if group is None: break
                args.append(group[0]); j = group[1]
            if len(args) == (2 if name == r'\href' else 1):
                url = re.sub(r'\\([%&#_${}])', r'\1', args[0])
                label = normalize_prose_macros(args[1], aliases, counts) if name == r'\href' else url
                out.append(url if label == url else f'{label} ({url})')
                counts[name] += 1; i = j; continue
        if name in {r'\%', r'\&', r'\_', r'\#', r'\$'}:
            out.append(name[1:]); counts[name] += 1; i = end; continue
        if name[1:] in {'caption', 'footnote', 'title', 'author', 'thanks'} | STYLE_WRAPPERS:
            j = end
            while j < len(text) and text[j].isspace(): j += 1
            group = arg_at(text, j)
            if group:
                out.append(text[i:j+1] + normalize_prose_macros(group[0], aliases, counts) + '}')
                i = group[1]; continue
        # Unknown commands, their arguments and metadata stay intact.
        end = macro_end(text, i)
        out.append(text[i:end]); i = end
    return ''.join(out)
