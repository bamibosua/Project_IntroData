"""Run the Milestone 3 feature engineering pipeline."""

import argparse
from pathlib import Path
import sys

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from src.milestone3_feature_engineering.check_clean_data import main as check_clean_data
from src.milestone3_feature_engineering.feature_engineering.build_features import (
    FEATURE_PATH,
    SPLIT_PATH,
    build_features,
)
from src.milestone3_feature_engineering.feature_engineering.candidate_generation import (
    main as generate_candidates,
)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--splits', type=Path, help='Publication split Parquet used to fit TF-IDF')
    args = parser.parse_args()
    splits = args.splits
    if splits is None and SPLIT_PATH.is_file():
        splits = SPLIT_PATH

    print('[1/3] Checking cleaned data', flush=True)
    check_clean_data()
    print('[2/3] Generating candidate pairs', flush=True)
    pairs_path = generate_candidates()
    print('[3/3] Building features', flush=True)
    # [THÊM] Dùng file vừa tạo, kể cả khi lượt chạy mới có hậu tố.
    build_features(pairs_path, FEATURE_PATH, splits)


if __name__ == '__main__':
    main()
