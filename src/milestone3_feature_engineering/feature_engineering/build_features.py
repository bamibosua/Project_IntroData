"""Build numeric matching features for each candidate pair."""

import argparse
from functools import lru_cache
from pathlib import Path
import re
import sys
from tempfile import NamedTemporaryFile
from unicodedata import lookup

import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

# Cho phép chạy trực tiếp như candidate_generation.py và dùng lại bộ chuẩn hóa.
if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from src.m3_labeling.common import (
    extract_arxiv_ids,
    extract_author_surnames,
    extract_ref_year,
    normalize_arxiv_id,
    normalize_title,
    strip_diacritics,
)
from src.m3_paths import DEFAULT_PATHS, FEATURES_DIR, SPLITS_PATH
from src.reference_pipeline.processing.reference_normalizer import normalize_doi
from src.milestone3_feature_engineering.feature_engineering.feature_selection import (
    DEFAULT_FEATURE_SET, EPRINT_ARXIV_ID_MATCH, TFIDF_COLUMN, RELATIVE_COLUMNS,
    feature_sets, parquet_feature_metadata,
)
from src.milestone3_feature_engineering.feature_engineering.relative_features import (
    add_relative_features, complete_entry_batches,
)
from src.milestone3_feature_engineering.feature_engineering.tfidf_features import TitleTfidf


FEATURE_PATH = FEATURES_DIR / 'features.parquet'
BATCH_SIZE = 32_768
KEYS = ('arxiv_id', 'citation_key', 'ref_arxiv_id')
METADATA = (
    'bib_title', 'ref_title', 'bib_authors', 'ref_authors',
    'bib_year', 'ref_submission_date', 'bib_doi',
    'bib_url', 'bib_journal', 'bib_eprint', 'bib_archiveprefix',
)
SURNAME_PARTICLES = frozenset({
    'al', 'bin', 'da', 'de', 'del', 'della', 'den', 'der', 'di', 'dos', 'du', 'la',
    'le', 'van', 'von',
})
NAME_SUFFIXES = frozenset({'jr', 'sr', 'ii', 'iii', 'iv'})
ARXIV_DOI_PREFIX = '10.48550/arxiv.'
AUTHOR_LIST_TAIL = re.compile(
    r"(?:[,\s]|\\?~)+(?:et(?:\s|\\?~)+al|(?:and(?:\s|\\?~)+)?others)\.?$", re.IGNORECASE,
)
CITATION_KEY_HINT = re.compile(
    r"(?:ref[-_])?([^\W\d_]{2,})[-_:]?((?:19|20)\d{2})[-_:]?([^\W\d_][\w-]*)?",
    re.IGNORECASE,
)
TITLE_LATEX_COMMAND = re.compile(r'\\([a-zA-Z]+)')
TITLE_WORD = re.compile(r'[^\W_]+')
GREEK_TITLE_LETTERS = {
    name: lookup(f'GREEK SMALL LETTER {name.upper().replace("LAMBDA", "LAMDA")}')
    for name in (
        'alpha', 'beta', 'gamma', 'delta', 'epsilon', 'zeta', 'eta', 'theta',
        'iota', 'kappa', 'lambda', 'mu', 'nu', 'xi', 'omicron', 'pi', 'rho',
        'sigma', 'tau', 'upsilon', 'phi', 'chi', 'psi', 'omega',
    )
}

