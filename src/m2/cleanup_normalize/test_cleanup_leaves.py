"""Regression tests for math syntax, metadata boundaries and audited source repair."""
import json
from pathlib import Path
import unittest
import tempfile
import contextlib
import io

if __package__:
    from . import cleanup_leaves as cleanup
    from .source_repairs import MU_COLUMN_AFTER, MU_COLUMN_BEFORE, apply_source_repairs
else:
    import cleanup_leaves as cleanup
    from source_repairs import MU_COLUMN_AFTER, MU_COLUMN_BEFORE, apply_source_repairs


class MathIntervalTests(unittest.TestCase):
    def test_relation_does_not_consume_half_open_interval(self):
        text = r'\in[-2L,0),\end{equation} later [0,1]'
        self.assertEqual(cleanup.macro_end(text, 0), len(r'\in'))

    def test_unknown_command_does_not_guess_optional_arguments(self):
        text = r'\customrelation[-2L,0)\end{equation} later ]'
        self.assertEqual(cleanup.macro_end(text, 0), len(r'\customrelation'))

    def test_environment_ends_before_later_brackets(self):
        text = (r'\begin{equation}s(\theta)=\begin{cases}'
                r'\theta+2L,&\theta\in[-2L,0),\\[2pt]'
                r'\theta-2L,&\theta\in[0,2L).\end{cases}\end{equation}'
                r' Follow-up text $\varepsilon\in(0,1]$.')
        end = cleanup.find_env_end(text, 0, 'equation')
        self.assertIsNotNone(end)
        self.assertEqual(text[end[0]:end[1]], r'\end{equation}')
        self.assertTrue(text[end[1]:].startswith(' Follow-up'))
        normalized = cleanup.normalize_text(text)
        self.assertIn(r'\in[-2L,0)', normalized)
        self.assertIn('Follow-up text', normalized)

    def test_interval_after_required_argument_is_not_an_option(self):
        for command in (r'\mathbb{R}', r'\sqrt{2}', r'\cite{key}'):
            text = command + r'[0,1)\end{equation} later ]'
            self.assertEqual(cleanup.macro_end(text, 0), len(command))

    def test_known_optional_arguments_are_still_opaque(self):
        for command in (r'\sqrt[3]{x}', r'\citep[see][p. 2]{key}',
                        r'\includegraphics[width=2cm]{figure}', r'\\[2pt]'):
            self.assertEqual(cleanup.macro_end(command + ' next', 0), len(command))

    def test_macro_definition_and_verbatim_do_not_close_environment(self):
        text = (r'\begin{equation}\def\example{\end{equation}}'
                r'\verb|\end{equation}| x=1\end{equation} tail')
        end = cleanup.find_env_end(text, 0, 'equation')
        self.assertIsNotNone(end)
        self.assertEqual(text[end[1]:], ' tail')

    def test_real_unclosed_math_still_fails(self):
        for text in (r'\begin{equation}x=1', r'$x=1'):
            with self.assertRaises(ValueError):
                cleanup.normalize_text(text)

    def test_list_with_interval_preserves_formula_and_following_item(self):
        merged = (r'\begin{document}\begin{enumerate}'
                  r'\item First \[x\in[-2L,0)\]'
                  r'\item Second $y\in(0,1]$.\end{enumerate}\end{document}')
        root = 'test@v1#document'
        outline = {'publication_key': 'test', 'version': 1, 'status': 'ok',
                   'root_node_id': root,
                   'nodes': [{'node_id': root, 'kind': 'document', 'parent_id': None}],
                   'body_segments': [{'parent_id': root, 'span': [0, len(merged)]}]}
        result = cleanup.transform(merged, outline)
        self.assertEqual(result['cleanup_status'], 'completed')
        self.assertEqual(result['leaf_counts']['block_formula'], 1)
        self.assertEqual(sum(n['kind'] == 'item' for n in result['nodes']), 2)
        self.assertTrue(any('Second' in n.get('content', '') for n in result['nodes']))


