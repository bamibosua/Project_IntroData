"""Check the cleaned BibTeX and references tables before generating candidate pairs."""

from pathlib import Path

import pandas as pd
import pyarrow.parquet as pq

if __package__:
    from .feature_engineering.candidate_generation import publication_coverage, require_columns
else:
    from feature_engineering.candidate_generation import publication_coverage, require_columns


def is_missing(value):
    if isinstance(value, str):
        return not value.strip()
    # Parquet có thể trả cột authors dưới dạng danh sách hoặc mảng NumPy.
    if isinstance(value, (list, tuple)) or getattr(value, "ndim", 0) == 1:
        return not any(isinstance(item, str) and item.strip() for item in value)
    return bool(pd.isna(value))


def main():
    # Lấy input theo vị trí script để có thể chạy từ bất kỳ thư mục nào.
    folder = Path(__file__).resolve().parent / "input"
    bib_path = folder / "bibtex_clean.parquet"
    refs_path = folder / "references_clean.parquet"
    bib = pd.read_parquet(bib_path)
    refs = pd.read_parquet(refs_path)

    tables = [
        (bib_path, bib, ["arxiv_id", "citation_key"], ["title", "authors", "year", "doi"]),
        (
            refs_path,
            refs,
            ["arxiv_id", "ref_arxiv_id"],
            ["ref_title", "ref_authors", "ref_submission_date"],
        ),
    ]

    for path, table, keys, metadata in tables:
        # [THÊM] Báo rõ file và cột khóa còn thiếu khi chạy qua main.py.
        require_columns(table, keys, path.name)
        schema = pq.read_schema(path)
        key_types = {key: str(schema.field(key).type) for key in keys}
        print(f"\n{path.name}: {len(table):,} rows")
        print("Key types:", key_types)
        print(f"Duplicate keys: {table.duplicated(subset=keys).sum():,}")
        for column in keys + metadata:
            if column not in table:
                print(f"[WARN] {path.name}: metadata column {column} is missing")
                continue
            print(f"Missing {column}: {table[column].map(is_missing).sum():,}")

    counts = publication_coverage(bib, refs)

    print(f"\nPapers in both tables: {(counts['expected_pairs'] > 0).sum():,}")
    print(f"Papers with BibTeX only: {(counts['n_references'] == 0).sum():,}")
    print(f"Papers with references only: {(counts['n_bibtex'] == 0).sum():,}")
    print(f"Expected total pairs: {counts['expected_pairs'].sum():,}")
    print("\nTop 5 papers by number of pairs:")
    print(counts.nlargest(5, "expected_pairs").to_string())


if __name__ == "__main__":
    main()