# Keep the schema and the model's feature list in sync for both entry points.
FEATURE_FIELDS = {
    'title': (
        pa.field('title_exact', pa.uint8()),
        pa.field('title_token_jaccard', pa.float32()),
        pa.field('title_token_containment', pa.float32()),
        pa.field('title_char_trigram_dice', pa.float32()),
        pa.field('title_length_ratio', pa.float32()),
        pa.field('title_word_bigram_jaccard', pa.float32()),
    ),
    'authors': (
        pa.field('author_surname_jaccard', pa.float32()),
        pa.field('author_surname_containment', pa.float32()),
        pa.field('first_author_match', pa.uint8()),
        pa.field('author_initials_overlap', pa.float32()),
        pa.field('first_author_initials_match', pa.uint8()),
        pa.field('author_surname_order_overlap', pa.float32()),
        pa.field('author_count_ratio', pa.float32()),
        pa.field('author_initials_jaccard', pa.float32()),
    ),
    'identifiers': (
        pa.field('arxiv_id_match', pa.uint8()),
        pa.field('doi_match_ref_arxiv', pa.uint8()),
        pa.field(EPRINT_ARXIV_ID_MATCH, pa.uint8()),
        pa.field('bib_arxiv_id_ambiguous', pa.uint8(), nullable=False),
    ),
    'year': (
        pa.field('year_abs_diff', pa.int16()),
        pa.field('year_signed_diff', pa.int16()),
        pa.field('year_within_one', pa.uint8()),
        pa.field('year_abs_diff_arxiv', pa.int16()),
        pa.field('ref_year_conflict', pa.uint8()),
        pa.field('bib_year_from_doi', pa.uint8(), nullable=False),
        pa.field('ref_year_from_arxiv', pa.uint8(), nullable=False),
    ),
    'citation_key': (
        pa.field('key_author_match', pa.uint8()),
        pa.field('key_title_hint_match', pa.uint8()),
        pa.field('key_year_abs_diff', pa.int16()),
    ),
    'availability': (
        pa.field('title_available', pa.uint8(), nullable=False),
        pa.field('authors_available', pa.uint8(), nullable=False),
        pa.field('years_available', pa.uint8(), nullable=False),
        pa.field('arxiv_id_available', pa.uint8(), nullable=False),
    ),
}
ORIGINAL_FEATURE_COLUMNS = [field.name for fields in FEATURE_FIELDS.values() for field in fields]
FEATURE_SETS = feature_sets(ORIGINAL_FEATURE_COLUMNS)
FEATURE_COLUMNS = FEATURE_SETS[DEFAULT_FEATURE_SET]
ALL_FEATURE_COLUMNS = [*ORIGINAL_FEATURE_COLUMNS, TFIDF_COLUMN, *RELATIVE_COLUMNS]
GROUPS = {
    group: [field.name for field in fields if field.name in FEATURE_COLUMNS]
    for group, fields in FEATURE_FIELDS.items()
}
GROUPS['title'].append(TFIDF_COLUMN)
GROUPS['candidate_relative'] = list(RELATIVE_COLUMNS)

PAIR_FEATURE_SCHEMA = pa.schema([
    *(pa.field(key, pa.string(), nullable=False) for key in KEYS),
    *(field for fields in FEATURE_FIELDS.values() for field in fields),
    pa.field('bib_cited_arxiv_id', pa.string()),
    pa.field('bib_doi_arxiv_year', pa.int16()),
])
FEATURE_SCHEMA = pa.schema([
    *PAIR_FEATURE_SCHEMA,
    pa.field(TFIDF_COLUMN, pa.float32()),
    pa.field('title_similarity_rank', pa.int32()),
    pa.field('author_similarity_rank', pa.int32()),
    pa.field('title_score_gap_to_best_other', pa.float32()),
    pa.field('author_score_gap_to_best_other', pa.float32()),
    pa.field('title_score_relative_mean', pa.float32()),
    pa.field('candidate_count', pa.int32(), nullable=False),
], metadata=parquet_feature_metadata(FEATURE_SETS))


def normalize_feature_title(text):
    if not isinstance(text, str):
        return ''
    # Preserve letters in scientific titles, including LaTeX spellings of Greek letters.
    text = TITLE_LATEX_COMMAND.sub(
        lambda match: GREEK_TITLE_LETTERS.get(match[1].lower(), ' '), text,
    )
    return ' '.join(TITLE_WORD.findall(strip_diacritics(text).casefold()))


@lru_cache(maxsize=65_536)
def prepare_title(text):
    title = normalize_feature_title(text)
    words = title.split()
    return title, frozenset(words), frozenset(zip(words, words[1:]))


@lru_cache(maxsize=16_384)
def title_trigrams(title):
    return frozenset(title[i:i + 3] for i in range(len(title) - 2))


