"""Build citation candidates from the cleaned BibTeX and reference tables."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory

import pandas as pd


BASE = Path(__file__).resolve().parents[1]
INPUT = BASE / 'input'
OUTPUT = BASE / 'output'
BIB_KEY = ['arxiv_id', 'citation_key']
REF_KEY = ['arxiv_id', 'reference_arxiv_id']
BIB_FILENAME = 'bibtex_clean.parquet'
REF_FILENAME = 'references_clean.parquet'
SAMPLE_SIZE = 5


def require_columns(frame, columns, name):
    missing = set(columns) - set(frame.columns)
    if missing:
        raise ValueError(f'[ERROR] {name}: missing columns {sorted(missing)}')


def sample_key_rows(frame, mask, keys):
    # [THÊM] Số dòng bắt đầu từ 1 để thành viên đối chiếu với bảng đầu vào.
    positions = mask.fillna(False).to_numpy().nonzero()[0][:SAMPLE_SIZE]
    sample = frame.iloc[positions][keys].copy()
    sample.insert(0, 'row_number', positions + 1)
    return sample.to_dict('records')


def validate_keys(frame, keys, name):
    require_columns(frame, keys, name)
    problems = []
    for key in keys:
        values = frame[key]
        text = values.astype('string')
        trimmed = text.str.strip()
        empty = values.isna() | trimmed.eq('')
        wrong_type = values.notna() & ~values.map(lambda value: isinstance(value, str)).astype(bool)
        padded = text.ne(trimmed).fillna(False)

        for problem, mask in (
            ('empty', empty), ('not a string', wrong_type), ('leading or trailing whitespace', padded),
        ):
            if mask.any():
                sample = sample_key_rows(frame, mask, keys)
                problems.append(f'{key}: {mask.sum():,} rows with {problem}. Examples: {sample}')

    duplicated = frame.duplicated(keys, keep=False)
    if duplicated.any():
        sample = sample_key_rows(frame, duplicated, keys)
        problems.append(f'duplicate keys {keys}: {duplicated.sum():,} rows involved. Examples: {sample}')

    if problems:
        raise ValueError(f'[ERROR] {name}: invalid candidate keys\n' + '\n'.join(problems))


def publication_coverage(bibtex, references):
    # [THÊM] Mỗi bài đóng góp m x n cặp, với m mục BibTeX và n reference.
    counts = pd.concat([
        bibtex.groupby('arxiv_id', observed=True).size().rename('n_bibtex'),
        references.groupby('arxiv_id', observed=True).size().rename('n_references'),
    ], axis=1).fillna(0).astype('int64')
    counts['expected_pairs'] = counts['n_bibtex'] * counts['n_references']
    return counts


def print_candidate_summary(coverage, actual_pairs):
    both = coverage.loc[coverage['expected_pairs'].gt(0)]
    bib_only = coverage.loc[coverage['n_references'].eq(0)]
    ref_only = coverage.loc[coverage['n_bibtex'].eq(0)]
    print(f'[INFO] Joined by citing arxiv_id. Publications with both inputs: {len(both):,}.')
    print(f'[INFO] Candidate rows: {actual_pairs:,}. Expected: {coverage["expected_pairs"].sum():,} (sum of m x n per publication).')

    if not bib_only.empty:
        print(
            f'[WARN] {len(bib_only):,} publications have no rows in {REF_FILENAME}. '
            f'Their {bib_only["n_bibtex"].sum():,} BibTeX entries have 0 candidates.'
        )
        print('[WARN] Examples with the most BibTeX entries lacking candidates:')
        print(bib_only.nlargest(SAMPLE_SIZE, 'n_bibtex')[['n_bibtex']].to_string())

    if not ref_only.empty:
        print(f'[INFO] {len(ref_only):,} publications appear only in {REF_FILENAME} and add 0 pairs.')
    if both.empty:
        print('[WARN] No publication has both sides. Check the input coverage and arxiv_id format.')
    else:
        print('[INFO] Publications with the most candidate pairs:')
        print(both.nlargest(SAMPLE_SIZE, 'expected_pairs').to_string())


def build_candidate_pairs(bibtex, references):
    # [THÊM] Ghép mọi mục BibTeX với mọi reference trong cùng bài báo.
    bib = bibtex.rename(columns={
        column: f'bib_{column}' for column in bibtex.columns if column not in BIB_KEY
    })
    ref = references.rename(columns={
        column: f'ref_{column}' for column in references.columns
        if column not in REF_KEY and not column.startswith('ref_')
    })
    return bib.merge(ref, on='arxiv_id', how='inner')


def generate_candidates(bibtex, references):
    """Build pairs and an entry index from the two cleaned tables."""
    validate_keys(bibtex, BIB_KEY, BIB_FILENAME)
    ref_key = ['arxiv_id', 'ref_arxiv_id'] if 'reference_arxiv_id' not in references else REF_KEY
    validate_keys(references, ref_key, REF_FILENAME)
    references = references.rename(columns={'ref_arxiv_id': 'reference_arxiv_id'})

    coverage = publication_coverage(bibtex, references)
    # [THÊM] Giữ cả mục BibTeX có 0 ứng viên để theo dõi độ phủ dữ liệu.
    entries = bibtex[BIB_KEY].copy()
    entries['candidate_count'] = entries['arxiv_id'].map(coverage['n_references'])
    pairs = build_candidate_pairs(bibtex, references)
    expected = int(coverage['expected_pairs'].sum())
    if len(pairs) != expected:
        actual = pairs.groupby('arxiv_id', observed=True).size().rename('actual_pairs')
        comparison = coverage.join(actual, how='outer').fillna(0)
        mismatches = comparison.loc[comparison['expected_pairs'].ne(comparison['actual_pairs'])]
        raise ValueError(
            f'[ERROR] Candidate join produced {len(pairs):,} rows, expected {expected:,}. '
            f'Example publications with different counts:\n{mismatches.head(SAMPLE_SIZE).to_string()}'
        )

    print_candidate_summary(coverage, len(pairs))

    stats = {
        'publications_with_bibtex': int(entries['arxiv_id'].nunique()),
        'publications_with_candidates': int(pairs['arxiv_id'].nunique()),
        'bibtex_entries': len(entries),
        'entries_without_candidates': int(entries['candidate_count'].eq(0).sum()),
        'candidate_pairs': len(pairs),
    }
    return pairs, entries, stats


def save_candidate_outputs(pairs, entries, stats):
    summary = json.dumps(stats, indent=2, ensure_ascii=False)

    OUTPUT.mkdir(parents=True, exist_ok=True)
    filenames = (
        'candidate_pairs_clean.parquet',
        'entry_index_clean.parquet',
        'candidate_statistics_clean.json',
    )
    with TemporaryDirectory(prefix='.candidate-', dir=OUTPUT.parent) as staging:
        staging = Path(staging)
        pairs.to_parquet(staging / filenames[0], index=False)
        entries.to_parquet(staging / filenames[1], index=False)
        (staging / filenames[2]).write_text(summary + '\n', encoding='utf-8')

        # [SỬA] Ghi trực tiếp trong output và dùng chung mã lượt chạy khi tên file đã có.
        destinations = [OUTPUT / name for name in filenames]
        if any(path.exists() for path in destinations):
            run_id = staging.name.removeprefix('.candidate-')
            destinations = [path.with_stem(f'{path.stem}-{run_id}') for path in destinations]
        # [THÊM] Báo file ghi lỗi và dọn các file mới của lượt chạy bị gián đoạn.
        saved = []
        try:
            for name, destination in zip(filenames, destinations):
                (staging / name).rename(destination)
                saved.append(destination)
        except OSError as error:
            error.add_note(f'[ERROR] Candidate output could not be published: {destination}')
            for path in saved:
                try:
                    path.unlink()
                except OSError as cleanup_error:
                    error.add_note(f'[ERROR] Could not remove incomplete output {path}: {cleanup_error}')
            raise

    print(summary)
    print('Results saved:')
    for destination in destinations:
        print(destination)
    # [SỬA] Trả về đường dẫn của đúng lượt chạy cho bước tính feature.
    return destinations[0]


def main():
    # [SỬA] Đọc hai bảng sạch. Bước tạo cặp chạy trước khi ghép nhãn và split.
    bib_path = INPUT / BIB_FILENAME
    ref_path = INPUT / REF_FILENAME
    print(f'[INPUT] {bib_path}', flush=True)
    bibtex = pd.read_parquet(bib_path)
    print(f'[INPUT] {ref_path}', flush=True)
    references = pd.read_parquet(ref_path)

    pairs, entries, stats = generate_candidates(bibtex, references)
    try:
        return save_candidate_outputs(pairs, entries, stats)
    except OSError as error:
        error.add_note(f'[ERROR] Could not write the candidate results under {OUTPUT}')
        raise


if __name__ == '__main__':
    main()
