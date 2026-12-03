"""Math alias expansion and canonical math token normalization."""
from __future__ import annotations

import re

if __package__:
    from .tex_syntax import (
        BODY_DEFINITION_RE,
        DEFINITION_RE,
        ENV_RE,
        MACRO_RE,
        MATH_ENVS,
        PROSE_RUN_RE,
        arg_at,
        definition_end,
        document_boundary,
        escaped,
        extract_labels,
        find_env_end,
        metadata_end,
        strip_comments,
        verb_end,
    )
else:
    from tex_syntax import (
        BODY_DEFINITION_RE,
        DEFINITION_RE,
        ENV_RE,
        MACRO_RE,
        MATH_ENVS,
        PROSE_RUN_RE,
        arg_at,
        definition_end,
        document_boundary,
        escaped,
        extract_labels,
        find_env_end,
        metadata_end,
        strip_comments,
        verb_end,
    )


def math_aliases(tex: str, document_start: int | None = None) -> dict[str, str]:
    """Read zero-argument math delimiter aliases from the document preamble.

    This deliberately does not execute TeX or guess meanings from macro names.
    Parameterized/custom expressions and cyclic definitions remain untouched.
    """
    if document_start is None:
        boundary = document_boundary(tex)
        document_start = boundary[0] if boundary else len(tex)
    preamble = strip_comments(tex[:document_start])
    definitions: dict[str, str] = {}
    i = 0
    while i < len(preamble):
        end = verb_end(preamble, i) if preamble[i] == '\\' else None
        if end is None and preamble[i] == '\\':
            end = metadata_end(preamble, i)
        if end is not None:
            i = end; continue
        match = DEFINITION_RE.match(preamble, i)
        if not match:
            token = MACRO_RE.match(preamble, i)
            i = token.end() if token else i + 1
            continue
        j = match.end()
        name_arg = arg_at(preamble, j)
        if name_arg:
            name, j = name_arg
        else:
            name_match = re.match(r'\\[A-Za-z@]+', preamble[j:])
            if not name_match:
                i = j; continue
            name = name_match.group(); j += len(name)
        while j < len(preamble) and preamble[j].isspace(): j += 1
        parameterized = False
        while j < len(preamble) and preamble[j] == '[':
            option = arg_at(preamble, j, '[', ']')
            if not option: break
            parameterized = parameterized or option[0].strip() != '0'
            j = option[1]
            while j < len(preamble) and preamble[j].isspace(): j += 1
        if match.group(1) == 'def':
            brace = preamble.find('{', j)
            if brace >= 0:
                parameterized = parameterized or bool(preamble[j:brace].strip())
                j = brace
        body = arg_at(preamble, j)
        if not body:
            i = j; continue
        i = body[1]
        if not re.fullmatch(r'\\[A-Za-z@]+', name.strip()): continue
        name = name.strip()
        if match.group(1) == 'providecommand' and name in definitions: continue
        definitions[name] = '' if parameterized else body[0].strip()
    resolved: dict[str, str] = {}
    for name, value in definitions.items():
        seen = {name}
        while value in definitions and value not in seen:
            seen.add(value); value = definitions[value]
        env = ENV_RE.fullmatch(value)
        if value in {r'\[', r'\]', r'\(', r'\)'} or (env and env.group(2) in MATH_ENVS):
            resolved[name] = value
    return resolved