def title_shape_scores(left, right):
    if not left or not right:
        return None, None

    # Character overlap tolerates typos. Length ratio detects shortened titles.
    length_ratio = min(len(left), len(right)) / max(len(left), len(right))
    left_trigrams, right_trigrams = title_trigrams(left), title_trigrams(right)
    dice = None
    if left_trigrams and right_trigrams:
        dice = 2 * len(left_trigrams & right_trigrams) / (len(left_trigrams) + len(right_trigrams))
    return dice, length_ratio


@lru_cache(maxsize=65_536)
def prepare_authors(authors):
    surnames, first_author = extract_author_surnames(authors)
    return frozenset(surnames), first_author


@lru_cache(maxsize=65_536)
def prepare_ref_year(date, ref_id):
    # Keep both sources so year disagreement can be measured before falling back.
    return extract_ref_year(date, None), extract_ref_year(None, normalize_arxiv_id(ref_id))


def parse_author_name(name):
    if not isinstance(name, str) or not name.strip():
        return None
    name = name.strip()
    if name.rstrip('.').casefold() in {'others', 'et al'}:
        return None
    # [THÊM] Xử lý cả "Họ, Tên" lẫn "Tên Họ", gồm initials như J.-P.
    if ',' in name:
        family, _, given = name.partition(',')
        given = given.rsplit(',', 1)[-1]
    else:
        parts = name.split()
        if len(parts) > 1 and parts[-1].rstrip('.').lower() in NAME_SUFFIXES:
            parts.pop()
        family_start = len(parts) - 1
        while family_start > 1 and parts[family_start - 1].lower() in SURNAME_PARTICLES:
            family_start -= 1
        family = ' '.join(parts[family_start:])
        given = ' '.join(parts[:family_start])

    family_key = ''.join(normalize_title(family).split())
    given_names = tuple(normalize_title(given).split())
    if not family_key or not given_names:
        return None
    return family_key, given_names


@lru_cache(maxsize=32_768)
def named_authors(authors):
    names = []
    for name in authors:
        if not isinstance(name, str):
            continue
        # Remove list markers before computing any author similarity.
        name = AUTHOR_LIST_TAIL.sub('', name.strip())
        normalized = normalize_title(name)
        if normalized and normalized not in {'et al', 'others', 'and others'}:
            names.append(name)
    return tuple(names)


@lru_cache(maxsize=32_768)
def ordered_author_surnames(authors):
    return tuple(surname for name in authors if (surname := prepare_authors((name,))[1]))


def author_list_scores(left_authors, right_authors):
    left = ordered_author_surnames(left_authors)
    right = ordered_author_surnames(right_authors)
    comparable = min(len(left), len(right))
    if not comparable:
        return None, None
    order_overlap = sum(a == b for a, b in zip(left, right)) / comparable if comparable >= 2 else None
    return order_overlap, comparable / max(len(left), len(right))


@lru_cache(maxsize=65_536)
def prepare_author_names(authors):
    first = parse_author_name(authors[0]) if authors else None
    by_family = {}
    for author in authors:
        parsed = parse_author_name(author)
        if parsed is not None:
            family, given = parsed
            by_family.setdefault(family, set()).add(given)
    return by_family, first


def given_names_match(left, right):
    # [THÊM] So chữ cái đầu khi một bên viết tắt. Cho phép thiếu tên đệm.
    return all(
        a == b or (a[0] == b[0] and (len(a) == 1 or len(b) == 1))
        for a, b in zip(left, right)
    )


def author_initial_scores(left_authors, right_authors):
    left, left_first = prepare_author_names(left_authors)
    right, right_first = prepare_author_names(right_authors)
    if not left or not right:
        return None, None, None

    # Một họ được tính tối đa một lần, kể cả khi nhiều tác giả có cùng họ.
    shared = sum(
        any(given_names_match(a, b) for a in left[family] for b in right[family])
        for family in left.keys() & right.keys()
    )
    first_match = None
    if left_first is not None and right_first is not None:
        left_family, left_given = left_first
        right_family, right_given = right_first
        first_match = int(left_family == right_family and given_names_match(left_given, right_given))
    jaccard = shared / (len(left) + len(right) - shared)
    return shared / min(len(left), len(right)), first_match, jaccard