class LatexSyntaxTests(unittest.TestCase):
    def test_spaced_environment_end_preserves_following_prose(self):
        text = r'\begin {eqnarray}x&=&1\end {eqnarray} After.'
        end, form, body = cleanup.math_token(text, 0)
        self.assertEqual(text[end:], ' After.')
        self.assertEqual(form, 'eqnarray')
        self.assertEqual(body, 'x&=&1')
        self.assertIn('After.', cleanup.normalize_text(text))

    def test_alignat_unbraced_argument_is_exactly_one_token(self):
        for body, expected in [('1x&=y', '{1}\nx&=y'),
                               ('12x&=y', '{1}\n2x&=y'),
                               (r'\countpairs x&=y', '{\\countpairs}\nx&=y'),
                               ('{12}x&=y', '{12}\nx&=y')]:
            with self.subTest(body=body):
                self.assertIn(expected, cleanup.canonical_math('alignat', body)[1])

    def test_mixed_inline_delimiters_close_at_the_first_valid_token(self):
        for text in (r'\(x$ after $y$', r'$x\) after \(y\)'):
            end, form, body = cleanup.math_token(text, 0)
            self.assertEqual((form, body), ('inline', 'x'))
            self.assertTrue(text[end:].startswith(' after '))
            self.assertEqual(cleanup.normalize_text(text), '$x$ after $y$')

    def test_escaped_and_grouped_dollars_do_not_end_outer_formula(self):
        for text in (r'\(x+\text{cost \$5}$ tail',
                     r'$x+\text{inner $y$}$ tail'):
            end, _, body = cleanup.math_token(text, 0)
            self.assertEqual(text[end:], ' tail')
            self.assertIn('text{', body)

    def test_mixed_delimiters_do_not_hide_unclosed_or_nested_math(self):
        for text in (r'\(x', r'$x', r'\(x \(y\)', r'$x$$'):
            with self.subTest(text=text), self.assertRaises(ValueError):
                cleanup.normalize_text(text)

    def test_declaration_alias_is_proven_and_body_stays_opaque(self):
        text = (r'\newcommand{\nc}{\newcommand}'
                r'\nc\beq{\begin{equation}}\nc\eeq{\end{equation}}')
        aliases = cleanup.declaration_aliases(text)
        self.assertEqual(aliases, {r'\nc': r'\newcommand'})
        expanded = cleanup.expand_declaration_aliases(text, aliases)
        self.assertIn(r'\newcommand\beq{\begin{equation}}', expanded)
        self.assertEqual(cleanup.normalize_text(expanded), '')
        self.assertEqual(cleanup.math_aliases(expanded, len(expanded))[r'\beq'],
                         r'\begin{equation}')

    def test_unknown_or_conflicting_declaration_alias_is_not_guessed(self):
        for text in (r'\nc\beq{\begin{equation}}',
                     r'\newcommand{\nc}{\newcommand}\renewcommand{\nc}[1]{#1}',
                     r'\verb|\newcommand{\nc}{\newcommand}|'):
            self.assertEqual(cleanup.declaration_aliases(text), {})

    def test_body_declaration_alias_transform_preserves_source_spans(self):
        text = (r'\begin{document}\newcommand{\nc}{\newcommand}'
                r'\nc\beq{\begin{equation}}\nc\eeq{\end{equation}}'
                r'Before. \beq x=1\eeq After.\end{document}')
        root = 'test@v1#document'
        outline = {'publication_key': 'test', 'version': 1, 'status': 'ok',
                   'root_node_id': root,
                   'nodes': [{'node_id': root, 'kind': 'document', 'parent_id': None}],
                   'body_segments': [{'parent_id': root, 'span': [0, len(text)]}]}
        result = cleanup.transform(text, outline)
        self.assertEqual(result['leaf_counts']['block_formula'], 1)
        formulas = [n for n in result['nodes'] if n['kind'] == 'block_formula']
        self.assertIn('x=1', formulas[0]['content'])
        self.assertEqual(formulas[0]['source_segment_span'], [0, len(text)])
        self.assertFalse(any('newcommand' in n.get('content', '') for n in result['nodes']))

    def test_four_reported_publications(self):
        root = Path(__file__).resolve().parents[2] / 'parsed_structure/parsed_structure'
        for aid in ('2609-16649', '2608-11904', '2511-15876', '2511-13671'):
            folder = root / aid / 'v1'
            if not folder.exists():
                self.skipTest('Local parsed dataset not available')
            with self.subTest(arxiv_id=aid):
                outline = json.loads((folder / 'outline.json').read_text(encoding='utf-8'))
                result = cleanup.transform((folder / 'merged.tex').read_text(encoding='utf-8'), outline)
                self.assertEqual(result['cleanup_status'], 'completed')
                self.assertGreater(result['total_leaves'], 0)


