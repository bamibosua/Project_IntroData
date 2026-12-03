"""TeX environment, delimiter, macro, and comment parsing primitives."""
from __future__ import annotations

import re
from contextvars import ContextVar


MATH_ENVS = {"equation", "equation*", "displaymath", "math", "align", "align*",
             "aligned", "gather", "gather*", "gathered", "multline", "multline*",
             "split", "eqnarray", "eqnarray*", "flalign", "flalign*",
             "alignat", "alignat*", "alignedat", "IEEEeqnarray", "IEEEeqnarray*",
             "IEEEeqnarraybox", "IEEEeqnarraybox*"}

BLOCK_MATH_ENVS = MATH_ENVS - {"math"}

FLOAT_ENVS = {"figure", "figure*", "wrapfigure", "wrapfigure*", "table", "table*", "longtable",
              "tabular", "tabular*", "tabularx", "tabulary"}

ALGORITHM_ENVS = {'algorithm', 'algorithm*', 'algorithmic', 'algorithmicx'}

LIST_ENVS = {"itemize", "enumerate", "description"}

OPAQUE_ENVS = {"verbatim", "verbatim*", "lstlisting", "minted", "Verbatim", "Verbatim*",
               "BVerbatim", "LVerbatim", "SaveVerbatim", "Highlighting"}

_EXTRA_OPAQUE = ContextVar('cleanup_opaque_environments', default=frozenset())

_PAREN_ALIASES = ContextVar('cleanup_parenthesis_aliases', default={})

_IGNORED_ENVS = ContextVar('cleanup_ignored_environments', default=frozenset())

_EXTRA_PROSE = ContextVar('cleanup_prose_environments', default=frozenset())

_EXTRA_BOXES = ContextVar('cleanup_box_environments', default=frozenset())

def opaque_envs():
    extra = _EXTRA_OPAQUE.get()
    return OPAQUE_ENVS | extra | _IGNORED_ENVS.get()

STYLE_WRAPPERS = {"emph", "textbf", "textit", "textsc", "texttt", "textsf", "textrm",
                  "textnormal", "underline", "mbox", "textup", "textsl", "textmd"}

STYLE_STANDALONE = {"centering", "raggedright", "raggedleft", "noindent", "smallskip",
                    "medskip", "bigskip", "toprule", "midrule", "bottomrule", "hline",
                    "newpage", "clearpage", "pagebreak", "bfseries", "itshape", "slshape",
                    "scriptsize", "footnotesize", "small", "normalsize", "large", "Large", "LARGE"}

LAYOUT_SPACE_COMMANDS = {'onecolumn', 'twocolumn', 'cleardoublepage', 'vfill', 'hfill'}

STYLE_STANDALONE |= LAYOUT_SPACE_COMMANDS

SKIP_MACROS = {"maketitle", "tableofcontents", "bibliography", "bibliographystyle", "pacs", "keywords", "appendix", "index"}

ABBR_RE = re.compile(r"\b(?:i\.e|e\.g|et\s+al|Fig|Figs|Eq|Eqs|Sec|Secs|Ch|Dr|Mr|Mrs|Ms|Prof|vs|cf|No|Ref|Refs|Vol|approx)\.", re.I)

LATEX_ET_AL_RE = re.compile(r"\bet\s+al\.", re.I)

PHYS_REV_RE = re.compile(r"\bPhys\.\s+Rev\.")

PHYS_REV_SERIES_RE = re.compile(
    r"\s+[A-E]"
    r"(?P<dot>\.)?(?=\s*,?\s*\d)"
)

PHYS_REV_SUFFIX_RE = re.compile(
    r"\s+(?P<suffix>Lett\.|X|Applied|Fluids|Materials|Research|Phys\.\s+Educ\.\s+Res\.)(?![A-Za-z])"
)

JOURNAL_VOLUME_RE = re.compile(r"\s*,?\s*\d")

BOUNDARY_SPACE_RE = re.compile(
    r"\\(?:[ ,;:]|(?:space|nobreakspace|thinspace|enspace|quad|qquad)(?:\{\})?"
    r"|(?:it|itshape|rm|rmfamily|bf|bfseries|sl|slshape|em|upshape))"
)