@lru_cache(maxsize=65_536)
def arxiv_id_from_eprint(eprint, archiveprefix):
    archive = (archiveprefix or '').strip().casefold()
    if archive == 'arxiv':
        return normalize_arxiv_id(eprint)
    if not archive:
        # Without archiveprefix, require an explicit arXiv identifier inside eprint.
        identifier = normalize_arxiv_id(eprint)
        if identifier is not None and identifier in extract_arxiv_ids(eprint):
            return identifier
    return None


@lru_cache(maxsize=65_536)
def cited_arxiv_id(key, doi, url, journal, title, eprint, archiveprefix):
    # [THÊM] Chỉ lấy ID từ metadata BibTeX. Nếu có nhiều ID khác nhau thì để null.
    ids = {
        aid
        for text in (doi, url, journal, title, eprint)
        for aid in extract_arxiv_ids(text)
    }
    doi_id = arxiv_id_from_doi(doi)
    if doi_id is not None:
        ids.add(doi_id)
    eprint_id = arxiv_id_from_eprint(eprint, archiveprefix)
    if eprint_id is not None:
        ids.add(eprint_id)
    if not ids:
        # A key that resembles an ID is weaker than a DOI or an explicit metadata ID.
        ids.update(extract_arxiv_ids(key))
        if key_id := normalize_arxiv_id(key):
            ids.add(key_id)
    return (next(iter(ids)) if len(ids) == 1 else None), int(len(ids) > 1)


@lru_cache(maxsize=65_536)
def arxiv_id_from_doi(doi):
    # The arXiv DOI namespace encodes the preprint ID after its prefix.
    return normalize_arxiv_id(doi) if doi.startswith(ARXIV_DOI_PREFIX) else None


def set_scores(left, right):
    if not left or not right:
        return None, None
    overlap = len(left & right)
    return (
        overlap / (len(left) + len(right) - overlap),
        overlap / min(len(left), len(right)),
    )


@lru_cache(maxsize=65_536)
def key_hints(key):
    # Only structured authorYYYYkeyword keys provide usable metadata hints.
    match = CITATION_KEY_HINT.fullmatch(key)
    if match is None:
        return None, None, None
    family, year, keyword = match.groups()
    return normalize_title(family).replace(' ', ''), int(year), normalize_feature_title(keyword)


