import importlib.util
from pathlib import Path
import tempfile
import unittest
import json
from collections import Counter

spec = importlib.util.spec_from_file_location('cleaning', Path(__file__).with_name('cleaning.py'))
c = importlib.util.module_from_spec(spec)
spec.loader.exec_module(c)


class CleaningTests(unittest.TestCase):
    def test_title_quote_wrappers_and_bibliography_comma(self):
        expected = 'Spark-TTS: An efficient model'
        for value in ("``Spark-TTS: An efficient model,''", '“Spark-TTS: An efficient model,”',
                      '«Spark-TTS: An efficient model,»', '"Spark-TTS: An efficient model,".'):
            self.assertEqual(c.clean_bib_title(value), expected)
        self.assertIsNone(c.clean_bib_title(None))
        self.assertIsNone(c.clean_bib_title("``''"))

    def test_titles_keep_meaningful_punctuation_and_interior_quotes(self):
        for value in ('Is it possible?', 'Why this matters!', 'A method for the U.S.',
                      "A ``quoted'' word in a title", 'Incomplete ``quotation', 'O\'Reilly: A study'):
            self.assertEqual(c.clean_bib_title(value), value)
        self.assertEqual(c.clean_bib_title('“Is this possible?”'), 'Is this possible?')
        self.assertEqual(c.clean_bib_title('“A study of the U.S.”'), 'A study of the U.S.')
        separated = "``First,'' and ``Second,''"
        self.assertEqual(c.clean_bib_title(separated), separated)

    def test_title_suffix_only_removed_with_matching_metadata(self):
        value = "``Tool: An inference toolbox,'' https://example.org/tool, 2023"
        self.assertEqual(c.clean_bib_title(value, url='https://example.org/tool', year='2023'), 'Tool: An inference toolbox')
        self.assertEqual(c.clean_bib_title(value, url='https://different.org', year='2023'), value)
        self.assertEqual(c.clean_bib_title(value, url='https://example.org/tool', year='2024'), value)
        self.assertTrue(c.bib_title_findings('Incomplete ``title'))

    def test_author_quote_noise_and_standalone_etal_without_guessing_names(self):
        self.assertEqual(c.authors('First Author and Second Author, ``', bib=True), ['First Author', 'Second Author'])
        self.assertEqual(c.authors('First Author and others', bib=True), ['First Author'])
        self.assertEqual(c.authors('First Author and et al.', bib=True), ['First Author'])
        self.assertEqual(c.authors('Doe, Jane and Smith, John', bib=True), ['Doe, Jane', 'Smith, John'])
        self.assertEqual(c.bibtext("``Journal name,''"), "``Journal name,''")

    def test_identifiers(self):
        self.assertEqual(c.arxiv_id('https://arxiv.org/abs/2608.9007v2'), '2608.09007')
        self.assertEqual(c.arxiv_id('2609-12844'), '2609.12844')
        self.assertEqual(c.arxiv_id('hep-th/9901001v3'), 'hep-th/9901001')
        self.assertIsNone(c.arxiv_id('2613.12345'))
        self.assertIsNone(c.arxiv_id(None))

    def test_bibtex_nested_fields_and_duplicates_retained(self):
        source = '''@article{key, title={A {Nested} title, with comma},
                    author={Doe, Jane and {Research and Development}}, year=2024}
                    @misc{key, title="Different title"}'''
        entries = list(c.parse_bib(source))
        self.assertEqual(len(entries), 2)
        self.assertTrue(all(error is None for _, error in entries))
        self.assertEqual(entries[0][0]['title'], 'A {Nested} title, with comma')
        self.assertEqual(c.authors(entries[0][0]['author'], bib=True),
                         ['Doe, Jane', 'Research and Development'])

    def test_unsupported_macro_is_explicit_failure(self):
        entries = list(c.parse_bib('@misc{k,title=unknownmacro}'))
        self.assertIn('unresolved', entries[0][1])
        self.assertIn('unresolved', list(c.parse_bib('@misc{k,title={one} # {two}}'))[0][1])
        self.assertIsNotNone(list(c.parse_bib('@misc{k,title={unterminated}'))[0][1])
        recovered = list(c.parse_bib('@misc{bad,title={unterminated}\n@misc{good,title={Valid}}'))
        self.assertIsNotNone(recovered[0][1])
        self.assertEqual(recovered[1][0]['ID'], 'good')
        self.assertIsNone(recovered[1][1])

    def test_conflicting_duplicate_never_arbitrarily_selected(self):
        p = c.Pipeline.__new__(c.Pipeline)
        issues = []
        p.issue = lambda *args: issues.append(args)
        self.assertIsNone(p.merge([{'title': 'A'}, {'title': 'B'}], 'k', '2609.12844', 'conflict'))
        self.assertEqual(len(issues), 1)
        self.assertEqual(p.merge([{'title': None}, {'title': 'A'}], 'k', '2609.12844', 'conflict'),
                         {'title': 'A'})

    def test_parquet_null_contract_and_empty_output(self):
        with tempfile.TemporaryDirectory() as folder:
            options = {'batch_rows': 2, 'shard_rows': 2, 'compression': 'zstd'}
            sink = c.Sink(Path(folder), 'references', options)
            sink.close()
            table = c.pq.read_table(Path(folder) / 'references_clean.parquet')
            self.assertEqual(table.num_rows, 0)
            self.assertFalse(table.schema.field('ref_arxiv_id').nullable)

    def test_fulltext_foreign_keys_are_scoped_to_publication(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / 'source'
            source.mkdir()
            elements = [
                {'arxiv_id': '2609.12844', 'element_id': 'root', 'kind': 'document', 'content': 'root'},
                {'arxiv_id': '2609.12845', 'element_id': 'foreign', 'kind': 'sentence', 'content': 'text'}]
            edges = [{'arxiv_id': '2609.12844', 'version': 1, 'element_id': 'foreign', 'parent_id': 'root'}]
            for name, rows in [('elements', elements), ('hierarchy', edges)]:
                (source / (name + '.jsonl')).write_text('\n'.join(json.dumps(r) for r in rows))
            p = c.Pipeline.__new__(c.Pipeline)
            p.paths, p.out = {'fulltext_source': source}, root / 'output'
            p.out.mkdir()
            p.opts = {'export_fulltext': True, 'batch_rows': 2, 'shard_rows': 2, 'compression': 'zstd'}
            p.owners = dict.fromkeys(['2609.12844', '2609.12845'])
            p.sinks, p.counts, p.coverage = {}, Counter(), {}
            try:
                with self.assertRaisesRegex(ValueError, 'orphan'):
                    p.fulltext()
            finally:
                for sink in p.sinks.values(): sink.close()
            self.assertFalse((p.out / '_validation.sqlite').exists())

    def test_bibtex_supports_current_m2_and_legacy_cite_map(self):
        from collections import defaultdict
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            ref_root = root / 'reference_output'
            with_ref = ref_root / 'papers_with_ref' / '2609-12844'
            without_ref = ref_root / 'papers_without_ref' / 'no_bib' / '2609-12845'
            legacy_dir = ref_root / 'papers_with_ref' / '2609-12846'
            for d in (with_ref, without_ref, legacy_dir):
                d.mkdir(parents=True)

            (with_ref / 'cite_map.json').write_text(
                json.dumps({'2609.12844': {'old_k': 'new_k'}}), encoding='utf-8'
            )
            (with_ref / 'references.bib').write_text(
                '@inproceedings{new_k,\n  title = {A Paper},\n  author = {Doe, Jane},\n'
                '  booktitle = {ICML},\n  year = {2024},\n  eprint = {gr-qc/0001046v1},\n'
                '  archiveprefix = {arXiv}\n}\n',
                encoding='utf-8',
            )
            (without_ref / 'cite_map.json').write_text(json.dumps({}), encoding='utf-8')
            (without_ref / 'references.bib').write_text('', encoding='utf-8')

            (legacy_dir / 'cite_map.json').write_text(
                json.dumps({'publication_key': '2609-12846', 'total_refs': 1, 'bib_file': 'references.bib', 'cite_map': {}}),
                encoding='utf-8',
            )
            (legacy_dir / 'references.bib').write_text(
                '@article{leg_k,\n  title = {Legacy Paper},\n  author = {Smith, John},\n  journal = {JMLR},\n  year = {2023}\n}\n',
                encoding='utf-8',
            )

            p = c.Pipeline.__new__(c.Pipeline)
            p.paths = {'bibtex_source': ref_root}
            p.out = root / 'output'
            p.out.mkdir()
            p.opts = {'batch_rows': 10, 'shard_rows': 10, 'compression': 'zstd', 'issue_examples_per_code': 5}
            p.owners = {'2609.12844': 'A', '2609.12845': 'A', '2609.12846': 'A'}
            p.coverage = {
                aid: {'arxiv_id': aid, 'bibtex_clean': 0, 'bibtex_status': 'missing'}
                for aid in p.owners
            }
            p.sinks = {'bibtex': c.Sink(p.out, 'bibtex', p.opts)}
            p.counts, p.issues, p.examples = Counter(), Counter(), defaultdict(list)
            p.rejects = (p.out / 'quarantine.jsonl').open('w', encoding='utf-8')
            try:
                p.bibtex()
            finally:
                p.sinks['bibtex'].close()
                p.rejects.close()

            tbl = c.pq.read_table(p.out / 'bibtex_clean.parquet')
            rows = sorted(tbl.to_pylist(), key=lambda r: r['arxiv_id'])
            self.assertEqual(len(rows), 2)
            self.assertEqual(rows[0]['arxiv_id'], '2609.12844')
            self.assertEqual(rows[0]['citation_key'], 'new_k')
            self.assertEqual(rows[0]['journal'], 'ICML')
            self.assertEqual(rows[0]['eprint'], 'gr-qc/0001046v1')
            self.assertEqual(rows[0]['archiveprefix'], 'arXiv')
            self.assertTrue(tbl.schema.field('eprint').nullable)
            self.assertTrue(tbl.schema.field('archiveprefix').nullable)
            self.assertEqual(rows[1]['arxiv_id'], '2609.12846')
            self.assertEqual(rows[1]['citation_key'], 'leg_k')
            self.assertIsNone(rows[1]['eprint'])
            self.assertIsNone(rows[1]['archiveprefix'])
            self.assertEqual(p.coverage['2609.12844']['bibtex_status'], 'provisional')
            self.assertEqual(p.coverage['2609.12845']['bibtex_status'], 'empty')
            self.assertEqual(p.coverage['2609.12846']['bibtex_status'], 'provisional')
            self.assertEqual(p.issues['citation_alias_requires_m2_review'], 1)


if __name__ == '__main__':
    unittest.main()