INITIALISM_RE = re.compile(r"\b(?:[A-Z]\.){2,}")

URL_RE = re.compile(r"(?:https?://|www\.)[^\s<>]+", re.I)

ENV_RE = re.compile(r"\\(begin|end)\s*\{([A-Za-z0-9*@_-]+)\}")

CMD_RE = re.compile(r"\\([A-Za-z@]+)\*?")

VERB_RE = re.compile(r"\\verb\*?([^\w\s])")

MACRO_RE = re.compile(r"\\(?:[A-Za-z@]+\*?|.)")

ITEM_RE = re.compile(r'\\item\b')

PROSE_RUN_RE = re.compile(r"[^\\$]+")

TEXT_RUN_RE = re.compile(r"[^\\${}]+")

COMMENT_RUN_RE = re.compile(r"[^\\%]+")

LINE_END_RE = re.compile(r"\r\n|[\r\n]")

CONTROL_WORD_RE = re.compile(r"\\[A-Za-z@]+")

TAG_RE = re.compile(r"\ue000[0-9]+\ue001")

CONTROL_RE = re.compile(r'[\\%]')

FIGURE_DOT_RE = re.compile(r'\bFigures?\.(?=\s)', re.I)

REF_COMMAND_RE = re.compile(r'\\(?:ref|autoref|cref|Cref|pageref)\*?\s*\{')

DEFINITION_RE = re.compile(r'\\(newcommand|renewcommand|providecommand|def)\*?\s*')

BODY_DEFINITION_RE = re.compile(
    r'\\(?:newcommand|renewcommand|providecommand|DeclareRobustCommand|def|gdef|edef|xdef)\*?(?![A-Za-z@])\s*')

PROSE_ENVS = {'abstract', 'center', 'flushleft', 'flushright', 'document',
              'titlepage', 'keywords', 'IEEEkeywords', 'MSC', 'subequations',
              'widetext', 'theorem', 'lemma', 'proof', 'corollary', 'assumption',
              'notation', 'definition', 'remark', 'proposition', 'example', 'claim', 'appendices'}

PROSE_ENVS |= {'quote', 'quotation', 'displayquote', 'acknowledgments',
               'acknowledgements', 'acknowledgement', 'acks', 'IEEEproof',
               'small', 'footnotesize', 'scriptsize', 'samepage', 'sloppypar'}

BOX_ENVS = {'tcolorbox', 'mdframed', 'framed', 'minipage', 'spacing',
            'multicols', 'multicols*', 'adjustwidth', 'adjustwidth*', 'landscape'}

def prose_envs():
    return PROSE_ENVS | _EXTRA_PROSE.get()

def box_open_end(text: str, start: int) -> int | None:
    """Consume a known layout wrapper signature, preserving its body."""
    env = ENV_RE.match(text, start)
    if not env or env.group(1) != 'begin' or env.group(2) not in BOX_ENVS | _EXTRA_BOXES.get():
        return None
    name = env.group(2)
    j = env.end()
    for _ in range(3 if name == 'minipage' else 1):
        gap = j
        while gap < len(text) and text[gap].isspace(): gap += 1
        option = arg_at(text, gap, '[', ']')
        if option is None: break
        j = option[1]
    required = 2 if name.startswith('adjustwidth') else int(name in {'minipage', 'spacing', 'multicols', 'multicols*'})
    for _ in range(required):
        gap = j
        while gap < len(text) and text[gap].isspace(): gap += 1
        arg = arg_at(text, gap)
        if arg is None: return None
        j = arg[1]
    return j

LENGTH_COMMANDS = {'setlength', 'addtolength', 'setcounter', 'addtocounter'}

DOCUMENT_BEGIN_RE = re.compile(r'\\begin\s*\{document\}')

DOCUMENT_SCAN_RE = re.compile(r'[\\%{}]')

CITATION_RE = re.compile(
    r'\\(?:[Cc]ite[A-Za-z]*|parencite|textcite|autocite|footcite)\*?(?![A-Za-z@])')

