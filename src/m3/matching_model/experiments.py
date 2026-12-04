"""Supplementary experiments anchored directly to the final trained matcher (`matcher.joblib`).

Compares the final tuned model side-by-side against `title_char_trigram_dice` (rule baseline),
`logreg` (linear + median imputation), `hgb` (sklearn GBDT), and `final_fillna0` (ablation of
native NaN handling) on the exact same feature set and partition:

  1. Missing-Field Stress Matrix: degrades metadata fields one group at a time (setting feature
     values to NaN and availability flags to 0, mirroring `build_features.py`) and reports MRR@5
     and delta vs. the full-metadata main result.
  2. No-Match Rejection & Confidence Calibration: evaluates how well each model's top-1 score
     separates `matched` entries from `no_match` entries (ROC-AUC, PR-AUC, best F1, score margin).
  3. Weak-Supervision & Auto-Selection Strategy: compares `manual_only` (0 auto pubs) vs.
     `top10pct_auto` (top 10% highest match-rate auto pubs, per instructor Q&A) vs. the final
     model (`random` auto sample) using the exact same model, params, and features, evaluated on
     full MRR@5, manual-only MRR@5, log-loss, no-title stress MRR@5, and no-match F1.

Usage (from repository root):
    python -m src.m3.matching_model.experiments --partition test --strict
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from sklearn.metrics import average_precision_score, log_loss, precision_recall_curve, roc_auc_score

try:
    from src.m3.paths import DEFAULT_PATHS, MODEL_PATH, PREDICTIONS_DIR, SPLITS_PATH
except ImportError:
    from m3.paths import DEFAULT_PATHS, MODEL_PATH, PREDICTIONS_DIR, SPLITS_PATH

from .common import (
    ENTRY_KEYS,
    LABEL_COLUMN,
    SOURCE_COLUMN,
    TOP_K,
    attach_labels,
    attach_partition,
    check_coverage,
    design_matrix,
    fit_on_partition,
    labeled,
    load_dataset,
    load_feature_data,
    load_labels,
    load_splits,
    load_table,
    mrr_report,
    sorted_for_groups,
)
from .config import MAX_AUTO_TRAIN_PUBS
from .train import add_data_arguments

# Each scenario: (feature columns masked to NaN, availability flags set to 0)
MASK_SCENARIOS: dict[str, tuple[list[str], list[str]]] = {
    "1_full_main": ([], []),
    "2_no_id": (
        ["arxiv_id_match", "doi_match_ref_arxiv", "eprint_arxiv_id_match", "bib_arxiv_id_ambiguous"],
        ["arxiv_id_available"],
    ),
    "3_no_year": (
        ["year_abs_diff", "year_signed_diff", "year_within_one", "year_abs_diff_arxiv", "key_year_abs_diff"],
        ["years_available"],
    ),
    "4_no_authors": (
        [
            "author_surname_jaccard", "author_surname_containment", "first_author_match",
            "author_initials_overlap", "first_author_initials_match", "author_surname_order_overlap",
            "author_count_ratio", "author_initials_jaccard", "author_similarity_rank",
            "author_score_gap_to_best_other", "key_author_match",
        ],
        ["authors_available"],
    ),
    "5_no_title": (
        [
            "title_exact", "title_token_jaccard", "title_token_containment", "title_char_trigram_dice",
            "title_length_ratio", "title_word_bigram_jaccard", "title_tfidf_cosine",
            "title_similarity_rank", "title_score_gap_to_best_other", "title_score_relative_mean",
            "key_title_hint_match",
        ],
        ["title_available"],
    ),
    "6_no_title_no_id": (
        [
            "title_exact", "title_token_jaccard", "title_token_containment", "title_char_trigram_dice",
            "title_length_ratio", "title_word_bigram_jaccard", "title_tfidf_cosine",
            "title_similarity_rank", "title_score_gap_to_best_other", "title_score_relative_mean",
            "key_title_hint_match", "arxiv_id_match", "doi_match_ref_arxiv", "eprint_arxiv_id_match",
            "bib_arxiv_id_ambiguous",
        ],
        ["title_available", "arxiv_id_available"],
    ),
}


def _mask_dataframe(eval_df: pd.DataFrame, scenario_name: str) -> pd.DataFrame:
    nan_cols, zero_flags = MASK_SCENARIOS[scenario_name]
    degraded = eval_df.copy()
    for col in nan_cols:
        if col in degraded.columns:
            degraded[col] = np.nan
    for col in zero_flags:
        if col in degraded.columns:
            degraded[col] = 0
    return degraded


def _select_top10pct_auto_train_pubs(splits_path, features_path, splits: dict[str, list[str]]) -> tuple[list[str], list[str]]:
    """Return (manual_train_pubs, top10pct_auto_train_pubs) sorted by highest match_rate."""
    train_pubs = set(splits.get("train", []))
    auto_set = set(splits.get("auto", []))
    manual_pubs = sorted(p for p in train_pubs if p not in auto_set)
    auto_pubs = sorted(p for p in train_pubs if p in auto_set)
    if not auto_pubs:
        return manual_pubs, []

    k_top = max(1, int(round(0.10 * len(auto_pubs))))
    sp_path = Path(splits_path)
    if sp_path.suffix.lower() in (".parquet", ".csv"):
        tbl = load_table(sp_path)
        if {"arxiv_id", "partition", "label_source", "n_matched", "n_labeled_entries"}.issubset(tbl.columns):
            sub = tbl[(tbl["partition"] == "train") & (tbl["label_source"].isin(["auto", "automatic"]))].copy()
            if not sub.empty:
                sub["_rate"] = sub["n_matched"].astype(float) / sub["n_labeled_entries"].clip(lower=1).astype(float)
                sub = sub.sort_values(["_rate", "n_matched", "arxiv_id"], ascending=[False, False, True])
                return manual_pubs, sub["arxiv_id"].astype(str).head(k_top).tolist()

    # Fallback: derive match_rate from V2 entry_index.parquet
    idx_path = Path(features_path) / "entry_index.parquet"
    if Path(features_path).is_dir() and idx_path.is_file():
        ei = pd.read_parquet(
            idx_path,
            columns=["arxiv_id", "partition", "label_source", "label_status"],
            filters=[("partition", "=", "train")],
        )
        sub = ei[ei["label_source"].isin(["auto", "automatic"])]
        if not sub.empty:
            stats = sub.assign(_m=(sub["label_status"] == "matched").astype(int)).groupby("arxiv_id").agg(
                n_matched=("_m", "sum"), n_labeled=("_m", "count"),
            )
            stats["_rate"] = stats["n_matched"] / stats["n_labeled"].clip(lower=1)
            stats = stats.sort_values(["_rate", "n_matched"], ascending=[False, False])
            return manual_pubs, stats.index.astype(str).tolist()[:k_top]

    return manual_pubs, auto_pubs[:k_top]


def _eval_regime(
    regime_name: str,
    scorer,
    eval_df: pd.DataFrame,
    deg_no_title: pd.DataFrame,
    deg_no_title_no_id: pd.DataFrame,
    features: list[str],
    expected,
    n_manual_pubs: int,
    n_auto_pubs: int,
    n_train_rows: int | None,
) -> dict:
    X_full = design_matrix(eval_df, features)
    probs = scorer.score(X_full)
    rep = mrr_report(eval_df, probs, TOP_K, expected)
    ll = None if getattr(scorer, "is_ranker", False) else round(
        float(log_loss(eval_df[LABEL_COLUMN].to_numpy(), probs, labels=[0, 1])), 6
    )
    rep_nt = mrr_report(deg_no_title, scorer.score(design_matrix(deg_no_title, features)), TOP_K, expected)
    rep_ntni = mrr_report(deg_no_title_no_id, scorer.score(design_matrix(deg_no_title_no_id, features)), TOP_K, expected)
    rej = _entry_rejection_metrics(eval_df, probs, regime_name)
    return {
        "regime": regime_name,
        "train_manual_pubs": n_manual_pubs,
        "train_auto_pubs": n_auto_pubs,
        "train_labeled_rows": n_train_rows,
        f"MRR@{TOP_K}": round(float(rep[f"MRR@{TOP_K}"]), 4),
        f"MRR@{TOP_K}_manual": round(float(rep[f"MRR@{TOP_K}_manual"]), 4) if rep.get(f"MRR@{TOP_K}_manual") is not None else None,
        "hit@1": round(float(rep["hit@1"]), 4),
        "eval_logloss": ll,
        "no_title_MRR@5": round(float(rep_nt[f"MRR@{TOP_K}"]), 4),
        "no_title_no_id_MRR@5": round(float(rep_ntni[f"MRR@{TOP_K}"]), 4),
        "nomatch_F1": rej["best_F1"],
    }


def _baseline_scores(df: pd.DataFrame) -> tuple[str, np.ndarray] | tuple[None, None]:
    for col in ("title_char_trigram_dice", "title_token_jaccard"):
        if col in df.columns:
            return col, df[col].fillna(-1.0).to_numpy(dtype=np.float64)
    return None, None


def _entry_rejection_metrics(eval_df: pd.DataFrame, scores: np.ndarray, model_label: str) -> dict:
    tmp = eval_df[ENTRY_KEYS + [LABEL_COLUMN]].copy()
    tmp["score"] = scores
    tmp = tmp.sort_values(ENTRY_KEYS + ["score"], ascending=[True, True, False], kind="stable")
    grouped = tmp.groupby(ENTRY_KEYS, sort=False)
    has_match = grouped[LABEL_COLUMN].max().astype(int)
    top1 = grouped["score"].first()
    tmp["_pos"] = grouped.cumcount()
    top2 = tmp.loc[tmp["_pos"] == 1].set_index(ENTRY_KEYS)["score"].reindex(has_match.index).fillna(0.0)
    margin = top1 - top2

    y_true = has_match.to_numpy()
    s1 = top1.to_numpy()
    n_pos = int(y_true.sum())
    n_neg = int(len(y_true) - n_pos)
    if n_pos == 0 or n_neg == 0:
        return {
            "model": model_label,
            "entries_matched": n_pos,
            "entries_no_match": n_neg,
            "ROC_AUC": None,
            "PR_AUC": None,
            "best_F1": None,
            "best_threshold": None,
            "precision_at_best": None,
            "recall_at_best": None,
            "mean_top1_matched": round(float(top1[has_match == 1].mean()), 4) if n_pos else None,
            "mean_top1_no_match": round(float(top1[has_match == 0].mean()), 4) if n_neg else None,
            "mean_margin_matched": round(float(margin[has_match == 1].mean()), 4) if n_pos else None,
            "mean_margin_no_match": round(float(margin[has_match == 0].mean()), 4) if n_neg else None,
        }

    prec, rec, thr = precision_recall_curve(y_true, s1)
    f1s = np.where((prec[:-1] + rec[:-1]) > 0, 2.0 * prec[:-1] * rec[:-1] / (prec[:-1] + rec[:-1]), 0.0)
    best_i = int(np.argmax(f1s))
    return {
        "model": model_label,
        "entries_matched": n_pos,
        "entries_no_match": n_neg,
        "ROC_AUC": round(float(roc_auc_score(y_true, s1)), 4),
        "PR_AUC": round(float(average_precision_score(y_true, s1)), 4),
        "best_F1": round(float(f1s[best_i]), 4),
        "best_threshold": round(float(thr[best_i]), 4),
        "precision_at_best": round(float(prec[best_i]), 4),
        "recall_at_best": round(float(rec[best_i]), 4),
        "mean_top1_matched": round(float(top1[has_match == 1].mean()), 4),
        "mean_top1_no_match": round(float(top1[has_match == 0].mean()), 4),
        "mean_margin_matched": round(float(margin[has_match == 1].mean()), 4),
        "mean_margin_no_match": round(float(margin[has_match == 0].mean()), 4),
    }


def run_experiments(
    features_path,
    splits_path,
    model_file=MODEL_PATH,
    partition: str = "valid",
    compare_models: list[str] | None = None,
    out_dir=PREDICTIONS_DIR / "extra",
    labels_path=None,
    max_auto_train: int = MAX_AUTO_TRAIN_PUBS,
    seed: int = 42,
    strict: bool = False,
) -> dict:
    bundle = joblib.load(model_file)
    features: list[str] = list(bundle["features"])
    final_name = f"final_{bundle['model']}"
    final_fset = bundle.get("feature_set", "custom")

    splits = load_splits(splits_path)
    labels = load_labels(labels_path) if labels_path else None
    comp = [m for m in (compare_models if compare_models is not None else ["hgb", "logreg"]) if m]

    # Load train + requested partition once using the exact feature columns of the final model.
    parts_needed = ("train", partition) if comp else (partition,)
    df = load_dataset(
        features_path, splits_path, labels_path, parts_needed,
        max_auto_train if comp else None, seed, required_features=features,
    )
    expected = check_coverage(df, splits, labels, partition, strict=strict, features_path=features_path)
    eval_df = sorted_for_groups(labeled(df[df["partition"] == partition]))
    if eval_df.empty:
        raise ValueError(f"No labeled rows in partition '{partition}'")

    scorers: dict[str, object] = {final_name: bundle["scorer"]}
    for m in comp:
        label = m if m not in scorers else f"{m}_default"
        scorers[label] = fit_on_partition(df, m, None, features, "train", seed)

    # Keep only the small manual-train subset and free the 3,000-pub train DataFrame before loading top-10% auto.
    train_part = df[df["partition"] == "train"]
    manual_train_df = (
        train_part[train_part[SOURCE_COLUMN] == "manual"].copy()
        if not train_part.empty
        else pd.DataFrame()
    )
    del df, train_part

    # --- Experiment 1: Missing-Field Stress Matrix (anchored to 1_full_main) ---
    stress_rows = []
    full_mrr_by_model: dict[str, float] = {}
    for sc_name, (nan_cols, zero_flags) in MASK_SCENARIOS.items():
        degraded = eval_df.copy()
        for col in nan_cols:
            if col in degraded.columns:
                degraded[col] = np.nan
        for col in zero_flags:
            if col in degraded.columns:
                degraded[col] = 0
        X_deg = design_matrix(degraded, features)

        # Single-feature rule baseline
        base_col, base_sc = _baseline_scores(degraded)
        if base_col is not None and base_sc is not None:
            rep_b = mrr_report(degraded, base_sc, TOP_K, expected)
            mrr_b = float(rep_b[f"MRR@{TOP_K}"])
            if sc_name == "1_full_main":
                full_mrr_by_model["title_baseline"] = mrr_b
            stress_rows.append({
                "scenario": sc_name, "model": "title_baseline",
                f"MRR@{TOP_K}": round(mrr_b, 4),
                f"delta_vs_full": round(mrr_b - full_mrr_by_model["title_baseline"], 4),
                "hit@1": round(float(rep_b["hit@1"]), 4),
                f"hit@{TOP_K}": round(float(rep_b[f"hit@{TOP_K}"]), 4),
                f"MRR@{TOP_K}_manual": round(float(rep_b[f"MRR@{TOP_K}_manual"]), 4) if rep_b.get(f"MRR@{TOP_K}_manual") is not None else None,
            })

        # Trained ML models
        for m_name, sc in scorers.items():
            rep = mrr_report(degraded, sc.score(X_deg), TOP_K, expected)
            mrr_v = float(rep[f"MRR@{TOP_K}"])
            if sc_name == "1_full_main":
                full_mrr_by_model[m_name] = mrr_v
            stress_rows.append({
                "scenario": sc_name, "model": m_name,
                f"MRR@{TOP_K}": round(mrr_v, 4),
                f"delta_vs_full": round(mrr_v - full_mrr_by_model[m_name], 4),
                "hit@1": round(float(rep["hit@1"]), 4),
                f"hit@{TOP_K}": round(float(rep[f"hit@{TOP_K}"]), 4),
                f"MRR@{TOP_K}_manual": round(float(rep[f"MRR@{TOP_K}_manual"]), 4) if rep.get(f"MRR@{TOP_K}_manual") is not None else None,
            })

        # Native-NaN vs fillna(0) ablation on the exact final model
        X_zero = np.nan_to_num(X_deg, nan=0.0)
        rep_z = mrr_report(degraded, bundle["scorer"].score(X_zero), TOP_K, expected)
        mrr_z = float(rep_z[f"MRR@{TOP_K}"])
        z_name = f"{final_name}_fillna0"
        if sc_name == "1_full_main":
            full_mrr_by_model[z_name] = mrr_z
        stress_rows.append({
            "scenario": sc_name, "model": z_name,
            f"MRR@{TOP_K}": round(mrr_z, 4),
            f"delta_vs_full": round(mrr_z - full_mrr_by_model[z_name], 4),
            "hit@1": round(float(rep_z["hit@1"]), 4),
            f"hit@{TOP_K}": round(float(rep_z[f"hit@{TOP_K}"]), 4),
            f"MRR@{TOP_K}_manual": round(float(rep_z[f"MRR@{TOP_K}_manual"]), 4) if rep_z.get(f"MRR@{TOP_K}_manual") is not None else None,
        })

    stress_df = pd.DataFrame(stress_rows)
    pivot_mrr = stress_df.pivot(index="scenario", columns="model", values=f"MRR@{TOP_K}")
    col_order = [c for c in [final_name, f"{final_name}_fillna0", *comp, "title_baseline"] if c in pivot_mrr.columns]
    pivot_mrr = pivot_mrr[col_order]

    # --- Experiment 2: No-Match Rejection & Confidence Calibration ---
    X_full = design_matrix(eval_df, features)
    rej_rows = []
    for m_name, sc in scorers.items():
        if getattr(sc, "is_ranker", False):
            continue
        rej_rows.append(_entry_rejection_metrics(eval_df, sc.score(X_full), m_name))
    base_col, base_sc = _baseline_scores(eval_df)
    if base_col is not None and base_sc is not None:
        rej_rows.append(_entry_rejection_metrics(eval_df, base_sc, "title_baseline"))
    rej_df = pd.DataFrame(rej_rows)
    if not rej_df.empty and "title_baseline" in set(rej_df["model"]):
        base_f1 = rej_df.loc[rej_df["model"] == "title_baseline", "best_F1"].iloc[0]
        if base_f1 is not None and pd.notna(base_f1):
            rej_df["delta_F1_vs_baseline"] = (rej_df["best_F1"] - float(base_f1)).round(4)

    # --- Experiment 3: Weak-Supervision & Auto-Selection Strategy ---
    deg_nt = _mask_dataframe(eval_df, "5_no_title")
    deg_ntni = _mask_dataframe(eval_df, "6_no_title_no_id")
    manual_train_pubs, top10_auto_pubs = _select_top10pct_auto_train_pubs(splits_path, features_path, splits)

    sel_rows = []
    # 3a. Manual-only (0 auto pubs)
    if manual_train_df.empty and manual_train_pubs:
        raw_m = load_feature_data(features_path, ("train",), pubs=manual_train_pubs, required_features=features)
        if labels is not None:
            raw_m = attach_labels(raw_m, labels)
        manual_train_df = attach_partition(raw_m, splits)
    if not manual_train_df.empty and len(labeled(manual_train_df)):
        sc_manual = fit_on_partition(manual_train_df, bundle["model"], bundle.get("params", {}), features, "train", seed)
        sel_rows.append(_eval_regime(
            "1_manual_only", sc_manual, eval_df, deg_nt, deg_ntni, features, expected,
            len(manual_train_pubs), 0, int(len(labeled(manual_train_df))),
        ))

    # 3b. Top-10% highest-match-rate auto pubs + all manual pubs (per instructor Q&A)
    if top10_auto_pubs:
        top10_pubs = sorted(set(manual_train_pubs) | set(top10_auto_pubs))
        raw_top10 = load_feature_data(features_path, ("train",), pubs=top10_pubs, required_features=features)
        if labels is not None:
            raw_top10 = attach_labels(raw_top10, labels)
        top10_df = attach_partition(raw_top10, splits)
        if not top10_df.empty and len(labeled(top10_df)):
            sc_top10 = fit_on_partition(top10_df, bundle["model"], bundle.get("params", {}), features, "train", seed)
            sel_rows.append(_eval_regime(
                "2_top10pct_auto", sc_top10, eval_df, deg_nt, deg_ntni, features, expected,
                len(manual_train_pubs), len(top10_auto_pubs), int(len(labeled(top10_df))),
            ))

    # 3c. Current final model (random auto sample + all manual pubs)
    total_auto_train = len(set(splits.get("train", [])) & set(splits.get("auto", [])))
    used_auto = bundle.get("max_auto_train")
    n_auto_final = total_auto_train if (not used_auto or used_auto <= 0) else min(int(used_auto), total_auto_train)
    sel_rows.append(_eval_regime(
        f"3_random_main ({final_name})", bundle["scorer"], eval_df, deg_nt, deg_ntni, features, expected,
        len(manual_train_pubs), n_auto_final, bundle.get("train_labeled_rows"),
    ))
    sel_df = pd.DataFrame(sel_rows)

    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    stress_path = out / f"missing_field_stress_{partition}.csv"
    rej_path = out / f"nomatch_rejection_{partition}.csv"
    sel_path = out / f"auto_selection_study_{partition}.csv"
    summary_path = out / f"extra_experiments_{partition}.json"

    stress_df.to_csv(stress_path, index=False)
    rej_df.to_csv(rej_path, index=False)
    sel_df.to_csv(sel_path, index=False)
    summary = {
        "partition": partition,
        "final_model": bundle["model"],
        "feature_set": final_fset,
        "n_features": len(features),
        "final_params": bundle.get("params", {}),
        "missing_field_pivot_MRR5": pivot_mrr.to_dict(),
        "nomatch_rejection": rej_df.to_dict(orient="records"),
        "auto_selection_study": sel_df.to_dict(orient="records"),
    }
    summary_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")

    print(f"\n=== [EXP 1] MISSING-FIELD STRESS MATRIX ({partition}, {final_fset}, MRR@{TOP_K}) ===")
    print(pivot_mrr.to_string())
    print(f"\n=== [EXP 2] NO-MATCH REJECTION & CONFIDENCE CALIBRATION ({partition}, {final_fset}) ===")
    print(rej_df.to_string(index=False))
    print(f"\n=== [EXP 3] AUTO-LABEL SELECTION STRATEGY ({partition}, {final_fset}) ===")
    print(sel_df.to_string(index=False))
    print(f"\n[SAVED] {stress_path}\n[SAVED] {rej_path}\n[SAVED] {sel_path}\n[SAVED] {summary_path}")
    return summary


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Supplementary robustness & no-match rejection experiments.")
    add_data_arguments(parser)
    parser.add_argument("--model-file", default=str(MODEL_PATH),
                        help="final trained matcher .joblib (anchors the main result)")
    parser.add_argument("--partition", default="valid", choices=("valid", "test"))
    parser.add_argument("--compare-models", default="hgb,logreg",
                        help="comma-separated baseline models trained on the same feature set (empty to skip)")
    parser.add_argument("--max-auto-pubs", type=int, default=MAX_AUTO_TRAIN_PUBS)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--out-dir", default=str(PREDICTIONS_DIR / "extra"))
    parser.add_argument("--strict", action="store_true")
    args = parser.parse_args(argv)
    features = args.features or DEFAULT_PATHS.feature_run()
    comp = [m.strip() for m in args.compare_models.split(",") if m.strip()]
    run_experiments(
        features, args.splits, args.model_file, args.partition, comp,
        args.out_dir, args.labels, args.max_auto_pubs, args.seed, args.strict,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
