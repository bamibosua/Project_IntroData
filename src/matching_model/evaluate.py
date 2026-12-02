"""Evaluate a trained matcher with MRR@5, log the experiment, export feature importance and errors.

    python -m src.matching_model.evaluate [--features run_...] [--model-file data/milestone3/predictions/matcher.joblib] \
        [--partition test] [--run-name final_hgb] [--strict]

Only the requested partition is read. Run it on `valid` while iterating on features and on `test` once, at the end.
Every run is appended (never overwritten) to `<out-dir>/experiment_log.jsonl` and `experiment_log.csv`.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import joblib

try:
    from src.m3_paths import DEFAULT_PATHS, MODEL_PATH, PREDICTIONS_DIR
except ImportError:
    from m3_paths import DEFAULT_PATHS, MODEL_PATH, PREDICTIONS_DIR

from .common import (CAND_COLUMN, ENTRY_KEYS, GROUNDTRUTH_COLUMN, LABEL_COLUMN, TOP_K, append_experiment_log,
                     check_coverage, design_matrix, feature_importance_mrr, labeled, load_dataset, load_labels,
                     load_splits, mrr_report, rank_candidates, reciprocal_ranks, sorted_for_groups)
from .train import add_data_arguments


def evaluate(features_path, splits_path, model_file=MODEL_PATH, partition: str = "test",
             out_dir=PREDICTIONS_DIR / "evaluation", labels_path=None, strict: bool = False,
             run_name: str = "", compute_importance: bool = True) -> dict:
    bundle = joblib.load(model_file)
    splits = load_splits(splits_path)
    labels = load_labels(labels_path) if labels_path else None
    df = load_dataset(features_path, splits_path, labels_path, (partition,), None,
                      required_features=bundle["features"])
    expected = check_coverage(df, splits, labels, partition, strict=strict, features_path=features_path)
    part = sorted_for_groups(labeled(df[df["partition"] == partition]))
    if part.empty:
        raise ValueError(f"No labeled rows in partition '{partition}'")
    scores = bundle["scorer"].score(design_matrix(part, bundle["features"]))
    report = mrr_report(part, scores, expected_entries=expected)

    # Single-feature title baseline (works on both V2 E6 `title_char_trigram_dice` and legacy `title_token_jaccard`).
    for base_col in ("title_char_trigram_dice", "title_token_jaccard"):
        if base_col in part.columns:
            base_scores = part[base_col].fillna(-1.0).to_numpy()
            base = mrr_report(part, base_scores, expected_entries=expected)
            report[f"baseline_{base_col}_MRR@{TOP_K}"] = base[f"MRR@{TOP_K}"]
            report[f"baseline_{base_col}_MRR@{TOP_K}_with_truth"] = base[f"MRR@{TOP_K}_only_entries_with_true_reference"]
            break

    report.update(
        run_name=run_name or Path(model_file).stem,
        model=bundle["model"],
        feature_set=bundle.get("feature_set"),
        params=bundle.get("params", {}),
        n_features=len(bundle["features"]),
        features=bundle["features"],
        excluded_features=bundle.get("excluded_features", []),
        max_auto_train=bundle.get("max_auto_train"),
        partition=partition,
        publications_in_features=int(part[ENTRY_KEYS[0]].nunique()),
        publications_expected=int(len(splits.get(partition, []))),
    )

    # Error analysis: every entry with a true reference not ranked first (no-truth entries only enter |Q|).
    rr = reciprocal_ranks(part, scores, expected_entries=expected)
    top = rank_candidates(part, scores)
    if expected is not None and not expected.empty:
        truth = (expected[expected["has_truth"]][ENTRY_KEYS + [GROUNDTRUTH_COLUMN]]
                 .rename(columns={GROUNDTRUTH_COLUMN: "true_ref"}))
    else:
        truth = part[part[LABEL_COLUMN] == 1][ENTRY_KEYS + [CAND_COLUMN]].rename(columns={CAND_COLUMN: "true_ref"})
    errors = (rr[rr["has_truth"] & rr["rank"].ne(1)]
              .merge(top, on=ENTRY_KEYS, how="left")
              .merge(truth.drop_duplicates(ENTRY_KEYS), on=ENTRY_KEYS, how="left"))

    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    errors.to_csv(out / f"errors_{partition}.csv", index=False)
    (out / f"mrr_{partition}.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    append_experiment_log(out, {"step": "evaluate", **{k: v for k, v in report.items() if k != "features"},
                                "features": bundle["features"]})

    if compute_importance:
        if len(part) > 200_000:
            print(f"[IMPORTANCE] skipped on '{partition}' ({len(part):,} rows > 200,000; run on valid/test)")
        else:
            imp = feature_importance_mrr(part, bundle["scorer"], bundle["features"], TOP_K, expected)
            imp_path = out / f"feature_importance_{partition}.csv"
            imp.to_csv(imp_path, index=False)
            top_feats = ", ".join(f"{feat} (-{drop:.4f})"
                                  for feat, drop in zip(imp["feature"].head(5), imp[f"mrr@{TOP_K}_drop"].head(5)))
            print(f"[IMPORTANCE] top-5 MRR@{TOP_K} drop: {top_feats} -> {imp_path}")

    print(json.dumps({k: v for k, v in report.items() if k != "features"}, indent=2))
    print(f"[EVAL] {len(errors)} of {int(rr['has_truth'].sum())} entries with a true reference not ranked first "
          f"(missing from features: {int(rr['missing_candidates'].sum())}) -> {out / f'errors_{partition}.csv'}")
    print(f"[LOG] appended -> {out / 'experiment_log.csv'}")
    return report


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=f"MRR@{TOP_K} evaluation.")
    add_data_arguments(parser)
    parser.add_argument("--model-file", default=str(MODEL_PATH))
    parser.add_argument("--partition", default="test", choices=("train", "valid", "test"))
    parser.add_argument("--out-dir", default=str(PREDICTIONS_DIR / "evaluation"))
    parser.add_argument("--run-name", default="", help="label recorded in experiment_log.csv (e.g. 'E6_hgb')")
    parser.add_argument("--no-importance", action="store_true", help="skip MRR@5 permutation feature importance")
    parser.add_argument("--strict", action="store_true",
                        help="fail if any split publication or labeled entry is missing from features")
    args = parser.parse_args(argv)
    features = args.features or DEFAULT_PATHS.feature_run()
    evaluate(features, args.splits, args.model_file, args.partition, args.out_dir, args.labels,
             args.strict, args.run_name, compute_importance=not args.no_importance)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
