"""Regression checks for V2 coverage, train-only TF-IDF and complete candidate groups."""

import math
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, skipIf

import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

try:
    from src.m3.matching_model.common import feature_columns, load_feature_data
except ImportError:
    feature_columns = None
    load_feature_data = None
from .build_features import FEATURE_COLUMNS, FEATURE_SETS, compute_features, normalize_feature_title
from .feature_analysis import analyze
from .feature_selection import EPRINT_ARXIV_ID_MATCH, IDENTIFIER_FEATURES, parquet_feature_metadata
from .relative_features import add_relative_features, complete_entry_batches
from .tfidf_features import TitleTfidf


class FeatureV2Tests(TestCase):
    def test_tfidf_uses_train_vocabulary_and_returns_null_if_no_shared_vocabulary(self):
        scorer = TitleTfidf(
            ['Shared anchor words', 'shared anchor words', 'Quantum optical models'],
            normalize_feature_title,
        )
        self.assertEqual(scorer.document_count, 2)
        scores = scorer.score(
            ['shared anchor words', 'heldouttoken', 'shared', '', 'shared', 'shared heldouttoken'],
            ['shared anchor words', 'heldouttoken', 'quantum', 'shared', 'heldouttoken', 'shared'],
        )
        self.assertAlmostEqual(float(scores[0]), 1, places=6)
        self.assertTrue(math.isnan(scores[1]))
        self.assertEqual(scores[2], 0)
        self.assertTrue(math.isnan(scores[3]))
        self.assertTrue(math.isnan(scores[4]))
        self.assertAlmostEqual(float(scores[5]), 1, places=6)
        self.assertTrue(math.isnan(TitleTfidf([''], normalize_feature_title).score(['a'], ['a'])[0]))

    def test_relative_features_keep_ties_and_groups_across_batches(self):
        rows = [
            ('p1', 'a', 'r1', .95, .5), ('p1', 'a', 'r2', .35, .5),
            ('p1', 'a', 'r3', .25, None), ('p1', 'a', 'r4', .15, .2),
            ('p1', 'a', 'r5', .10, 0), ('p1', 'b', 'r1', .95, None),
            ('p1', 'b', 'r2', .94, .5), ('p2', 'a', 'r1', .3, .1),
        ]
        df = pd.DataFrame(rows, columns=['arxiv_id','citation_key','ref_arxiv_id',
                                         'title_char_trigram_dice','author_surname_containment'])
        batches = pa.Table.from_pandas(df, preserve_index=False).to_batches(max_chunksize=2)
        output = pd.concat([add_relative_features(table.to_pandas()) for table in complete_entry_batches(batches)],
                           ignore_index=True)
        self.assertEqual(output.candidate_count.tolist(), [5,5,5,5,5,2,2,1])
        self.assertEqual(output.title_similarity_rank.tolist(), [1,2,3,4,5,1,2,1])
        self.assertEqual(output.author_similarity_rank.iloc[:2].tolist(), [1,1])
        self.assertTrue(pd.isna(output.author_similarity_rank.iloc[2]))
        self.assertEqual(output.author_score_gap_to_best_other.iloc[:2].tolist(), [0,0])
        self.assertAlmostEqual(output.title_score_gap_to_best_other.iloc[0], 0.60)
        self.assertAlmostEqual(output.title_score_gap_to_best_other.iloc[5], 0.01)
        self.assertAlmostEqual(output.title_score_relative_mean.iloc[0], 0.59)
        self.assertTrue(pd.isna(output.title_score_gap_to_best_other.iloc[7]))
        self.assertTrue(pd.isna(output.author_score_gap_to_best_other.iloc[6]))
        self.assertEqual(output.title_score_relative_mean.iloc[7], 0)

    def test_relative_batches_reject_noncontiguous_groups(self):
        data = pa.table({'arxiv_id':['p','p','p'], 'citation_key':['a','b','a']})
        with self.assertRaisesRegex(ValueError, 'contiguous'):
            list(complete_entry_batches(data.to_batches(max_chunksize=1)))

    @skipIf(load_feature_data is None, "load_feature_data not yet merged into matching_model.common")
    def test_feature_set_projection_and_model_replay(self):
        self.assertEqual([len(names) for names in FEATURE_SETS.values()], [31, 15, 19, 20, 25, 26, 27])
        with TemporaryDirectory() as temp:
            run = Path(temp)
            (run / 'features').mkdir()
            (run / 'COMPLETE').touch()
            fields = {'arxiv_id':['p'],'citation_key':['a'],'ref_arxiv_id':['r'],'label':[1],
                      'partition':['valid'],'label_source':['manual']}
            fields.update({name: [0.5] for names in FEATURE_SETS.values() for name in names})
            table = pa.table(fields).replace_schema_metadata(parquet_feature_metadata(FEATURE_SETS))
            parquet_path = run / 'features' / 'valid_features.parquet'
            pq.write_table(table, parquet_path)
            self.assertEqual(feature_columns(load_feature_data(run, ('valid',))), FEATURE_COLUMNS)
            self.assertEqual(feature_columns(load_feature_data(parquet_path)), FEATURE_COLUMNS)
            for experiment, expected in FEATURE_SETS.items():
                self.assertEqual(feature_columns(load_feature_data(run, ('valid',), feature_set=experiment)),
                                 expected)
            original = FEATURE_SETS['E1']
            self.assertEqual(feature_columns(load_feature_data(run, ('valid',), required_features=original)),
                             original)

    def test_identifier_scores_preserve_source_conflict_and_missingness(self):
        row = {
            'arxiv_id': '2601.18191', 'citation_key': 'example', 'ref_arxiv_id': 'gr-qc/0001046',
            'bib_eprint': 'GR-QC/0001046v2', 'bib_archiveprefix': ' arXiv ',
            'bib_doi': '10.48550/arXiv.gr-qc/0210101',
        }
        features = compute_features(row, 'ref_arxiv_id')
        self.assertIsNone(features['arxiv_id_match'])
        self.assertEqual(features['bib_arxiv_id_ambiguous'], 1)
        self.assertEqual(features['doi_match_ref_arxiv'], 0)
        self.assertEqual(features[EPRINT_ARXIV_ID_MATCH], 1)

        row['ref_arxiv_id'] = 'gr-qc/0210101v3'
        features = compute_features(row, 'ref_arxiv_id')
        self.assertEqual(features['doi_match_ref_arxiv'], 1)
        self.assertEqual(features[EPRINT_ARXIV_ID_MATCH], 0)

        row['ref_arxiv_id'] = '2405.06351'
        row['bib_doi'] = None
        for eprint, archive, expected in (
            ('2405.06351v2', 'arxiv', 1),
            ('arXiv:2405.06351', None, 1),
            ('2405.06351', 'HAL', None),
            ('2405.06351', None, None),
            ('invalid', 'arXiv', None),
            (None, 'arXiv', None),
        ):
            with self.subTest(eprint=eprint, archive=archive):
                features = compute_features({**row, 'bib_eprint': eprint, 'bib_archiveprefix': archive},
                                            'ref_arxiv_id')
                self.assertEqual(features[EPRINT_ARXIV_ID_MATCH], expected)
                self.assertEqual(features['arxiv_id_match'], expected)
                self.assertIsNone(features['doi_match_ref_arxiv'])
        row['ref_arxiv_id'] = 'bad-candidate'
        self.assertIsNone(compute_features(row, 'ref_arxiv_id')[EPRINT_ARXIV_ID_MATCH])

    def test_identifier_analysis_counts_coverage_and_pairwise_support(self):
        combined, doi, eprint = IDENTIFIER_FEATURES
        data = pd.DataFrame({
            combined: [1, 0, 1, None], doi: [0, 1, None, None], eprint: [1, 0, None, 0],
            'label': [1, 0, 1, 0], 'label_source': ['manual'] * 4,
        })
        with TemporaryDirectory() as temp:
            analyze(data, temp)
            coverage = pd.read_csv(Path(temp) / 'identifier_coverage.csv')
            row = coverage.loc[coverage.label_source.eq('manual') & coverage.feature.eq(eprint)].iloc[0]
            self.assertEqual(row.coverage, 0.75)
            self.assertEqual(row.n_null, 1)
            self.assertEqual(row.n_zero, 2)
            correlations = pd.read_csv(Path(temp) / 'identifier_spearman.csv')
            pair = correlations.loc[correlations.label_source.eq('manual') &
                                    correlations.feature_a.eq(combined) & correlations.feature_b.eq(eprint)].iloc[0]
            self.assertEqual(pair.pairs_with_both, 2)
            self.assertEqual(pair.pairs_only_a, 1)
            self.assertEqual(pair.pairs_only_b, 1)
            self.assertAlmostEqual(pair.spearman, 1)
            automatic = correlations.loc[correlations.label_source.eq('automatic'), 'spearman']
            self.assertTrue(automatic.isna().all())

    def test_coverage_adjustment_keeps_support_visible(self):
        data = pd.DataFrame({'title_similarity_rank': [1.0, None, 3.0, None],
                             'label': [1, 1, 0, 0], 'label_source': ['manual']*4})
        with TemporaryDirectory() as temp:
            row = analyze(data, temp).iloc[0]
            self.assertEqual(row.auc, 1.0)
            self.assertEqual(row.coverage, 0.5)
            self.assertEqual(row.coverage_adjusted_auc, 0.75)
            self.assertEqual(row.positive_coverage, 0.5)
            self.assertTrue((Path(temp) / 'auc_coverage_manual.png').is_file())