INLINE_TEXT_ARITY = {**dict.fromkeys(STYLE_WRAPPERS, 1), 'href': 2, 'url': 1,
                     'path': 1, 'footnote': 1, 'textcolor': 2}

ROOT_METADATA_OPTIONS = {
    'title': 1, 'author': 1, 'date': 0, 'thanks': 0, 'address': 1,
    'affiliation': 1, 'institute': 0, 'email': 1,
    'documentclass': 1, 'usepackage': 1, 'RequirePackage': 1,
}

# Explicit page-header/footer signatures: (optional arguments, required groups).
# These commands are layout metadata, even when set after a section heading.
HEADER_SIGNATURES = {
    **dict.fromkeys(('authorrunning', 'titlerunning', 'runningauthor', 'runningtitle',
                     'shortauthors', 'shorttitle', 'markright'), (0, 1)),
    'markboth': (0, 2),
    **dict.fromkeys(('fancyhead', 'fancyfoot', 'fancyhf',
                     'lhead', 'chead', 'rhead', 'lfoot', 'cfoot', 'rfoot'), (1, 1)),
}

# Only commands with a known signature may consume leading square brackets.
# In particular, \in[-2L,0) and \left[... are mathematical intervals, not options.
OPTIONAL_MACRO_ARGS = {
    **ROOT_METADATA_OPTIONS, 'sqrt': 1, 'includegraphics': 1,
    'footnote': 1, 'footnotetext': 1, 'footnotemark': 1,
    'caption': 1, 'captionof': 1, 'item': 1,
    'section': 1, 'subsection': 1, 'subsubsection': 1,
    'chapter': 1, 'part': 1, 'paragraph': 1, 'subparagraph': 1,
    '\\': 1,
}

TABLE_COLUMN_ENVS = {'tabular', 'tabular*', 'tabularx', 'tabulary', 'longtable', 'array'}

def definition_end(text: str, start: int) -> int | None:
    """Consume a full balanced macro declaration, including parameter tokens."""
    match = BODY_DEFINITION_RE.match(text, start)
    if not match: return None
    j = match.end()
    name = arg_at(text, j)
    if name:
        j = name[1]
    else:
        token = MACRO_RE.match(text, j)
        if not token: return None
        j = token.end()
    while j < len(text) and text[j].isspace(): j += 1
    if re.match(r'\\(?:def|gdef|edef|xdef)\b', text[start:]):
        while j < len(text) and text[j] != '{': j += 1
    else:
        while j < len(text) and text[j] == '[':
            option = arg_at(text, j, '[', ']')
            if option is None: return None
            j = option[1]
            while j < len(text) and text[j].isspace(): j += 1
    body = arg_at(text, j)
    return body[1] if body else None

def header_command_end(text: str, start: int) -> int | None:
    """Skip only complete known header/footer commands, never following prose."""
    command = CMD_RE.match(text, start)
    if not command or command.group(1) not in HEADER_SIGNATURES: return None
    optional, required = HEADER_SIGNATURES[command.group(1)]
    return command_args_end(text, command.end(), optional=optional, required=required)

def layout_command_end(text: str, start: int) -> int | None:
    """Recognize complete layout assignments without consuming following prose."""
    command = CMD_RE.match(text, start)
    if not command: return None
    name = command.group(1)
    if name in {'pagestyle', 'thispagestyle', 'pagenumbering', 'enlargethispage', 'newgeometry'}:
        return command_args_end(text, command.end(), optional=0, required=1)
    if name in {'pagebreak', 'nopagebreak'}:
        return command_args_end(text, command.end(), optional=1, required=0)
    if name == 'restoregeometry': return command.end()
    if name not in LENGTH_COMMANDS: return None
    j = command.end()
    for index in range(2):
        while j < len(text) and text[j].isspace(): j += 1
        arg = arg_at(text, j)
        if arg:
            j = arg[1]
        elif index == 0 and (token := MACRO_RE.match(text, j)) is not None:
            j = token.end()
        else:
            return None
    return j