class ContextMathTests(unittest.TestCase):
    def transform_text(self, text, publication='test', version=1):
        root = f'{publication}@v{version}#document'
        outline = {'publication_key': publication, 'version': version, 'status': 'ok',
                   'root_node_id': root,
                   'nodes': [{'node_id': root, 'kind': 'document', 'parent_id': None}],
                   'body_segments': [{'parent_id': root, 'span': [0, len(text)]}]}
        return cleanup.transform(text, outline)

    def test_table_column_declarations_stay_unchanged(self):
        for env, args in [('tabular', r'{>{$}l<{$} c}'),
                          ('tabular*', r'{\textwidth}[t]{>{$}l<{$} c}'),
                          ('tabularx', r'{\linewidth}{>{$}X<{$} c}')]:
            text = r'\begin{' + env + '}' + args + r'a & $x$.\\\end{' + env + '}'
            normalized = cleanup.normalize_text(text)
            self.assertIn(args, normalized)
            self.assertIn('$x$', normalized)
            result = self.transform_text(r'\begin{document}' + text + r' After.\end{document}')
            self.assertTrue(any('After.' in n.get('content', '') for n in result['nodes']))
            self.assertEqual(result['leaf_counts']['table'], 1)

    def test_citation_key_dollar_is_not_parsed_as_math(self):
        citation = r'\citet[see $x$][p. 2]{limbergDiscovery$rmFeSim2025}'
        self.assertEqual(cleanup.normalize_text(citation), citation)
        text = r'\begin{document}Read ' + citation + r'. Then $y$.\end{document}'
        result = self.transform_text(text)
        content = ' '.join(n.get('content', '') for n in result['nodes'])
        self.assertIn(citation, content)
        self.assertIn('Then $y$.', content)
        self.assertEqual(result['cleanup_status'], 'completed')
        self.transform_text(r'\begin{document}\begin{itemize}\item Read ' + citation
                            + r'.\item Next.\end{itemize}\end{document}')

    def test_verified_closing_macros_keep_labels_and_following_text(self):
        for declaration in (r'\newcommand\eeq[1]{\label{#1}\end{equation}}',
                            r'\newcommand{\eeq}[1]{\label{#1}\end{equation}}',
                            r'\def\eeq#1{\label{#1}\end{equation}}'):
            with self.subTest(declaration=declaration):
                text = declaration + r'\begin{document}\begin{equation}x=1\eeq{eq:x} After.\end{document}'
                result = self.transform_text(text)
                formula = next(n for n in result['nodes'] if n['kind'] == 'block_formula')
                self.assertEqual(formula['labels'], ['eq:x'])
                self.assertIn('x=1', formula['content'])
                self.assertTrue(any('After.' in n.get('content', '') for n in result['nodes']))

    def test_unverified_or_optional_closing_macros_are_not_guessed(self):
        for text in (r'\newcommand\eeq[1][default]{\label{#1}\end{equation}}',
                     r'\def\eeq#1, {\label{#1}\end{equation}}',
                     r'\def\eeq#1{\label{#1}\end{equation}}\def\eeq#1{#1}',
                     r'\verb|\def\eeq#1{\label{#1}\end{equation}}|',
                     r'\newcommand\eeq[1]{#1}'):
            self.assertEqual(cleanup.math_closing_macros(text), {})

    def test_definition_and_citation_are_not_changed_by_closer_expansion(self):
        definition = r'\def\eeq#1{\label{#1}\end{equation}}'
        citation = r'\cite{literal\eeq{key}$}'
        aliases = cleanup.math_closing_macros(definition)
        text = definition + citation
        self.assertEqual(cleanup.expand_math_closers(text, aliases), text)

    def test_source_repair_is_scoped_reversible_and_keeps_original_spans(self):
        text = r'\begin{document}Before. ' + MU_COLUMN_BEFORE + r' After.\end{document}'
        for version in (1, 2):
            result = self.transform_text(text, publication='2511-14048', version=version)
            self.assertEqual(result['cleanup_status'], 'completed_with_warnings')
            repair = result['source_repairs'][0]
            self.assertEqual(text[slice(*repair['source_span'])], MU_COLUMN_BEFORE)
            self.assertEqual(repair['after'], MU_COLUMN_AFTER)
            self.assertEqual(result['source_merged_length'], len(text))
            self.assertIn('After.', ' '.join(n.get('content', '') for n in result['nodes']))
        with self.assertRaises(ValueError):
            self.transform_text(text, publication='other-paper')

    def test_real_requested_publications(self):
        root = Path(__file__).resolve().parents[2] / 'parsed_structure/parsed_structure'
        for aid, versions in [('2609-17739', (1,)), ('2608-10904', (1,)),
                              ('2608-12463', (1,)), ('2601-21292', (1,)),
                              ('2511-14048', (1, 2))]:
            for version in versions:
                folder = root / aid / f'v{version}'
                if not folder.exists(): self.skipTest('Local parsed dataset not available')
                with self.subTest(arxiv_id=aid, version=version):
                    raw = (folder / 'merged.tex').read_text(encoding='utf-8')
                    outline = json.loads((folder / 'outline.json').read_text(encoding='utf-8'))
                    result = cleanup.transform(raw, outline)
                    self.assertTrue(result['cleanup_status'].startswith('completed'))
                    self.assertGreater(result['total_leaves'], 0)