def declaration_aliases(tex: str) -> dict[str, str]:
    r"""Recognize explicit zero-argument aliases such as \newcommand{\nc}{\newcommand}.

    Only declaration commands are eligible. Conflicting declarations are left
    unresolved rather than assigning a guessed meaning to a custom command.
    """
    declarations = {'newcommand', 'renewcommand', 'providecommand', 'DeclareRobustCommand'}
    pattern = re.compile(
        r'\\(?:newcommand|renewcommand|providecommand|DeclareRobustCommand)\*?\s*'
        r'(?:\{\s*(\\[A-Za-z@]+)\s*\}|(\\[A-Za-z@]+))\s*'
        r'(?:\[0\]\s*)?\{\s*\\(' + '|'.join(sorted(declarations)) + r')\s*\}')
    aliases: dict[str, str] = {}
    conflicts: set[str] = set()
    text = strip_comments(tex)
    if not pattern.search(text): return {}
    i = 0
    while i < len(text):
        if text[i] != '\\':
            i += 1; continue
        if (end := verb_end(text, i)) is not None:
            i = end; continue
        match = pattern.match(text, i)
        if match:
            name = match.group(1) or match.group(2)
            target = '\\' + match.group(3)
            if name in aliases and aliases[name] != target:
                conflicts.add(name)
            aliases[name] = target
        declaration = definition_end(text, i)
        if declaration is not None:
            # A later ordinary redefinition invalidates an earlier alias too.
            name_match = re.match(
                r'\\[A-Za-z@]+\*?\s*(?:\{\s*(\\[A-Za-z@]+)\s*\}|(\\[A-Za-z@]+))',
                text[i:declaration])
            if not match and name_match:
                conflicts.add(name_match.group(1) or name_match.group(2))
            i = declaration; continue
        token = MACRO_RE.match(text, i)
        i = token.end() if token else i + 1
    return {name: target for name, target in aliases.items() if name not in conflicts}

def expand_declaration_aliases(text: str, aliases: dict[str, str]) -> str:
    """Expand only complete declarations; keep their bodies opaque to scanning."""
    if not aliases: return text
    out = []
    i = 0
    while i < len(text):
        if (run := PROSE_RUN_RE.match(text, i)) is not None:
            out.append(run.group()); i = run.end(); continue
        end = verb_end(text, i) if text[i] == '\\' else None
        if end is None and text[i] == '\\':
            end = metadata_end(text, i)
        if end is not None:
            out.append(text[i:end]); i = end; continue
        declaration = definition_end(text, i)
        if declaration is not None:
            out.append(text[i:declaration]); i = declaration; continue
        token = MACRO_RE.match(text, i)
        if token:
            replacement = aliases.get(token.group())
            if replacement:
                expanded = replacement + text[token.end():]
                end = definition_end(expanded, 0)
                if end is not None:
                    out.append(expanded[:end])
                    i = token.end() + end - len(replacement)
                    continue
            out.append(token.group()); i = token.end()
        else:
            out.append(text[i]); i += 1
    return ''.join(out)

def expand_math_aliases(text: str, aliases: dict[str, str]) -> str:
    """Expand verified delimiter aliases after slicing original source spans."""
    if not aliases: return text
    out = []
    i = 0
    while i < len(text):
        if (run := PROSE_RUN_RE.match(text, i)) is not None:
            out.append(run.group()); i = run.end(); continue
        end = verb_end(text, i) if text[i] == '\\' else None
        if end is None and text[i] == '\\':
            end = metadata_end(text, i)
        if end is not None:
            out.append(text[i:end]); i = end; continue
        declaration = definition_end(text, i)
        if declaration is not None:
            out.append(text[i:declaration]); i = declaration; continue
        token = MACRO_RE.match(text, i)
        if token:
            out.append(aliases.get(token.group(), token.group())); i = token.end()
        else:
            out.append(text[i]); i += 1
    return ''.join(out)

