"""Run Milestone 3 from cleaning through predictions using one shared data directory."""

import argparse
import importlib
import json
from pathlib import Path
from shutil import copy2

from .m3_paths import (
    CLEANED_FILES, CLEANING_CONFIG, LABEL_FILES, LEGACY_INPUT_DIR,
    M3_DATA, M3Paths, feature_inputs, input_signature, publish_outputs, stage_outputs,
)

STAGES = ('cleaning', 'labeling', 'features', 'model')


def require_files(directory, names):
    missing = [str(directory / name) for name in names if not (directory / name).is_file()]
    if missing:
        raise FileNotFoundError('Missing M3 input files:\n  ' + '\n  '.join(missing))


def import_legacy_inputs(paths):
    """Adopt the checked-in snapshot once; keep the original paths usable."""
    outputs = (('cleaned', CLEANED_FILES), ('labels', LABEL_FILES))
    present = [paths.root / group / file for group, names in outputs for file in names
               if (paths.root / group / file).exists()]
    if len(present) == len(CLEANED_FILES) + len(LABEL_FILES):
        print(f'[M3] Shared input files already exist in {paths.root}', flush=True)
        return
    if any((paths.root / group).exists() for group, _ in outputs):
        raise ValueError(f'Existing M3 data under {paths.root}. Import into a fresh --data-dir.')
    require_files(LEGACY_INPUT_DIR, (*CLEANED_FILES, *LABEL_FILES))
    with stage_outputs(paths) as stage:
        for group, names in outputs:
            (stage / group).mkdir()
            for name in names:
                destination = stage / group / name
                source = LEGACY_INPUT_DIR / name
                try:
                    destination.hardlink_to(source)
                except OSError:
                    copy2(source, destination)
        cleaned_snapshot = input_signature(stage / 'cleaned' / name for name in CLEANED_FILES[:2])
        (stage / 'labels' / 'split_summary.json').write_text(
            json.dumps({'source': 'bundled M3 inputs', 'cleaned_inputs': cleaned_snapshot}, indent=2),
            encoding='utf-8',
        )
        publish_outputs(paths, stage, ('cleaned', 'labels'))
    print(f'[M3] Imported existing cleaned data and labels to {paths.root}', flush=True)


def run_upstream(args, paths, steps):
    with stage_outputs(paths) as stage:
        outputs = []
        cleaning_dir = paths.cleaned
        if 'cleaning' in steps:
            # The cleaning package retains its original on-disk directory name.
            module = importlib.import_module('src.m3-data-cleaning-integration.cleaning')
            cleaning_dir = stage / 'cleaned'
            print('[M3] Cleaning', flush=True)
            module.Pipeline(args.cleaning_config.resolve(), output_dir=cleaning_dir).run()
            outputs.append('cleaned')

        if 'labeling' in steps:
            from .m3_labeling.run_m3_labeling import main as labeling
            require_files(cleaning_dir, (*CLEANED_FILES[:2], 'publication_coverage.csv'))
            print('[M3] Labeling and splitting', flush=True)
            flags = [
                '--cleaning-dir', str(cleaning_dir), '--output-dir', str(stage / 'labels'),
                '--num-members', str(args.num_members), '--seed', str(args.seed),
            ]
            if args.manual_root:
                flags += ['--manual-root', str(args.manual_root)]
            if args.manual_labels:
                flags += ['--manual-labels', str(args.manual_labels)]
            if labeling(flags):
                raise ValueError('Label validation failed. Check the errors above.')
            outputs.append('labels')

        # Publish cleaned data and its newly generated splits together.
        publish_outputs(paths, stage, outputs)


def run_model(args, paths, feature_run):
    from .matching_model.evaluate import evaluate
    from .matching_model.predict import build_predictions
    from .matching_model.train import train
    from .matching_model.common import save_table

    require_files(paths.labels, (LABEL_FILES[2],))
    sources = feature_inputs(paths.cleaned, paths.labels)
    expected = json.loads((feature_run / 'pipeline_statistics.json').read_text(encoding='utf-8'))['input_files']
    if input_signature(sources) != expected:
        raise ValueError('The feature run was built from different inputs. Run the features stage again.')
    with stage_outputs(paths) as stage:
        destination = stage / 'predictions'
        model_file = destination / 'matcher.joblib'
        print('[M3] Training, evaluation and predictions', flush=True)
        train(feature_run, paths.splits, model=args.model, seed=args.seed,
              feature_set=args.feature_set, out=model_file)
        evaluate(feature_run, paths.splits, model_file, partition=args.evaluation_partition,
                 out_dir=destination / 'evaluation')
        predictions = build_predictions(feature_run, paths.splits, model_file)
        save_table(predictions, destination / 'predictions.parquet')
        if input_signature(sources) != expected:
            raise ValueError('M3 inputs were replaced while modeling. Run model with the current features.')
        publish_outputs(paths, stage, ('predictions',))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data-dir', type=Path, default=M3_DATA)
    parser.add_argument('--cleaning-config', type=Path, default=CLEANING_CONFIG)
    manual = parser.add_mutually_exclusive_group()
    manual.add_argument('--manual-root', type=Path, help='Directory containing each member folder and labels.csv')
    manual.add_argument('--manual-labels', type=Path, help='Reviewed combined CSV or Parquet to consolidate and validate')
    parser.add_argument('--from', dest='start', choices=STAGES, default='cleaning')
    parser.add_argument('--through', choices=STAGES, default='model')
    parser.add_argument('--num-members', type=int, default=4)
    parser.add_argument('--seed', type=int, default=42)
    parser.add_argument('--model', default='hgb')
    parser.add_argument('--feature-set', choices=[f'E{i}' for i in range(1, 7)])
    parser.add_argument('--evaluation-partition', choices=['valid', 'test'], default='valid')
    parser.add_argument('--import-legacy', action='store_true', help='Import the existing six input Parquets and exit')
    args = parser.parse_args(argv)
    paths = M3Paths(args.data_dir)
    if args.import_legacy:
        import_legacy_inputs(paths)
        return 0
    start = STAGES.index(args.start)
    end = STAGES.index(args.through)
    if start > end:
        parser.error('--from must be at or before --through')
    steps = STAGES[start:end + 1]
    if 'cleaning' in steps or 'labeling' in steps:
        run_upstream(args, paths, steps)
    feature_run = None
    if 'features' in steps:
        from .milestone3_feature_engineering.main import pipeline
        require_files(paths.cleaned, CLEANED_FILES[:2])
        require_files(paths.labels, LABEL_FILES)
        print('[M3] Feature engineering', flush=True)
        feature_run = pipeline(paths.cleaned, paths.features, labels_dir=paths.labels)
    if 'model' in steps:
        run_model(args, paths, feature_run or paths.feature_run())
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
