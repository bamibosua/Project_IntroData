"""Build numeric matching features for each candidate pair."""

import argparse
from collections import Counter
from functools import lru_cache
import math
from pathlib import Path
import sys
from tempfile import NamedTemporaryFile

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
)
from src.reference_pipeline.processing.reference_normalizer import normalize_doi


BASE = Path(__file__).resolve().parents[1]
PAIR_PATH = BASE / 'output' / 'candidate_pairs_clean.parquet'
FEATURE_PATH = BASE / 'output' / 'features.parquet'
SPLIT_PATH = BASE / 'input' / 'publication_splits.parquet'
BATCH_SIZE = 32_768
KEYS = ('arxiv_id', 'citation_key', 'ref_arxiv_id')
METADATA = (
    'bib_title', 'ref_title', 'bib_authors', 'ref_authors',
    'bib_year', 'ref_submission_date', 'bib_doi', 'ref_doi',
    'bib_url', 'bib_journal', 'bib_eprint', 'bib_archiveprefix',
)
SURNAME_PARTICLES = frozenset({
    'al', 'bin', 'da', 'de', 'del', 'della', 'den', 'der', 'di', 'dos', 'du', 'la',
    'le', 'van', 'von',
})
NAME_SUFFIXES = frozenset({'jr', 'sr', 'ii', 'iii', 'iv'})
ARXIV_DOI_PREFIX = '10.48550/arxiv.'
FEATURE_SCHEMA = pa.schema([
    *(pa.field(key, pa.string(), nullable=False) for key in KEYS),
    pa.field('title_exact', pa.uint8()),
    pa.field('title_token_jaccard', pa.float32()),
    pa.field('title_token_containment', pa.float32()),
    pa.field('title_tfidf_cosine', pa.float32()),
    pa.field('author_surname_jaccard', pa.float32()),
    pa.field('author_surname_containment', pa.float32()),
    pa.field('first_author_match', pa.uint8()),
    pa.field('author_initials_overlap', pa.float32()),
    pa.field('first_author_initials_match', pa.uint8()),
    pa.field('bib_cited_arxiv_id', pa.string()),
    pa.field('arxiv_id_match', pa.uint8()),
    pa.field('arxiv_id_available', pa.uint8(), nullable=False),
    pa.field('bib_doi_arxiv_year', pa.int16()),
    pa.field('bib_year_from_doi', pa.uint8(), nullable=False),
    pa.field('year_abs_diff', pa.int16()),
    pa.field('ref_year_from_arxiv', pa.uint8()),
    pa.field('doi_match', pa.uint8()),
    pa.field('title_available', pa.uint8(), nullable=False),
    pa.field('authors_available', pa.uint8(), nullable=False),
    pa.field('years_available', pa.uint8(), nullable=False),
    pa.field('doi_available', pa.uint8(), nullable=False),
])


@lru_cache(maxsize=65_536)
def prepare_title(text):
    title = normalize_title(text)
    return title, frozenset(title.split())


@lru_cache(maxsize=65_536)
def prepare_authors(authors):
    surnames, first_author = extract_author_surnames(authors)
    return frozenset(surnames), first_author


@lru_cache(maxsize=65_536)
def prepare_ref_year(date, ref_id):
    year = extract_ref_year(date, None)
    if year is not None:
        return year, 0
    year = extract_ref_year(None, ref_id)
    return year, int(year is not None)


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
        return None, None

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
    return shared / min(len(left), len(right)), first_match


@lru_cache(maxsize=65_536)
def cited_arxiv_id(key, doi, url, journal, title, eprint, archiveprefix):
    # [THÊM] Chỉ lấy ID từ metadata BibTeX. Nếu có nhiều ID khác nhau thì để null.
    ids = {
        aid
        for text in (doi, url, journal, title, eprint, key)
        for aid in extract_arxiv_ids(text)
    }
    key_id = normalize_arxiv_id(key)
    if key_id is not None:
        ids.add(key_id)
    if archiveprefix and archiveprefix.strip().lower() == 'arxiv':
        eprint_id = normalize_arxiv_id(eprint)
        if eprint_id is not None:
            ids.add(eprint_id)
    return next(iter(ids)) if len(ids) == 1 else None


