"""Regression checks for V2 coverage, train-only TF-IDF and complete candidate groups."""

import math
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, skipIf

import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

try:
    from src.matching_model.common import feature_columns, load_feature_data
except ImportError:
    feature_columns = None
    load_feature_data = None
from .build_features import FEATURE_COLUMNS, FEATURE_SETS, normalize_feature_title
from .feature_analysis import analyze
from .feature_selection import parquet_feature_metadata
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
        self.assertEqual([len(names) for names in FEATURE_SETS.values()], [31,15,19,20,25,26])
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