# tạo feature cho datamodel
def compute_features(row, ref_column):
    ref_id = row[ref_column]
    bib_title, bib_tokens, bib_bigrams = prepare_title(row.get('bib_title'))
    ref_title, ref_tokens, ref_bigrams = prepare_title(row.get('ref_title'))
    bib_author_names = named_authors(tuple(row.get('bib_authors') or ()))
    ref_author_names = named_authors(tuple(row.get('ref_authors') or ()))
    bib_authors, bib_first = prepare_authors(bib_author_names)
    ref_authors, ref_first = prepare_authors(ref_author_names)
    initials_overlap, first_initials_match, initials_jaccard = author_initial_scores(bib_author_names, ref_author_names)
    surname_order_overlap, author_count_ratio = author_list_scores(bib_author_names, ref_author_names)

    bib_doi = normalize_doi(row.get('bib_doi'))
    doi_arxiv_id = arxiv_id_from_doi(bib_doi)
    eprint, archiveprefix = row.get('bib_eprint'), row.get('bib_archiveprefix')
    eprint_arxiv_id = arxiv_id_from_eprint(eprint, archiveprefix)
    bib_cited_id, bib_id_ambiguous = cited_arxiv_id(
        row['citation_key'], bib_doi, row.get('bib_url'), row.get('bib_journal'),
        row.get('bib_title'), eprint, archiveprefix,
    )
    candidate_id = normalize_arxiv_id(ref_id) if bib_cited_id or doi_arxiv_id or eprint_arxiv_id else None
    arxiv_id_available = bib_cited_id is not None and candidate_id is not None

    doi_year = extract_ref_year(None, doi_arxiv_id)
    bib_year = row.get('bib_year')
    year_from_doi = bib_year is None and doi_year is not None
    if year_from_doi:
        bib_year = doi_year
    ref_date_year, ref_id_year = prepare_ref_year(row.get('ref_submission_date'), ref_id)
    ref_year = ref_date_year if ref_date_year is not None else ref_id_year
    year_from_id = ref_date_year is None and ref_id_year is not None
    year_diff = bib_year - ref_year if bib_year is not None and ref_year is not None else None
    key_author, key_year, key_title = key_hints(row['citation_key'])

    title_available = bool(bib_title and ref_title)
    authors_available = bool(bib_authors and ref_authors)
    title_jaccard, title_containment = set_scores(bib_tokens, ref_tokens)
    bigram_jaccard, _ = set_scores(bib_bigrams, ref_bigrams)
    title_trigram_dice, title_length_ratio = title_shape_scores(bib_title, ref_title)
    surname_jaccard, surname_containment = set_scores(bib_authors, ref_authors)

    # Để null khi thiếu bằng chứng. Điểm 0 có nghĩa là đã so sánh và không trùng.
    return {
        'arxiv_id': row['arxiv_id'],
        'citation_key': row['citation_key'],
        'ref_arxiv_id': ref_id,
        # title_exact: 1 nếu tiêu đề trùng hệt, 0 nếu khác, null nếu thiếu tiêu đề.
        'title_exact': int(bib_title == ref_title) if title_available else None,
        # Jaccard is 1 for identical token sets, independent of word order.
        'title_token_jaccard': title_jaccard,
        'title_token_containment': title_containment,
        'title_char_trigram_dice': title_trigram_dice,
        'title_length_ratio': title_length_ratio,
        'title_word_bigram_jaccard': bigram_jaccard,
        'author_surname_jaccard': surname_jaccard,
        'author_surname_containment': surname_containment,
        'first_author_match': int(bib_first == ref_first) if bib_first and ref_first else None,
        'author_initials_overlap': initials_overlap,
        'first_author_initials_match': first_initials_match,
        'author_surname_order_overlap': surname_order_overlap,
        'author_count_ratio': author_count_ratio,
        'author_initials_jaccard': initials_jaccard,
        'bib_cited_arxiv_id': bib_cited_id,
        'bib_arxiv_id_ambiguous': bib_id_ambiguous,
        'arxiv_id_match': int(bib_cited_id == candidate_id) if arxiv_id_available else None,
        'arxiv_id_available': int(arxiv_id_available),
        'bib_doi_arxiv_year': doi_year,
        'bib_year_from_doi': int(year_from_doi),
        'year_abs_diff': abs(year_diff) if year_diff is not None else None,
        'year_signed_diff': year_diff,
        'year_within_one': int(abs(year_diff) <= 1) if year_diff is not None else None,
        'year_abs_diff_arxiv': abs(bib_year - ref_id_year) if bib_year is not None and ref_id_year is not None else None,
        'ref_year_conflict': int(ref_date_year != ref_id_year) if ref_date_year is not None and ref_id_year is not None else None,
        'ref_year_from_arxiv': int(year_from_id),
        'key_author_match': int(key_author == ref_first) if key_author and ref_first else None,
        'key_title_hint_match': int(f' {key_title} ' in f' {ref_title} ') if key_title and ref_title else None,
        'key_year_abs_diff': abs(key_year - ref_year) if key_year is not None and ref_year is not None else None,
        # Compare the ID from the DOI specifically, including when the URL disagrees.
        'doi_match_ref_arxiv': (
            int(doi_arxiv_id == candidate_id) if doi_arxiv_id and candidate_id else None
        ),
        # [THÊM] So ID từ eprint riêng, kể cả khi DOI hoặc URL khác ID.
        EPRINT_ARXIV_ID_MATCH: (
            int(eprint_arxiv_id == candidate_id) if eprint_arxiv_id and candidate_id else None
        ),
        'title_available': int(title_available),
        'authors_available': int(authors_available),
        'years_available': int(year_diff is not None),
    }


