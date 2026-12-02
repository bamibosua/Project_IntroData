"""Shared data paths for cleaning, labeling, features and modeling in M3."""

from contextlib import contextmanager
from datetime import datetime
import json
from pathlib import Path
from tempfile import TemporaryDirectory

PROJECT_ROOT = Path(__file__).resolve().parents[1]
M3_DATA = PROJECT_ROOT / 'data' / 'milestone3'
LEGACY_INPUT_DIR = PROJECT_ROOT / 'src' / 'milestone3_feature_engineering' / 'input'
LEGACY_OWNERSHIP_CSV = LEGACY_INPUT_DIR.parent / 'm3-cleaning' / 'publication_coverage.csv'
CLEANING_CONFIG = PROJECT_ROOT / 'src' / 'm3_cleaning' / 'config.json'
DEFAULT_MANUAL_ROOT = PROJECT_ROOT / 'data' / 'input' / 'milestone3' / 'manual_labeling'
LEGACY_MANUAL_ROOT = LEGACY_INPUT_DIR.parent / 'manual_labeling'

CLEANED_FILES = ('bibtex_clean.parquet', 'references_clean.parquet', 'papers_clean.parquet')
LABEL_FILES = ('manual_labels.parquet', 'auto_labels.parquet', 'publication_splits.parquet')


class M3Paths:
    def __init__(self, data_dir=M3_DATA):
        self.root = Path(data_dir).resolve()
        self.cleaned = self.root / 'cleaned'
        self.labels = self.root / 'labels'
        self.features = self.root / 'features'
        self.models = self.root / 'models'
        self.predictions = self.root / 'predictions'

    @property
    def splits(self):
        return self.labels / LABEL_FILES[2]

    def feature_run(self):
        """Resolve a completed run built from the current shared inputs."""
        for run in sorted(self.features.glob('run_*'), reverse=True):
            if not (run / 'COMPLETE').is_file():
                continue
            stats = json.loads((run / 'pipeline_statistics.json').read_text(encoding='utf-8'))
            if stats.get('input_files') == input_signature(feature_inputs(self.cleaned, self.labels)):
                return run
        raise FileNotFoundError(f'No completed feature run for the current inputs in {self.features}. Run the features stage first.')


DEFAULT_PATHS = M3Paths()
CLEANED_DIR = DEFAULT_PATHS.cleaned
LABELS_DIR = DEFAULT_PATHS.labels
FEATURES_DIR = DEFAULT_PATHS.features
MODELS_DIR = DEFAULT_PATHS.models
PREDICTIONS_DIR = DEFAULT_PATHS.predictions
BIBTEX_PATH, REFERENCES_PATH, PAPERS_PATH = (CLEANED_DIR / name for name in CLEANED_FILES)
MANUAL_LABELS_PATH, AUTO_LABELS_PATH, SPLITS_PATH = (LABELS_DIR / name for name in LABEL_FILES)
PREDICTIONS_PATH = PREDICTIONS_DIR / 'predictions.parquet'
MODEL_PATH = MODELS_DIR / 'matcher.joblib'


def feature_inputs(cleaned, labels):
    return [*(cleaned / name for name in CLEANED_FILES[:2]), *(labels / name for name in LABEL_FILES)]


def input_signature(files):
    # Identifies a local snapshot without re-reading hundreds of MB of Parquet.
    signature = {}
    for file in files:
        stat = file.stat()
        signature[file.name] = [stat.st_size, stat.st_mtime_ns]
    return signature


@contextmanager
def stage_outputs(paths):
    """Place stages on the same volume so publishing uses directory renames."""
    paths.root.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix='.staging-', dir=paths.root) as directory:
        stage = Path(directory).resolve()
        if stage.parent != paths.root:
            raise ValueError(f'Unexpected staging path: {stage}')
        yield stage


def publish_outputs(paths, stage, names):
    """Publish successful stages and preserve earlier outputs for recovery."""
    if stage.resolve().parent != paths.root:
        raise ValueError(f'Unexpected staging path: {stage}')
    previous = paths.root / '_previous' / datetime.now().strftime('%Y%m%d_%H%M%S_%f')
    moved, installed = [], []
    for name in names:
        destination = paths.root / name
        staged = stage / name
        if (name not in {'cleaned', 'labels', 'models', 'predictions'} or not staged.is_dir()
                or staged.resolve() != staged or destination.resolve() != destination
                or (destination.exists() and not destination.is_dir())):
            raise ValueError(f'Unexpected output path: {destination}')
    if previous.resolve() != previous:
        raise ValueError(f'Unexpected archive path: {previous}')
    try:
        for name in names:
            destination = paths.root / name
            if destination.is_dir():
                previous.mkdir(parents=True, exist_ok=True)
                saved = previous / name
                destination.rename(saved)
                moved.append((saved, destination))
        for name in names:
            staged, destination = stage / name, paths.root / name
            staged.rename(destination)
            installed.append((destination, staged))
    except OSError:
        for destination, staged in reversed(installed):
            destination.rename(staged)
        for saved, destination in reversed(moved):
            saved.rename(destination)
        raise