@lru_cache(maxsize=65_536)
def arxiv_year_from_doi(doi):
    # [THÊM] Chỉ DOI do arXiv cấp chứa ID mà ta có thể dùng để lấy năm đăng preprint.
    if not doi.startswith(ARXIV_DOI_PREFIX):
        return None
    doi_arxiv_id = normalize_arxiv_id(doi)
    return extract_ref_year(None, doi_arxiv_id)


def set_scores(left, right):
    if not left or not right:
        return None, None
    overlap = len(left & right)
    return (
        overlap / (len(left) + len(right) - overlap),
        overlap / min(len(left), len(right)),
    )


def fit_title_idf(pairs, splits_path):
    splits = pq.read_table(splits_path, columns=['arxiv_id', 'partition']).to_pylist()
    partitions = {}
    for row in splits:
        pub_id, partition = row['arxiv_id'], row['partition']
        if not isinstance(pub_id, str) or not pub_id.strip() or partition not in {'train', 'valid', 'test'}:
            raise ValueError(f'Invalid publication split: {row}')
        if pub_id in partitions:
            raise ValueError(f'Duplicate publication in splits: {pub_id}')
        partitions[pub_id] = partition

    train_ids = [pub_id for pub_id, partition in partitions.items() if partition == 'train']
    if not train_ids:
        raise ValueError('The splits file has no train publications')

    # Mỗi tiêu đề chuẩn hóa chỉ tính một lần để tránh nhân tần suất theo số cặp.
    title_columns = [name for name in ('bib_title', 'ref_title') if name in pairs.schema_arrow.names]
    train_titles = set()
    train_ids = pa.array(train_ids, type=pairs.schema_arrow.field('arxiv_id').type)
    for batch in pairs.iter_batches(batch_size=BATCH_SIZE, columns=['arxiv_id', *title_columns]):
        train_batch = batch.filter(pc.is_in(batch.column('arxiv_id'), value_set=train_ids))
        for column in title_columns:
            train_titles.update(prepare_title(title)[0] for title in pc.unique(train_batch.column(column)).to_pylist())
    train_titles.discard('')

    document_frequency = Counter()
    for title in train_titles:
        document_frequency.update(prepare_title(title)[1])
    return {
        token: math.log((1 + len(train_titles)) / (1 + frequency)) + 1
        for token, frequency in document_frequency.items()
    }


def make_tfidf_similarity(idf):
    @lru_cache(maxsize=32_768)
    def title_vector(title):
        weights = {
            token: count * idf[token]
            for token, count in Counter(title.split()).items()
            if token in idf
        }
        norm = math.sqrt(sum(weight * weight for weight in weights.values()))
        return {token: weight / norm for token, weight in weights.items()} if norm else {}

    def similarity(left_title, right_title):
        if not idf or not left_title or not right_title:
            return None
        left, right = title_vector(left_title), title_vector(right_title)
        if not left or not right:
            return None
        if len(left) > len(right):
            left, right = right, left
        return min(1.0, sum(weight * right.get(token, 0.0) for token, weight in left.items()))

    return similarity