class MathBoundaryTests(unittest.TestCase):
    def test_empty_inline_math_does_not_turn_into_display_math(self):
        for text in (r'make\_node\(\) tail', r'make\_node\(  \) tail',
                     r'make\_node\begin{math}\end{math} tail'):
            self.assertEqual(cleanup.normalize_text(text), r'make\_node tail')
        with self.assertRaises(ValueError):
            cleanup.normalize_text('$$x')

    def test_control_space_is_preserved_and_dollar_stays_unescaped(self):
        text = r'\(x\ \) after $y$.'
        normalized = cleanup.normalize_text(text)
        self.assertEqual(normalized, '$x\\ $ after $y$.')
        self.assertEqual(cleanup.normalize_text(normalized), normalized)
        for body in ('x ', 'x\\ ', 'x\\  ', 'x\\\t'):
            normalized = cleanup.canonical_math('inline', body)[1]
            self.assertEqual(cleanup.math_token(normalized, 0)[0], len(normalized))

    def test_row_break_does_not_swallow_an_interval_or_end_marker(self):
        text = (r'\begin{equation}\begin{dcases}'
                + '0 & q<N,\\\\\n[2,\\infty) & q=N,\\\\\n'
                + r'[2,\infty] & q>N.\end{dcases}\end{equation} tail')
        end = cleanup.find_env_end(text, 0, 'equation')
        self.assertEqual(text[end[1]:], ' tail')
        self.assertIn('tail', cleanup.normalize_text(text))
        for option in (r'\\[2pt]', r'\\[-.8em]', r'\\[0.5\baselineskip]'):
            self.assertEqual(cleanup.macro_end(option + ' next', 0), len(option))
        self.assertEqual(cleanup.macro_end('\\\\\n[2,\\infty) later ]', 0), 2)

    def test_new_parsing_cases_and_source_repair_provenance(self):
        root = Path(__file__).resolve().parents[3] / 'data/output/parsed_structure'
        for aid in ('2511-12039', '2511-12229', '2511-13453', '2511-15285'):
            folder = root / aid / 'v1'
            if not folder.exists(): self.skipTest('New parsed dataset not available')
            with self.subTest(aid=aid):
                raw = (folder / 'merged.tex').read_text(encoding='utf-8')
                result = cleanup.transform(raw, json.loads((folder / 'outline.json').read_text(encoding='utf-8')))
                self.assertTrue(result['cleanup_status'].startswith('completed'))
                if aid == '2511-13453':
                    self.assertEqual(result['cleanup_status'], 'completed_with_warnings')
                    repair = result['source_repairs'][0]
                    self.assertEqual(raw[slice(*repair['source_span'])], repair['before'])
                    self.assertIn(r'\(\sim\)x', repair['after'])