def math_closing_macros(tex: str) -> dict[str, str]:
    r"""Read explicit one-argument label+end definitions, without executing TeX.

    Only the exact signature \label{#1}\end{math-environment} is supported.
    Defaults, delimited arguments, other bodies and conflicting redefinitions
    remain unresolved. A command's spelling alone never establishes its role.
    """
    if not re.search(r'\\label\s*\{#1\}\s*\\end\s*\{', tex): return {}
    definitions: dict[str, str | None] = {}
    conflicts: set[str] = set()
    text = strip_comments(tex)
    i = 0
    while i < len(text):
        if (run := PROSE_RUN_RE.match(text, i)) is not None:
            i = run.end(); continue
        literal = verb_end(text, i) if text[i] == '\\' else None
        if literal is None and text[i] == '\\':
            literal = metadata_end(text, i)
        if literal is not None:
            i = literal; continue
        declaration = BODY_DEFINITION_RE.match(text, i)
        end = definition_end(text, i)
        if not declaration or end is None:
            token = MACRO_RE.match(text, i)
            i = token.end() if token else i + 1
            continue
        j = declaration.end()
        name_arg = arg_at(text, j)
        if name_arg:
            name, j = name_arg
            name = name.strip()
        else:
            token = MACRO_RE.match(text, j)
            if not token:
                i = end; continue
            name, j = token.group(), token.end()
        while j < end and text[j].isspace(): j += 1
        is_def = bool(re.fullmatch(r'\\(?:def|gdef|edef|xdef)\s*', declaration.group()))
        if is_def:
            brace = text.find('{', j, end)
            valid_parameter = brace >= 0 and text[j:brace].strip() == '#1'
            j = brace if brace >= 0 else end
        else:
            option = arg_at(text, j, '[', ']')
            valid_parameter = option is not None and option[0].strip() == '1'
            if option: j = option[1]
            while j < end and text[j].isspace(): j += 1
        body = arg_at(text, j)
        value = None
        if valid_parameter and body:
            closing = re.fullmatch(r'\s*\\label\s*\{#1\}\s*\\end\s*\{([A-Za-z0-9*@_-]+)\}\s*', body[0])
            if closing and closing.group(1) in MATH_ENVS:
                value = body[0]
        if re.fullmatch(r'\\[A-Za-z@]+', name):
            if declaration.group().lstrip().startswith(r'\providecommand') and name in definitions:
                i = end; continue
            if name in definitions and definitions[name] != value:
                conflicts.add(name)
            definitions[name] = value
        i = end
    return {name: body for name, body in definitions.items() if body is not None and name not in conflicts}

def expand_math_closers(text: str, aliases: dict[str, str]) -> str:
    """Substitute a balanced label argument only in verified closing macros."""
    if not aliases: return text
    out = []
    i = 0
    while i < len(text):
        if (run := PROSE_RUN_RE.match(text, i)) is not None:
            out.append(run.group()); i = run.end(); continue
        literal = verb_end(text, i) if text[i] == '\\' else None
        opaque = metadata_end(text, i) if text[i] == '\\' else None
        declaration = definition_end(text, i)
        end = literal or opaque or declaration
        if end is not None:
            out.append(text[i:end]); i = end; continue
        token = MACRO_RE.match(text, i)
        if token:
            if token.group() in aliases:
                j = token.end()
                while j < len(text) and text[j].isspace(): j += 1
                argument = arg_at(text, j)
                if argument:
                    out.append(aliases[token.group()].replace('#1', argument[0]))
                    i = argument[1]; continue
            out.append(token.group()); i = token.end()
        else:
            out.append(text[i]); i += 1
    return ''.join(out)

def math_token(text: str, i: int) -> tuple[int, str, str] | None:
    """Return (end position, math form, raw body), never across literal verbatim."""
    if i >= len(text) or text[i] not in "\\$" or escaped(text, i):
        return None
    m = ENV_RE.match(text, i)
    if m and m.group(1) == "begin" and m.group(2) in MATH_ENVS:
        end = find_env_end(text, i, m.group(2))
        if end:
            return end[1], "inline" if m.group(2) == "math" else m.group(2), text[m.end():end[0]]
        raise ValueError(f'Unclosed math environment: {m.group(2)}')
    for start, close, form in ((r"\(", r"\)", "inline"), (r"\[", r"\]", "block"), ("$$", "$$", "block"), ("$", "$", "inline")):
        if text.startswith(start, i) and not escaped(text, i):
            pos = i + len(start)
            depth = 0
            while pos < len(text):
                # \( enters the same inline math mode as $. Either $ or \)
                # can close it. Groups can contain text with its own math.
                closers = (r'\)', '$') if form == 'inline' else (close,)
                if depth == 0:
                    for ending in closers:
                        if text.startswith(ending, pos):
                            # In $x$$y$, the first of the adjacent dollars closes
                            # x and the next opens y; it is not a display opener.
                            return pos + len(ending), form, text[i+len(start):pos]
                    if form == 'inline' and text.startswith(r'\(', pos):
                        raise ValueError('Unexpected inline math opener inside inline math')
                if text[pos] == '\\':
                    literal = verb_end(text, pos)
                    declaration = definition_end(text, pos)
                    if literal is not None or declaration is not None:
                        pos = literal if literal is not None else declaration
                        continue
                    token = MACRO_RE.match(text, pos)
                    if token:
                        pos = token.end(); continue
                if text[pos] == '{': depth += 1
                elif text[pos] == '}': depth = max(0, depth - 1)
                pos += 1
            raise ValueError(f'Unclosed math delimiter: {start}')
    return None

