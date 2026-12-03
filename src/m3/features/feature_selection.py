"""Versioned model inputs for the E1–E7 feature experiments."""

import json

FEATURE_SET_METADATA = b'm3_feature_sets'
DEFAULT_FEATURE_SET = 'E6'
EPRINT_FEATURE_SET = 'E7'
EPRINT_ARXIV_ID_MATCH = 'eprint_arxiv_id_match'
IDENTIFIER_FEATURES = ('arxiv_id_match', 'doi_match_ref_arxiv', EPRINT_ARXIV_ID_MATCH)

EXPERIMENT_ONLY = frozenset({
    'title_token_jaccard', 'author_surname_jaccard', 'author_initials_overlap',
    'first_author_initials_match', 'author_count_ratio', 'author_initials_jaccard',
    'bib_arxiv_id_ambiguous', 'year_within_one', 'year_abs_diff_arxiv',
    'ref_year_conflict', 'bib_year_from_doi', 'ref_year_from_arxiv',
})

CORE_EXCLUSIONS = frozenset({
    'title_length_ratio', 'doi_match_ref_arxiv', 'year_signed_diff', 'key_title_hint_match',
})

TFIDF_COLUMN = 'title_tfidf_cosine'
RELATIVE_COLUMNS = (
    'title_similarity_rank', 'author_similarity_rank', 'title_score_gap_to_best_other',
    'author_score_gap_to_best_other', 'title_score_relative_mean', 'candidate_count',
)


def feature_sets(original):
    original = list(original)
    # Keep E1-E6 comparable with earlier feature exports. E7 adds the separate eprint score.
    baseline = [name for name in original if name != EPRINT_ARXIV_ID_MATCH]
    reduced = [name for name in baseline if name not in EXPERIMENT_ONLY]
    sets = {
        'E1': baseline,
        'E2': [name for name in reduced if name not in CORE_EXCLUSIONS],
        'E3': reduced,
        'E4': [*reduced, TFIDF_COLUMN],
        'E5': [*reduced, *RELATIVE_COLUMNS],
        'E6': [*reduced, TFIDF_COLUMN, *RELATIVE_COLUMNS],
    }
    if EPRINT_ARXIV_ID_MATCH in original:
        sets[EPRINT_FEATURE_SET] = [*sets['E6'], EPRINT_ARXIV_ID_MATCH]
    return sets


def parquet_feature_metadata(sets):
    # Công bố tập cột ngay trong schema Parquet để model đọc đúng phiên bản.
    return {FEATURE_SET_METADATA: json.dumps(sets).encode('utf-8')}