def extract_labels(text: str) -> tuple[str, list[str]]:
    """Remove label commands while retaining their keys as node metadata."""
    out = []
    labels = []
    i = 0
    while i < len(text):
        if (run := PROSE_RUN_RE.match(text, i)) is not None:
            out.append(run.group()); i = run.end(); continue
        end = verb_end(text, i) if text[i] == '\\' else None
        if end is not None:
            out.append(text[i:end]); i = end; continue
        token = MACRO_RE.match(text, i)
        if token:
            j = token.end()
            if token.group() == r'\label':
                while j < len(text) and text[j].isspace(): j += 1
                arg = arg_at(text, j)
                if arg:
                    if arg[0] not in labels: labels.append(arg[0])
                    i = arg[1]; continue
            out.append(token.group()); i = token.end()
        else:
            out.append(text[i]); i += 1
    return ''.join(out), labels

def escaped(text: str, i: int) -> bool:
    n = 0
    i -= 1
    while i >= 0 and text[i] == "\\":
        n += 1
        i -= 1
    return n % 2 != 0

def arg_at(text: str, start: int, open_ch: str = "{", close_ch: str = "}") -> tuple[str, int] | None:
    if start >= len(text) or text[start] != open_ch:
        return None
    depth = brace_depth = 0
    for i in range(start, len(text)):
        ch = text[i]
        if ch not in (open_ch, close_ch, '{', '}') or escaped(text, i):
            continue
        if open_ch == '[':
            # Braced content inside an optional argument may contain literal [ or ].
            if ch == '{':
                brace_depth += 1
                continue
            if ch == '}':
                if brace_depth == 0:
                    return None
                brace_depth -= 1
                continue
            if brace_depth:
                continue
        if ch == open_ch:
            depth += 1
        elif ch == close_ch:
            depth -= 1
            if depth == 0:
                return text[start+1:i], i+1
    return None

def find_env_end(text: str, start: int, env: str) -> tuple[int, int] | None:
    begin = ENV_RE.match(text, start)
    if not begin or begin.group(1) != "begin" or begin.group(2) != env:
        return None
    # Literal environments terminate at their actual closing marker. Their
    # contents must not recursively interpret TeX commands or nested begins.
    if env in opaque_envs() or env == 'tikzpicture':
        ending = re.search(r'\\end\{' + re.escape(env) + r'\}', text[begin.end():])
        return ((begin.end() + ending.start(), begin.end() + ending.end())
                if ending else None)
    depth = 1
    i = begin.end()
    while i < len(text):
        control = CONTROL_RE.search(text, i)
        if control is None: break
        i = control.start()
        if text[i] == '%' and not escaped(text, i):
            newline = LINE_END_RE.search(text, i)
            i = newline.end() if newline else len(text)
            continue
        if text[i] != '\\':
            i += 1; continue
        literal = verb_end(text, i)
        if literal is not None:
            i = literal; continue
        token = ENV_RE.match(text, i)
        if env == 'equation*' and depth == 1 and text.startswith(r'\]', i):
            return i, i + 2
        if token:
            if token.group(2) == env:
                depth += 1 if token.group(1) == 'begin' else -1
                if depth == 0: return i, token.end()
            i = token.end(); continue
        declaration = definition_end(text, i)
        i = declaration if declaration is not None else macro_end(text, i)
    return None

def macro_end(text: str, start: int) -> int:
    """Skip braced arguments and known leading options without swallowing math."""
    token = MACRO_RE.match(text, start)
    if not token: return start + 1
    end = token.end()
    command = token.group()[1:].rstrip('*')
    optional = 2 if CITATION_RE.fullmatch(token.group()) else OPTIONAL_MACRO_ARGS.get(command, 0)
    while end < len(text):
        gap = end
        while gap < len(text) and text[gap].isspace(): gap += 1
        if gap >= len(text) or text[gap] not in '{[': break
        opening = text[gap]
        if opening == '[' and not optional:
            break
        arg = arg_at(text, gap, opening, '}' if opening == '{' else ']')
        if not arg: break
        if command == '\\' and opening == '[':
            # Row breaks accept a length, not a mathematical interval on the
            # following row. Never skip an arbitrary bracket group across ends.
            length = r'(?:[+-]?(?:\d+(?:[.,]\d*)?|\.\d+)\s*)?(?:pt|pc|in|bp|cm|mm|dd|cc|sp|ex|em|mu|\\[A-Za-z@]+)'
            if not re.fullmatch(r'\s*' + length + r'\s*', arg[0]):
                break
        # An interval after a required argument is not another optional argument.
        optional = optional - 1 if opening == '[' else 0
        end = arg[1]
    return end