def canonical_ieee_math(form: str, body: str) -> str:
    """Use the nestable IEEE box form inside the canonical equation wrapper.

    IEEE column types/glue and multicolumn commands have their own semantics;
    retain them instead of guessing an AMS aligned/array column conversion.
    See IEEEtran HOWTO, Appendix F-G (IEEEeqnarraybox).
    """
    options = []
    i = 0
    while i < len(body) and body[i] == '[':
        option = arg_at(body, i, '[', ']')
        if option is None: raise ValueError(f'Malformed {form} optional argument')
        options.append(body[i:option[1]])
        i = option[1]
        while i < len(body) and body[i].isspace(): i += 1
    is_box = form.startswith('IEEEeqnarraybox')
    if len(options) > (3 if is_box else 1):
        raise ValueError(f'Too many optional arguments for {form}')
    columns = arg_at(body, i)
    if columns is None or not columns[0].strip():
        raise ValueError(f'{form} is missing its column specification')
    content = body[columns[1]:].strip()
    # Numbering and number-reservation space are layout, not equation content.
    numbering = {r'\IEEEnonumber', r'\IEEEyesnumber', r'\IEEEyessubnumber',
                 r'\IEEEnosubnumber', r'\IEEEeqnarraynumspace', r'\nonumber', r'\notag'}
    parts = []
    i = 0
    while i < len(content):
        end = verb_end(content, i) if content[i] == '\\' else None
        if end is not None:
            parts.append(content[i:end]); i = end; continue
        token = MACRO_RE.match(content, i)
        if token:
            if token.group() not in numbering: parts.append(token.group())
            i = token.end()
        else:
            parts.append(content[i]); i += 1
    # IEEEeqnarray* changes numbering; IEEEeqnarraybox* changes row spacing.
    # Preserve the latter's star only when it was explicitly present in source.
    box = 'IEEEeqnarraybox*' if form == 'IEEEeqnarraybox*' else 'IEEEeqnarraybox'
    return ('\\begin{' + box + '}' + ''.join(options) + '{' + columns[0] + '}\n'
            + ''.join(parts).strip() + '\n\\end{' + box + '}')

def canonical_math(form: str, body: str) -> tuple[str, str]:
    body = extract_labels(body)[0].lstrip()
    # Preserve an explicit trailing control-space (\ ). Bare rstrip would
    # turn it into a dangling backslash that escapes our closing dollar.
    trim = len(body)
    while trim and body[trim - 1].isspace() and not escaped(body, trim - 1):
        trim -= 1
    body = body[:trim]
    if body and body[-1].isspace() and escaped(body, len(body) - 1):
        # TeX treats a tab/endline after a backslash as control-space too.
        # Use a literal space so a block wrapper cannot create a blank line.
        body = body[:-1] + ' '
    if form == "inline":
        if not body:
            return 'inline', ''
        return "inline", "$" + body + "$"
    # Math-mode wrapping preserves the syntax of aligned/gathered expressions.
    base = form.rstrip("*")
    if base in {'IEEEeqnarray', 'IEEEeqnarraybox'}:
        body = canonical_ieee_math(form, body)
    elif base in {'alignat', 'alignedat'}:
        columns = arg_at(body, 0)
        if columns is None and body and body[0] not in '{}[]':
            # TeX mandatory arguments may be one unbraced token, e.g. }1.
            token = MACRO_RE.match(body, 0)
            end = token.end() if token else 1
            columns = body[:end], end
        if columns is None:
            raise ValueError(f'{form} is missing its column-pair argument')
        body = ('\\begin{alignedat}{' + columns[0] + '}\n'
                + body[columns[1]:].strip() + '\n\\end{alignedat}')
    elif base in {"align", "aligned", "flalign", "split"}:
        body = "\\begin{aligned}\n" + body + "\n\\end{aligned}"
    elif base in {"gather", "gathered"}:
        body = "\\begin{gathered}\n" + body + "\n\\end{gathered}"
    elif base in {"multline", "eqnarray"}:
        body = "\\begin{aligned}\n" + body + "\n\\end{aligned}"
    return "block_formula", "\\begin{equation}\n" + body + "\n\\end{equation}"