# tạo feature cho datamodel
def compute_features(row, ref_column, tfidf_similarity):
    ref_id = row[ref_column]
    bib_title, bib_tokens = prepare_title(row.get('bib_title'))
    ref_title, ref_tokens = prepare_title(row.get('ref_title'))
    bib_author_names = tuple(row.get('bib_authors') or ())
    ref_author_names = tuple(row.get('ref_authors') or ())
    bib_authors, bib_first = prepare_authors(bib_author_names)
    ref_authors, ref_first = prepare_authors(ref_author_names)
    initials_overlap, first_initials_match = author_initial_scores(bib_author_names, ref_author_names)

    bib_doi = normalize_doi(row.get('bib_doi'))
    ref_doi = normalize_doi(row.get('ref_doi'))
    bib_cited_id = cited_arxiv_id(
        row['citation_key'], bib_doi, row.get('bib_url'), row.get('bib_journal'),
        row.get('bib_title'), row.get('bib_eprint'), row.get('bib_archiveprefix'),
    )
    candidate_id = normalize_arxiv_id(ref_id) if bib_cited_id is not None else None
    arxiv_id_available = candidate_id is not None

    doi_year = arxiv_year_from_doi(bib_doi)
    bib_year = row.get('bib_year')
    year_from_doi = bib_year is None and doi_year is not None
    if year_from_doi:
        bib_year = doi_year
    ref_year, year_from_id = prepare_ref_year(row.get('ref_submission_date'), ref_id)

    title_available = bool(bib_title and ref_title)
    authors_available = bool(bib_authors and ref_authors)
    years_available = bib_year is not None and ref_year is not None
    doi_available = bool(bib_doi and ref_doi)
    title_jaccard, title_containment = set_scores(bib_tokens, ref_tokens)
    surname_jaccard, surname_containment = set_scores(bib_authors, ref_authors)

    # Để null khi thiếu bằng chứng. Điểm 0 có nghĩa là đã so sánh và không trùng.
    return {
        'arxiv_id': row['arxiv_id'],
        'citation_key': row['citation_key'],
        'ref_arxiv_id': ref_id,
        'title_exact': int(bib_title == ref_title) if title_available else None,
        'title_token_jaccard': title_jaccard,
        'title_token_containment': title_containment,
        'title_tfidf_cosine': tfidf_similarity(bib_title, ref_title),
        'author_surname_jaccard': surname_jaccard,
        'author_surname_containment': surname_containment,
        'first_author_match': int(bib_first == ref_first) if bib_first and ref_first else None,
        'author_initials_overlap': initials_overlap,
        'first_author_initials_match': first_initials_match,
        'bib_cited_arxiv_id': bib_cited_id,
        'arxiv_id_match': int(bib_cited_id == candidate_id) if arxiv_id_available else None,
        'arxiv_id_available': int(arxiv_id_available),
        'bib_doi_arxiv_year': doi_year,
        'bib_year_from_doi': int(year_from_doi),
        'year_abs_diff': abs(bib_year - ref_year) if years_available else None,
        'ref_year_from_arxiv': year_from_id,
        'doi_match': int(bib_doi == ref_doi) if doi_available else None,
        'title_available': int(title_available),
        'authors_available': int(authors_available),
        'years_available': int(years_available),
        'doi_available': int(doi_available),
    }


def build_features(pairs_path, output_path, splits_path=None):
    pairs = pq.ParquetFile(pairs_path)
    columns = pairs.schema_arrow.names
    ref_column = 'reference_arxiv_id' if 'reference_arxiv_id' in columns else 'ref_arxiv_id'
    keys = ('arxiv_id', 'citation_key', ref_column)
    missing = set(keys) - set(columns)
    if missing:
        raise ValueError(f'Missing candidate columns: {sorted(missing)}')

    idf = fit_title_idf(pairs, splits_path) if splits_path is not None else {}
    tfidf_similarity = make_tfidf_similarity(idf)
    schema = FEATURE_SCHEMA.with_metadata({b'tfidf_fit': b'train' if idf else b'unavailable'})
    selected = [*keys, *(name for name in METADATA if name in columns)]
    output_path.parent.mkdir(parents=True, exist_ok=True)

    # Ghi từng lô và chỉ xuất file đích sau khi ghi xong toàn bộ cặp.
    with NamedTemporaryFile(prefix='.features-', suffix='.tmp', dir=output_path.parent, delete=False) as file:
        staging = Path(file.name)
    try:
        with pq.ParquetWriter(staging, schema) as writer:
            for batch in pairs.iter_batches(batch_size=BATCH_SIZE, columns=selected):
                rows = [compute_features(row, ref_column, tfidf_similarity) for row in batch.to_pylist()]
                writer.write_table(pa.Table.from_pylist(rows, schema=schema))

        if output_path.exists():
            run_id = staging.stem.removeprefix('.features-')
            output_path = output_path.with_stem(f'{output_path.stem}-{run_id}')
        staging.rename(output_path)
    finally:
        staging.unlink(missing_ok=True)
        pairs.close()

    print(f'Feature rows: {pairs.metadata.num_rows:,}')
    print('TF-IDF: fitted on train' if idf else 'TF-IDF: unavailable (no usable train titles)')
    print(f'Saved: {output_path}')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--candidates', type=Path, default=PAIR_PATH)
    parser.add_argument('--output', type=Path, default=FEATURE_PATH)
    parser.add_argument('--splits', type=Path, default=SPLIT_PATH if SPLIT_PATH.is_file() else None)
    args = parser.parse_args()
    build_features(args.candidates, args.output, args.splits)


if __name__ == '__main__':
    main()