class RemainingCaseTests(unittest.TestCase):
    def transform_text(self, text):
        return ContextMathTests().transform_text(text)

    def test_shell_variables_are_literal_in_verbatim(self):
        code = '\\begin{Verbatim}\ncd "$SPECTER_WORK/downloads"\n' + 'do tar -xzf "downloads/specter-ae-$f.tar.gz"\n\\end{Verbatim}'
        result = self.transform_text(r'\begin{document}' + code + r' After.\end{document}')
        node = next(n for n in result['nodes'] if n.get('subtype') == 'listing')
        self.assertEqual(node['content'], code)
        self.assertTrue(any('After.' in n.get('content', '') for n in result['nodes']))

    def test_declared_code_environment_is_document_local(self):
        body = r'\begin{code}$unpaired\end{code}'
        text = r'\lstnewenvironment{code}{}{}\begin{document}' + body + r'\end{document}'
        result = self.transform_text(text)
        self.assertTrue(any(n.get('content') == body for n in result['nodes']))
        with self.assertRaises(ValueError): self.transform_text(r'\begin{document}' + body + r'\end{document}')

    def test_blank_lines_inside_formula_do_not_split_paragraph(self):
        text = 'Before $\\begin{pmatrix}a\\\\\n\nb\\end{pmatrix}$ after.\n\nNext.'
        chunks = cleanup.paragraph_chunks(text)
        self.assertEqual(len(chunks), 2)
        self.assertIn('b\\end{pmatrix}$ after.', chunks[0])
        self.transform_text(r'\begin{document}' + text + r'\end{document}')

    def test_explicit_parenthesis_redefinition_is_respected(self):
        definition = r'\def\({\left(}\def\){\right)}'
        text = definition + r'\begin{document}$f\(x\)$.\end{document}'
        result = self.transform_text(text)
        self.assertTrue(any(r'$f\left(x\right)$' in n.get('content', '') for n in result['nodes']))
        self.assertEqual(cleanup.normalize_text(r'\(x\)'), '$x$')

    def test_empty_table_cell_and_tikz_labels_do_not_open_display_math(self):
        table = r'\begin{tabular}{cc}$$&$x$\\\end{tabular}'
        self.assertNotIn('$$', cleanup.normalize_text(table))
        tikz = r'\begin{tikzpicture}\node {$$};\end{tikzpicture}'
        self.assertEqual(cleanup.normalize_text(tikz), tikz)

    def test_display_closure_still_requires_a_closer(self):
        source = r'\begin{equation*}x=1\] tail'
        end, _, body = cleanup.math_token(source, 0)
        self.assertEqual((body, source[end:]), ('x=1', ' tail'))
        with self.assertRaises(ValueError): cleanup.math_token(r'\begin{equation*}x=1', 0)

    def test_comment_contents_are_excluded_and_include_override_is_respected(self):
        text = r'\begin{document}Before.\begin{comment}charged $220.\end{comment} After.\end{document}'
        result = self.transform_text(text)
        content = ' '.join(n.get('content', '') for n in result['nodes'])
        self.assertNotIn('220', content)
        self.assertIn('Before.', content)
        self.assertIn('After.', content)
        with self.assertRaises(ValueError):
            self.transform_text(r'\includecomment{comment}' + text)

    def test_inactive_false_branch_does_not_scan_broken_math(self):
        text = r'\begin{document}Before.\iffalse broken $ \iftrue nested \fi \fi After.\end{document}'
        result = self.transform_text(text)
        content = ' '.join(n.get('content', '') for n in result['nodes'])
        self.assertNotIn('broken', content)
        self.assertIn('After.', content)
        self.assertIsNone(cleanup.discarded_end(r'\iffalse x\else visible\fi', 0))
        self.assertIsNone(cleanup.discarded_end(r'\iffalse\ifcustom x\fi\fi', 0))
        self.assertIsNone(cleanup.discarded_end(r'\iffalse incomplete', 0))

    def test_index_dollars_inside_prose_commands_are_metadata(self):
        text = r'\begin{document}\textbf{\index{unbalanced $ metadata}Visible $x$.}\end{document}'
        result = self.transform_text(text)
        content = ' '.join(n.get('content', '') for n in result['nodes'])
        self.assertIn('Visible $x$.', content)
        self.assertNotIn('metadata', content)

    def test_layout_box_cleans_nested_empty_table_cells(self):
        table = r'\begin{tabular}{cc}$$&$x$\\$$&$y$\\\end{tabular}'
        for box in (r'\scalebox{0.8}{' + table + '}',
                    r'\resizebox{\textwidth}{!}{' + table + '}'):
            normalized = cleanup.normalize_text(box)
            self.assertNotIn('$$', normalized)
            self.assertIn('$x$', normalized)
            self.assertIn('$y$', normalized)

    def test_pdf_bookmark_argument_does_not_enter_rendered_math(self):
        text = r'\texorpdfstring{$S^3_{b_1,b_2}}{bookmark}$'
        self.assertEqual(cleanup.normalize_text(text), '$S^3_{b_1,b_2}$')
        literal = r'\verb|\texorpdfstring{keep}{both}|'
        self.assertEqual(cleanup.rendered_tex(literal), literal)

    def test_prose_macro_does_not_hide_paragraph_breaks(self):
        self.assertEqual(len(cleanup.paragraph_chunks('\\abstract{First.\n\nSecond.}')), 2)

    def test_flux_source_repair_is_scoped_and_preserves_symbols(self):
        before = r'\flux{1}{i+\frac{1}{2}}{j}{\rho_{i,j}^n$}}'
        for version in (3, 4):
            after, repairs = apply_source_repairs(before, '2601-20494', version, 12)
            self.assertEqual(after, r'\flux{1}{i+\frac{1}{2}}{j}{\rho_{i,j}^n}$}')
            self.assertEqual(repairs[0]['source_span'], [12, 12 + len(before)])
            self.assertEqual(after.replace('}', ''), before.replace('}', ''))
        self.assertEqual(apply_source_repairs(before, 'other', 3, 0), (before, []))

    def test_heading_repair_keeps_raw_title_and_records_original_coordinates(self):
        title = (r'Contrasts from \texorpdfstring{$\bm{\mu\to e\gamma$}}{} and '
                 r'\texorpdfstring{\bm{$\mu\to 3e$}}{}')
        prefix = r'\begin{document}'
        heading = r'\section{' + title + '}'
        source = prefix + heading + r'Body.\end{document}'
        root, hid = '2601-18237@v1#document', '2601-18237@v1#h1'
        outline = {'publication_key': '2601-18237', 'version': 1, 'status': 'ok',
                   'root_node_id': root,
                   'nodes': [{'node_id': root, 'kind': 'document', 'parent_id': None},
                             {'node_id': hid, 'kind': 'heading', 'parent_id': root,
                              'title_raw': title, 'span': [len(prefix), len(prefix + heading)]}],
                   'body_segments': [{'parent_id': root, 'span': [0, len(prefix)]},
                                     {'parent_id': hid, 'span': [len(prefix + heading), len(source)]}]}
        result = cleanup.transform(source, outline)
        self.assertEqual(result['cleanup_status'], 'completed_with_warnings')
        node = next(n for n in result['nodes'] if n['kind'] == 'heading')
        self.assertEqual(node['title_raw'], title)
        self.assertEqual(outline['nodes'][1]['title_raw'], title)
        self.assertIn(r'$\bm{\mu\to e\gamma}$', node['content'])
        self.assertIn(r'$\bm{\mu\to 3e}$', node['content'])
        repair = result['source_repairs'][0]
        self.assertEqual(source[slice(*repair['source_span'])], repair['before'])