def feature_frame(batch, tfidf=None):
    """Build features for a batch containing whole entries."""
    if not isinstance(batch, (pa.RecordBatch, pa.Table)):
        batch = pa.RecordBatch.from_pandas(batch, preserve_index=False)
    rows = batch.to_pylist()
    columns = batch.schema.names
    ref_column = 'reference_arxiv_id' if 'reference_arxiv_id' in columns else 'ref_arxiv_id'
    frame = pa.Table.from_pylist(
        [compute_features(row, ref_column) for row in rows], schema=PAIR_FEATURE_SCHEMA,
    ).to_pandas()
    # [THÊM] Dùng cùng chuẩn hóa tiêu đề cho điểm lexical và TF-IDF.
    frame[TFIDF_COLUMN] = (
        tfidf.score([prepare_title(row.get('bib_title'))[0] for row in rows],
                    [prepare_title(row.get('ref_title'))[0] for row in rows])
        if tfidf is not None else None
    )
    return add_relative_features(frame)


def feature_table(batch, tfidf=None):
    return pa.Table.from_pandas(feature_frame(batch, tfidf), schema=FEATURE_SCHEMA, preserve_index=False)


def fit_candidate_tfidf(pairs, train_publications):
    # Standalone command reads only the train titles in the existing candidate file.
    titles = [name for name in ('bib_title', 'ref_title') if name in pairs.schema_arrow.names]
    if not titles:
        return TitleTfidf((), normalize_feature_title)
    train_ids = pa.array(sorted(train_publications), type=pa.string())

    def documents():
        for batch in pairs.iter_batches(columns=['arxiv_id', *titles], batch_size=BATCH_SIZE):
            selected = batch.filter(pc.is_in(batch.column('arxiv_id'), value_set=train_ids))
            for key in titles:
                yield from pc.unique(selected.column(key)).to_pylist()

    return TitleTfidf(documents(), lambda text: prepare_title(text)[0])


def build_features(pairs_path, output_path, splits_path=None):
    """Write features from contiguous candidate groups; fit TF-IDF when splits are supplied."""
    pairs = pq.ParquetFile(pairs_path)
    columns = pairs.schema_arrow.names
    ref_column = 'reference_arxiv_id' if 'reference_arxiv_id' in columns else 'ref_arxiv_id'
    keys = ('arxiv_id', 'citation_key', ref_column)
    missing = set(keys) - set(columns)
    if missing:
        raise ValueError(f'Missing candidate columns: {sorted(missing)}')

    selected = [*keys, *(name for name in METADATA if name in columns)]
    tfidf = None
    if splits_path is not None:
        from src.matching_model.common import load_splits
        tfidf = fit_candidate_tfidf(pairs, load_splits(splits_path)['train'])
    row_count = pairs.metadata.num_rows
    output_path.parent.mkdir(parents=True, exist_ok=True)

    # Ghi từng lô và chỉ xuất file đích sau khi ghi xong toàn bộ cặp.
    with NamedTemporaryFile(prefix='.features-', suffix='.tmp', dir=output_path.parent, delete=False) as file:
        staging = Path(file.name)
    try:
        with pq.ParquetWriter(staging, FEATURE_SCHEMA) as writer:
            batches = pairs.iter_batches(batch_size=BATCH_SIZE, columns=selected)
            for batch in complete_entry_batches(batches):
                writer.write_table(feature_table(batch, tfidf))

        if output_path.exists():
            run_id = staging.stem.removeprefix('.features-')
            output_path = output_path.with_stem(f'{output_path.stem}-{run_id}')
        staging.rename(output_path)
    finally:
        staging.unlink(missing_ok=True)
        pairs.close()

    print(f'Feature rows: {row_count:,}')
    print(f'Saved: {output_path}')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--candidates', type=Path, help='Defaults to candidates from the latest matching shared run')
    parser.add_argument('--output', type=Path, default=FEATURE_PATH)
    parser.add_argument('--splits', type=Path, help='Publication splits for fitting train-only TF-IDF')
    args = parser.parse_args()
    candidates = args.candidates
    splits = args.splits
    if candidates is None:
        candidates = DEFAULT_PATHS.feature_run() / 'candidate_pairs_clean.parquet'
        splits = splits or SPLITS_PATH
    build_features(candidates, args.output, splits)


if __name__ == '__main__':
    main()