def command_args_end(text: str, start: int, *, optional: int, required: int) -> int | None:
    """Read a known command signature; never consume extra prose groups."""
    i = start
    for opening, closing, count in (('[', ']', optional), ('{', '}', required)):
        for _ in range(count):
            j = i
            while j < len(text) and text[j].isspace():
                j += 1
            arg = arg_at(text, j, opening, closing)
            if arg is None:
                if opening == '{':
                    return None
                break
            i = arg[1]
    return i

def metadata_end(text: str, start: int) -> int | None:
    """Shield citation identifiers and table column specifications from math scans."""
    citation = CITATION_RE.match(text, start)
    if citation:
        return command_args_end(text, citation.end(), optional=2, required=1)
    env = ENV_RE.match(text, start)
    if not env or env.group(1) != 'begin' or env.group(2) not in TABLE_COLUMN_ENVS:
        return None
    j = env.end()
    if env.group(2) in {'tabular*', 'tabularx', 'tabulary'}:
        j = command_args_end(text, j, optional=0, required=1)
        if j is None: return None
    return command_args_end(text, j, optional=1, required=1)

def document_boundary(text: str) -> tuple[int, int] | None:
    """Find a top-level document opener outside comments, literals and definitions."""
    if not DOCUMENT_BEGIN_RE.search(text):
        return None
    i = depth = 0
    while (control := DOCUMENT_SCAN_RE.search(text, i)) is not None:
        j = control.start()
        ch = text[j]
        i = j + 1
        if ch == '%':
            newline = LINE_END_RE.search(text, i)
            if newline is None:
                break
            i = newline.end()
        elif ch == '{':
            depth += 1
        elif ch == '}':
            depth = max(0, depth - 1)
        else:
            literal = verb_end(text, j)
            if literal is not None:
                i = literal
                continue
            declaration = definition_end(text, j)
            if declaration is not None:
                i = declaration
                continue
            if depth == 0 and (match := DOCUMENT_BEGIN_RE.match(text, j)):
                return j, match.end()
            token = MACRO_RE.match(text, j)
            if token:
                i = token.end()
    return None

def discarded_end(text: str, i: int) -> int | None:
    """Recognize declared comment environments and complete literal false blocks.

    False blocks with an active else branch or unknown conditional nesting are
    deliberately left unresolved. This is not a general TeX interpreter.
    """
    env = ENV_RE.match(text, i)
    if env and env.group(1) == 'begin' and env.group(2) in _IGNORED_ENVS.get():
        end = find_env_end(text, i, env.group(2))
        return end[1] if end else None
    opener = MACRO_RE.match(text, i)
    if not opener or opener.group() != r'\iffalse': return None
    depth = 1
    pos = opener.end()
    while (control := CONTROL_RE.search(text, pos)) is not None:
        pos = control.start()
        if text[pos] == '%':
            end = LINE_END_RE.search(text, pos)
            pos = end.end() if end else len(text)
            continue
        token = MACRO_RE.match(text, pos)
        if token is None:
            pos += 1; continue
        name = token.group()
        pos = token.end()
        if name.startswith(r'\if'):
            if name not in {r'\iffalse', r'\iftrue', r'\if', r'\ifcat', r'\ifnum',
                            r'\ifdim', r'\ifodd', r'\ifvmode', r'\ifhmode', r'\ifmmode',
                            r'\ifinner', r'\ifvoid', r'\ifhbox', r'\ifvbox', r'\ifx',
                            r'\ifeof', r'\ifcase', r'\ifdefined', r'\ifcsname', r'\iffontchar'}:
                return None
            depth += 1
        elif name in {r'\else', r'\or'} and depth == 1:
            return None
        elif name == r'\fi':
            depth -= 1
            if depth == 0: return pos
    return None

