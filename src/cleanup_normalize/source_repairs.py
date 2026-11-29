"""Narrow, documented source corrections applied after slicing original spans."""

# Confirmed in both downloaded ifacconf.tex and parsed merged.tex, v1 and v2.
# The correction closes the plain grouping around mu_i. It changes no command,
# variable, index, operator or punctuation. Other malformed formulas stay errors.
MU_COLUMN_BEFORE = r'$ \mu=\text{col}(({\mu_{i})_{i=1}^N)$'
MU_COLUMN_AFTER = r'$ \mu=\text{col}(({\mu_{i}})_{i=1}^N)$'
SPEEDUP_BEFORE = r'\multirow{5}{*}{FP32}  & n &  &  & \(\simx'
SPEEDUP_AFTER = r'\multirow{5}{*}{FP32}  & n &  &  & \(\sim\)x'


def apply_source_repairs(text, publication_key, version, source_offset):
    """Return corrected text and a reversible audit trail; never modify inputs."""
    if publication_key == '2511-14048' and version in (1, 2):
        before, after, code = MU_COLUMN_BEFORE, MU_COLUMN_AFTER, 'balance_mu_column_group'
        reason = 'Close the unmatched plain group around mu_i in the column-vector definition.'
        verified = 'Downloaded ifacconf.tex and parsed merged.tex, 2511.14048/v1 and v2.'
    elif publication_key == '2511-13453' and version == 1:
        before, after, code = SPEEDUP_BEFORE, SPEEDUP_AFTER, 'close_speedup_placeholder_math'
        reason = ('Repair the single malformed FP32/n speed-up cell using the identical '
                  'neighboring cells: inline sim followed by literal x. Source has no simx declaration. '
                  'This is an explicit editorial correction, not TeX execution.')
        verified = 'Downloaded results.tex:1035 and parsed merged.tex:1222; adjacent speed-up cells.'
    elif publication_key == '2601-20494' and version in (3, 4):
        before = r'\flux{1}{i+\frac{1}{2}}{j}{\rho_{i,j}^n$}}'
        after = r'\flux{1}{i+\frac{1}{2}}{j}{\rho_{i,j}^n}$}'
        code = 'close_flux_argument_before_math_end'
        reason = ('Move the existing flux-argument closing brace before the math dollar. '
                  'The source explicitly defines flux with four arguments; retain every '
                  'symbol and the outer revc closing brace.')
        verified = 'Downloaded numschemes2D.tex and parsed merged.tex, 2601.20494/v3 and v4; explicit four-argument flux definition.'
    elif publication_key == '2601-18237' and version in (1, 2, 3):
        before = (r'\texorpdfstring{$\bm{\mu\to e\gamma$}}{} and '
                  r'\texorpdfstring{\bm{$\mu\to 3e$}}{}')
        after = (r'\texorpdfstring{$\bm{\mu\to e\gamma}$}{} and '
                 r'\texorpdfstring{$\bm{\mu\to 3e}$}{}')
        code = 'nest_heading_bold_math_inside_dollars'
        reason = ('Reorder existing math delimiters around the complete bm arguments in '
                  'the section title. Preserve both reactions, bold styling and bookmark arguments; '
                  'this is a scoped editorial syntax correction, not a compilation claim.')
        verified = 'Downloaded SUSY.tex and parsed merged.tex:619 (v1/v2), :635 (v3).'
    else:
        return text, []
    count = text.count(before)
    if not count:
        return text, []
    if count != 1:
        raise ValueError(f'Ambiguous known source repair: repeated {code}')
    start = text.index(before)
    record = {
        'code': code,
        'source_span': [source_offset + start, source_offset + start + len(before)],
        'before': before,
        'after': after,
        'reason': reason,
        'verified_against': verified,
    }
    return text.replace(before, after, 1), [record]
