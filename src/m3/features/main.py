"""Entry point for the Milestone 3 feature engineering pipeline."""

from pathlib import Path
import sys

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from src.m3.features.run_feature_pipeline import (
    attach_labels, main, pipeline,
)

if __name__ == '__main__':
    main()