def verb_end(text: str, i: int) -> int | None:
    discarded = discarded_end(text, i)
    if discarded is not None: return discarded
    m = VERB_RE.match(text, i)
    if m:
        end = text.find(m.group(1), m.end())
        return end+1 if end >= 0 else None
    m = ENV_RE.match(text, i)
    if m and m.group(1) == "begin" and (m.group(2) in opaque_envs() or m.group(2) == 'tikzpicture'):
        end = find_env_end(text, i, m.group(2))
        return end[1] if end else None
    return None

def strip_comments(tex: str) -> str:
    r"""Remove a TeX comment and its line ending, preserving \% and literals."""
    out = []
    i = 0
    while i < len(tex):
        if (run := COMMENT_RUN_RE.match(tex, i)) is not None:
            out.append(run.group()); i = run.end(); continue
        if tex[i] == "\\":
            if (end := verb_end(tex, i)) is not None:
                out.append(tex[i:end]); i = end; continue
            # Consume the control token as a unit: \% is not a comment,
            # whereas the % following a double backslash still starts one.
            if (token := MACRO_RE.match(tex, i)) is not None:
                out.append(token.group()); i = token.end(); continue
        if tex[i] == "%":
            newline = LINE_END_RE.search(tex, i)
            if newline is None:
                break
            i = newline.end()
            # TeX ignores indentation at the start of the continuation line.
            while i < len(tex) and tex[i] in ' \t':
                i += 1
            if i < len(tex) and out:
                if tex[i] in '\r\n' and not out[-1].rstrip(' \t').endswith(('\r', '\n')):
                    # A genuinely blank following line still ends a paragraph.
                    out.append(newline.group())
                elif CONTROL_WORD_RE.fullmatch(out[-1]) and re.match(r'[A-Za-z@]', tex[i]):
                    # Keep a control word from absorbing letters on the next line.
                    out.append(' ')
            continue
        out.append(tex[i]); i += 1
    return "".join(out)

def declared_verbatim_environments(text: str) -> set[str]:
    """Read explicit fancyvrb wrappers without inferring semantics from a name."""
    result = set()
    if r'\VerbatimEnvironment' not in text: return result
    declaration = re.compile(r'\\(?:newenvironment|renewenvironment)\*?\s*')
    controls = re.compile(r'\\')
    i = 0
    while (control := controls.search(text, i)) is not None:
        i = control.start()
        literal = verb_end(text, i) or definition_end(text, i)
        if literal is not None:
            i = literal; continue
        match = declaration.match(text, i)
        if not match:
            token = MACRO_RE.match(text, i)
            i = token.end() if token else i + 1
            continue
        j = match.end()
        name = arg_at(text, j)
        if name is None:
            i = j; continue
        j = name[1]
        for _ in range(2):
            while j < len(text) and text[j].isspace(): j += 1
            option = arg_at(text, j, '[', ']')
            if option is None: break
            j = option[1]
        while j < len(text) and text[j].isspace(): j += 1
        begin = arg_at(text, j)
        if begin is None:
            i = j; continue
        j = begin[1]
        while j < len(text) and text[j].isspace(): j += 1
        end = arg_at(text, j)
        if end is None:
            i = j; continue
        bases = set(re.findall(r'\\begin\s*\{([^{}]+)\}', begin[0])) & OPAQUE_ENVS
        result.discard(name[0])
        if (re.fullmatch(r'[A-Za-z0-9*@_-]+', name[0]) and
                re.search(r'\\VerbatimEnvironment(?![A-Za-z@])', begin[0]) and
                any(re.search(r'\\end\s*\{' + re.escape(base) + r'\}', end[0]) for base in bases)):
            result.add(name[0])
        i = end[1]
    return result