class LayoutAndRerunTests(unittest.TestCase):
    def test_theorem_alias_keeps_title_math_and_body_without_environment_tokens(self):
        source = (r'\newtheorem{lem}{Lemma}\begin{document}'
                  r'\begin{lem}[Useful result]First $x=1$.\end{lem}'
                  r'After.\end{document}')
        result = ContextMathTests().transform_text(source)
        content = ' '.join(n.get('content', '') for n in result['nodes'])
        self.assertIn('Useful result', content)
        self.assertIn('First $x=1$.', content)
        self.assertIn('After.', content)
        self.assertNotIn(r'\begin{lem}', content)
        self.assertNotIn(r'\end{lem}', content)
        self.assertIn(r'\begin{lem}', cleanup.normalize_text(r'\begin{lem}Visible.\end{lem}'))

    def test_layout_boxes_keep_prose_and_formula_but_not_style_arguments(self):
        source = (r'\newtcolorbox{promptbox}{colback=red}\begin{document}'
                  r'\begin{minipage}[t]{0.5\textwidth}'
                  r'\begin{promptbox}[colback=blue]Keep this.\[x=1\]'
                  r'\end{promptbox}\end{minipage}After.\end{document}')
        result = ContextMathTests().transform_text(source)
        content = ' '.join(n.get('content', '') for n in result['nodes'])
        self.assertIn('Keep this.', content)
        self.assertIn('After.', content)
        self.assertEqual(result['leaf_counts']['block_formula'], 1)
        self.assertNotIn('colback', content)
        self.assertNotIn('textwidth', content)
        self.assertNotIn(r'\begin{promptbox}', content)

    def test_page_style_options_are_removed_and_twocolumn_body_is_preserved(self):
        source = (r'\begin{document}\pagestyle{plain}\thispagestyle{empty}'
                  r'\pagebreak[4]\nopagebreak[2]'
                  r'\twocolumn[Printed $x=1$.]After.\end{document}')
        result = ContextMathTests().transform_text(source)
        content = ' '.join(n.get('content', '') for n in result['nodes'])
        self.assertIn('Printed $x=1$.', content)
        self.assertIn('After.', content)
        for layout in ('pagestyle', 'plain', 'empty', '[4]', '[2]', 'twocolumn'):
            self.assertNotIn(layout, content)

    def test_declared_verbatim_wrapper_is_atomic_and_document_local(self):
        declaration = (r'\newenvironment{myverbatim}{\VerbatimEnvironment'
                       r'\begin{Verbatim}}{\end{Verbatim}}')
        block = '\\begin{myverbatim}\nTitle: X\n\nraw $unclosed\n\\end{myverbatim}'
        source = declaration + r'\begin{document}Before.' + block + r'After.\end{document}'
        result = ContextMathTests().transform_text(source)
        self.assertEqual([n['content'] for n in result['nodes'] if n.get('subtype') == 'listing'], [block])
        self.assertFalse(any('myverbatim' in n.get('content', '') for n in result['nodes']
                             if n['kind'] in {'paragraph', 'sentence'}))
        with self.assertRaises(ValueError):
            ContextMathTests().transform_text(r'\begin{document}' + block + r'\end{document}')
        self.assertEqual(cleanup.declared_verbatim_environments(
            r'\verb|' + declaration + '|'), set())
        self.assertEqual(cleanup.declared_verbatim_environments(declaration +
            r'\renewenvironment{myverbatim}{Visible}{End}'), set())

    def test_layout_only_segment_does_not_create_content(self):
        result = ContextMathTests().transform_text(
            r'\begin{document}\onecolumn\newpage\twocolumn\cleardoublepage\vfill\end{document}')
        self.assertEqual(result['total_leaves'], 0)
        self.assertFalse(any(n['kind'] == 'paragraph' for n in result['nodes']))
        self.assertEqual(cleanup.normalize_text(r'Before\hfill After.'), 'Before After.')

    def test_rerun_removes_backups_and_invalidates_failed_output(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            raw = r'\begin{document}Valid.\end{document}'
            outline = {'publication_key': 'test', 'version': 1, 'status': 'ok',
                       'root_node_id': 'root',
                       'nodes': [{'node_id': 'root', 'kind': 'document', 'parent_id': None}],
                       'body_segments': [{'parent_id': 'root', 'span': [0, len(raw)]}]}
            input_file, merged = root / 'outline.json', root / 'merged.tex'
            input_file.write_text(json.dumps(outline), encoding='utf-8')
            merged.write_text(raw, encoding='utf-8')
            destination = root / 'out'
            result_file = destination / 'test/v1/cleaned_nodes.json'
            backup = result_file.with_name('cleaned_nodes.previous.json')
            with contextlib.redirect_stdout(io.StringIO()):
                cleanup.run_pairs([(input_file, merged)], destination)
                backup.write_text('old', encoding='utf-8')
                cleanup.run_pairs([(input_file, merged)], destination)
                self.assertTrue(result_file.exists())
                self.assertFalse(backup.exists())
                backup.write_text('old', encoding='utf-8')
                outline['status'] = 'failed'
                input_file.write_text(json.dumps(outline), encoding='utf-8')
                failed = cleanup.run_pairs([(input_file, merged)], destination)
            self.assertEqual(failed['failed_versions'], 1)
            self.assertFalse(result_file.exists())
            self.assertFalse(backup.exists())
            record = json.loads(result_file.with_name('cleanup_run.json').read_text(encoding='utf-8'))
            self.assertFalse(record['valid_for_run'])


class ProseMacroTests(unittest.TestCase):
    def aliases(self, preamble):
        return cleanup.text_macro_definitions(preamble + r'\begin{document}Text.\end{document}')

    def test_named_method_and_xspace_without_empty_brace_artifacts(self):
        aliases = self.aliases(r'\newcommand{\tool}{ExpertAD\xspace}')
        self.assertEqual(aliases[r'\tool'], 'ExpertAD')
        self.assertEqual(cleanup.normalize_prose_macros(r'\tool{} reduces 20\%.', aliases), 'ExpertAD reduces 20%.')
        self.assertEqual(cleanup.normalize_prose_macros(r'\tool, \tool{}is useful.', aliases), 'ExpertAD, ExpertAD is useful.')
        constant = self.aliases(r'\def\prefix{Pre}')
        self.assertEqual(cleanup.normalize_prose_macros(r'\prefix{}fix', constant), 'Prefix')

    def test_style_wrappers_alias_chains_and_providecommand(self):
        aliases = self.aliases(r'\newcommand{\base}{\textsc{HemaHier}}'
                              r'\DeclareRobustCommand{\method}{\base\xspace}'
                              r'\providecommand{\base}{Other}')
        self.assertEqual(cleanup.normalize_prose_macros(r'\method{}works.', aliases), 'HemaHier works.')

    def test_unknown_parameterized_cyclic_and_conflicting_definitions_are_preserved(self):
        for definition in (r'\newcommand{\tool}[1]{Name #1}',
                           r'\newcommand{\tool}[1][x]{Name}',
                           r'\def\tool#1{#1}', r'\newcommand{\tool}{\unknown}',
                           r'\def\tool{\loop}\def\loop{\tool}',
                           r'\def\tool{First}\def\tool{Second}',
                           r'\newcommand{\tool}{$x$}',
                           r'{\def\tool{Local}}'):
            aliases = self.aliases(definition)
            self.assertNotIn(r'\tool', aliases)
            self.assertEqual(cleanup.normalize_prose_macros(r'\tool{} text.', aliases), r'\tool{} text.')

    def test_body_or_conditional_redefinition_disables_constant_expansion(self):
        source = r'\def\tool{First}\begin{document}\def\tool{Second}Text.\end{document}'
        self.assertNotIn(r'\tool', cleanup.text_macro_definitions(source))
        self.assertNotIn(r'\tool', self.aliases(r'\def\tool{First}\ifcustom\def\tool{Second}\fi'))

    def test_links_keep_address_and_href_label(self):
        self.assertEqual(cleanup.normalize_prose_macros(
            r'Code: \url{https://example.org/a\_b?q=\%20}.', {}),
            'Code: https://example.org/a_b?q=%20.')
        self.assertEqual(cleanup.normalize_prose_macros(
            r'\href{https://example.org}{our repository}', {}), 'our repository (https://example.org)')
        self.assertEqual(cleanup.normalize_prose_macros(
            r'\nolinkurl{https://example.org/$literal}', {}), 'https://example.org/$literal')
        self.assertEqual(cleanup.normalize_prose_macros(r'\url{incomplete', {}), r'\url{incomplete')

    def test_math_citations_paths_definitions_and_literal_code_stay_identical(self):
        aliases = self.aliases(r'\def\tool{Model}')
        for text in (r'$\tool+\text{cost \%}$', r'\begin{equation}\tool=1\end{equation}',
                     r'\cite{\tool$}', r'\includegraphics{\tool.png}',
                     r'\verb|\tool \url{a} \%|',
                     r'\begin{Verbatim}\tool \url{a} \%\end{Verbatim}',
                     r'\custom{\tool}'):
            self.assertEqual(cleanup.normalize_prose_macros(text, aliases), text)

    def test_definitions_do_not_leak_between_documents(self):
        result = ContextMathTests().transform_text(r'\def\tool{Model}\begin{document}\tool.\end{document}')
        self.assertTrue(any(n.get('content') == 'Model.' for n in result['nodes']))
        next_result = ContextMathTests().transform_text(r'\begin{document}\tool.\end{document}')
        self.assertTrue(any(n.get('content') == r'\tool.' for n in next_result['nodes']))

    def test_tree_and_formula_payload_are_unchanged(self):
        text = (r'\def\tool{Model}\begin{document}\tool has $x=1$ and 20\%.'
                r'\begin{equation}\tool=x\end{equation}\end{document}')
        result = ContextMathTests().transform_text(text)
        formula = next(n for n in result['nodes'] if n['kind'] == 'block_formula')
        self.assertIn(r'\tool=x', formula['content'])
        self.assertEqual(result['cleanup_status'], 'completed')
        self.assertTrue(all(n.get('source_segment_span', [0, len(text)])[1] <= len(text) for n in result['nodes']))


class PageHeaderTests(unittest.TestCase):
    def test_header_only_segment_produces_no_paragraph_or_sentence(self):
        source = (r'\begin{document}\authorrunning{A. Author et al.}'
                  r'\titlerunning{Short title}\end{document}')
        result = ContextMathTests().transform_text(source)
        self.assertEqual(result['total_leaves'], 0)
        self.assertFalse(any(n['kind'] == 'paragraph' for n in result['nodes']))

    def test_every_supported_signature_removes_arguments_and_keeps_body(self):
        for name, (optional, required) in cleanup.HEADER_SIGNATURES.items():
            with self.subTest(name=name):
                command = '\\' + name + ('[LE,RO]' if optional else '')
                command += '{Header {nested} $unclosed}' * required
                text = 'Before. ' + command + ' After.'
                self.assertEqual(cleanup.normalize_text(text), 'Before. After.')
                result = ContextMathTests().transform_text(r'\begin{document}' + text + r'\end{document}')
                content = ' '.join(n.get('content', '') for n in result['nodes'])
                self.assertIn('Before.', content)
                self.assertIn('After.', content)
                self.assertNotIn('Header', content)

    def test_header_in_caption_is_removed_but_figure_and_math_survive(self):
        source = (r'\begin{document}\begin{figure}\caption{Useful \titlerunning{Hidden} caption.}'
                  r'\end{figure}\[x=1\]\end{document}')
        result = ContextMathTests().transform_text(source)
        self.assertEqual(result['leaf_counts']['figure'], 1)
        self.assertEqual(result['leaf_counts']['block_formula'], 1)
        self.assertFalse(any('Hidden' in n.get('content', '') for n in result['nodes']))

    def test_math_verbatim_unknown_and_incomplete_commands_are_preserved(self):
        text = r'\verb|\titlerunning{Literal}| $\shorttitle{x}$ \unknownheader{Keep}'
        self.assertEqual(cleanup.normalize_text(text), text)
        for text in (r'\titlerunning', r'\titlerunning{missing', r'\markboth{Left only}'):
            self.assertIsNone(cleanup.header_command_end(text, 0))
        self.assertEqual(cleanup.normalize_text(r'\markboth{Left}{Right}{Important body.}'), 'Important body.')


if __name__ == '__main__':
    unittest.main()
