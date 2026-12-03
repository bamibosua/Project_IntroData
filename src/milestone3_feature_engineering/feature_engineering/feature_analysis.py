"""Training-only feature analysis; separate manual from automatic labels."""
from collections import Counter
from itertools import combinations
from pathlib import Path
import sys
import numpy as np
import pandas as pd
import pyarrow.compute as pc
import pyarrow.parquet as pq
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from src.milestone3_feature_engineering.feature_engineering.build_features import ALL_FEATURE_COLUMNS
from src.milestone3_feature_engineering.feature_engineering.feature_selection import (
    EPRINT_ARXIV_ID_MATCH, IDENTIFIER_FEATURES, RELATIVE_COLUMNS, TFIDF_COLUMN,
)

LOWER_IS_MATCH={
    'year_abs_diff', 'year_abs_diff_arxiv', 'key_year_abs_diff',
    'title_similarity_rank', 'author_similarity_rank',
}
# Signed year difference and availability flags have no universal monotone direction.
NO_DIRECTION={'year_signed_diff','bib_year_from_doi','ref_year_from_arxiv','ref_year_conflict','bib_arxiv_id_ambiguous','title_available','authors_available','years_available','arxiv_id_available','candidate_count'}

def binary_auc(labels, values):
    # Average ranks give half credit to scores tied between a positive and negative.
    positive = labels.eq(1)
    count = int(positive.sum())
    ranks = values.rank(method='average')
    return float((ranks.loc[positive].sum() - count * (count + 1) / 2) / (count * (len(positive) - count)))


PAIR_KEYS = ['arxiv_id', 'citation_key', 'ref_arxiv_id']


def _write_initials_mismatches(suspects, candidates, output):
    fields = [*PAIR_KEYS, 'bib_authors', 'ref_authors']
    rows = pd.DataFrame(columns=fields)
    if suspects:
        keys = pd.concat(suspects, ignore_index=True)
        papers = keys.arxiv_id.unique().tolist()
        source = pq.read_table(candidates, columns=fields, filters=[('arxiv_id', 'in', papers)]).to_pandas()
        rows = keys.merge(source, on=PAIR_KEYS, validate='one_to_one')
        if len(rows) != len(keys):
            raise ValueError('Missing candidate metadata for initials diagnostics')
    rows.to_csv(Path(output) / 'first_author_initials_mismatches.csv', index=False)


def analyze_training_file(path, output, automatic_limit=200_000, *, candidates=None):
    """Analyze all manual rows and a deterministic sample of the automatic rows."""
    if automatic_limit < 1:
        raise ValueError('automatic_limit must be positive')
    with pq.ParquetFile(path) as parquet:
        rows = parquet.metadata.num_rows
        feature_names = [name for name in ALL_FEATURE_COLUMNS if name in parquet.schema_arrow.names]
        columns = [*feature_names, 'label', 'label_source']
        has_partition = 'partition' in parquet.schema_arrow.names
        scan_columns = [*columns, 'partition'] if has_partition else columns
        initials_fields = {'first_author_match', 'first_author_initials_match'}
        audit_initials = (candidates is not None and initials_fields.issubset(feature_names)
                          and set(PAIR_KEYS).issubset(parquet.schema_arrow.names))
        if audit_initials:
            scan_columns = [*scan_columns, *PAIR_KEYS]
        suspects = []
        rng = np.random.default_rng(42)
        chosen = np.sort(rng.choice(rows, size=min(rows, automatic_limit), replace=False))
        counts = Counter()
        parts = []
        offset = 0
        for batch in parquet.iter_batches(batch_size=32_768, columns=scan_columns):
            if has_partition and (pc.sum(pc.equal(batch.column('partition'), 'train')).as_py() or 0) != len(batch):
                raise ValueError('Feature analysis requires train rows only')
            sources, labels = batch.column('label_source'), batch.column('label')
            if audit_initials:
                # Tìm cặp đúng trùng họ tác giả đầu nhưng không khớp chữ cái đầu.
                selected = pc.and_(
                    pc.and_(pc.equal(sources, 'manual'), pc.equal(labels, 1)),
                    pc.and_(pc.equal(batch.column('first_author_match'), 1),
                            pc.equal(batch.column('first_author_initials_match'), 0)),
                )
                keys = batch.select(PAIR_KEYS).filter(selected)
                if len(keys):
                    suspects.append(keys.to_pandas())
            for source in ('manual', 'automatic'):
                group = pc.filter(labels, pc.equal(sources, source))
                for item in pc.value_counts(group).to_pylist():
                    counts[source, item['values']] += item['counts']
            end = offset + len(batch)
            lo, hi = chosen.searchsorted([offset, end])
            keep = pc.fill_null(pc.equal(sources, 'manual'), False).to_numpy(zero_copy_only=False).copy()
            keep[chosen[lo:hi] - offset] = True
            parts.append(batch.select(columns).take(np.flatnonzero(keep)).to_pandas())
            offset = end

    frame = pd.concat(parts, ignore_index=True) if parts else pd.DataFrame(columns=columns)
    full_counts = pd.DataFrame(
        [(source, label, pairs) for (source, label), pairs in counts.items()],
        columns=['label_source', 'label', 'pairs'],
    )
    analyze(frame, output, class_counts=full_counts)
    result = {'training_pairs': rows, 'analyzed_pairs': len(frame), 'automatic_limit': automatic_limit}
    if audit_initials:
        _write_initials_mismatches(suspects, candidates, output)
        result['manual_first_author_initials_mismatches'] = sum(map(len, suspects))
    return result


def write_identifier_analysis(frame, summary, output):
    identifiers = [name for name in IDENTIFIER_FEATURES if name in frame]
    if len(identifiers) < 2:
        return

    summary.loc[summary.feature.isin(identifiers)].to_csv(output / 'identifier_coverage.csv', index=False)
    results = []
    for source in ('manual', 'automatic'):
        group = frame.loc[frame.label_source.eq(source) & frame.label.notna(), identifiers]
        for left, right in combinations(identifiers, 2):
            left_present, right_present = group[left].notna(), group[right].notna()
            both = group.loc[left_present & right_present, [left, right]]
            # [THÊM] Spearman chỉ dùng cặp có điểm ở cả hai feature.
            rho = both[left].corr(both[right], method='spearman') if both.nunique().min() > 1 else None
            results.append({
                'label_source': source, 'feature_a': left, 'feature_b': right,
                'pairs_analyzed': len(group), 'pairs_with_both': len(both),
                'pairs_only_a': int((left_present & ~right_present).sum()),
                'pairs_only_b': int((right_present & ~left_present).sum()),
                'spearman': rho,
            })
    pd.DataFrame(results).to_csv(output / 'identifier_spearman.csv', index=False)


def analyze(frame, output, *, class_counts=None):
    if 'partition' in frame and not frame['partition'].eq('train').fillna(False).all():
        raise ValueError('Feature analysis requires train rows only')
    output=Path(output); output.mkdir(parents=True,exist_ok=True)
    feature_names = [name for name in ALL_FEATURE_COLUMNS if name in frame]
    stats=[]
    for source in ['manual','automatic']:
        d=frame.loc[frame.label_source.eq(source)&frame.label.notna()]
        positive_count = int(d.label.eq(1).sum())
        negative_count = len(d) - positive_count
        for f in feature_names:
            x=d[[f,'label']].dropna(); pos=x.loc[x.label.eq(1),f]; neg=x.loc[x.label.eq(0),f]
            auc=None
            if not pos.empty and not neg.empty and f not in NO_DIRECTION:
                auc=binary_auc(x.label, -x[f] if f in LOWER_IS_MATCH else x[f])
            coverage = len(x) / len(d) if len(d) else np.nan
            # [THÊM] Đọc AUC cùng độ phủ và xem riêng số cặp đúng/sai có điểm.
            adjusted_auc = 0.5 + coverage * (auc - 0.5) if auc is not None else None
            stats.append(dict(label_source=source,feature=f,coverage=coverage,n_analyzed=len(d),
                n_null=len(d) - len(x),n_zero=int(x[f].eq(0).sum()),
                n_positive=len(pos),n_negative=len(neg),positive_mean=pos.mean(),negative_mean=neg.mean(),auc=auc,
                positive_coverage=len(pos)/positive_count if positive_count else np.nan,
                negative_coverage=len(neg)/negative_count if negative_count else np.nan,
                coverage_adjusted_auc=adjusted_auc))
    summary=pd.DataFrame(stats); summary.to_csv(output/'feature_statistics.csv',index=False)
    if class_counts is None:
        class_counts = frame.groupby(['label_source','label'],dropna=False).size().rename('pairs').reset_index()
    class_counts.to_csv(output/'class_distribution.csv',index=False)
    write_identifier_analysis(frame, summary, output)
    manual=frame.loc[frame.label_source.eq('manual') & frame.label.notna()]
    for source in ['manual','automatic']:
        s=summary[summary.label_source.eq(source)].set_index('feature')
        if not s.coverage.notna().any(): continue
        fig,ax=plt.subplots(figsize=(10,11)); s.coverage.sort_values().mul(100).plot.barh(ax=ax);ax.set(xlabel='Comparable pairs (%)',title=f'Feature availability — train / {source}',xlim=(0,100));fig.tight_layout();fig.savefig(output/f'coverage_{source}.png',dpi=160);plt.close(fig)
        auc=s.auc.dropna().sort_values()
        if len(auc):
            fig,ax=plt.subplots(figsize=(10,9));auc.plot.barh(ax=ax);ax.axvline(.5,linestyle='--');ax.set(xlim=(0,1),xlabel='ROC-AUC (pair level)',title=f'Individual features — train / {source}');fig.tight_layout();fig.savefig(output/f'auc_{source}.png',dpi=160);plt.close(fig)
            fig, ax = plt.subplots(figsize=(9, 6))
            plotted = s.loc[auc.index]
            new = plotted.index.isin([TFIDF_COLUMN, EPRINT_ARXIV_ID_MATCH, *RELATIVE_COLUMNS])
            for mask, label in ((~new, 'Original features'), (new, 'New features')):
                if mask.any():
                    ax.scatter(plotted.loc[mask, 'coverage'] * 100, plotted.loc[mask, 'auc'], label=label)
            ax.axhline(0.5, color='gray', linestyle='--')
            ax.set(xlim=(-2, 102), ylim=(0, 1.03), xlabel='Coverage (%)',
                   ylabel='ROC-AUC on comparable pairs', title=f'ROC-AUC and coverage — train / {source}')
            ax.legend()
            fig.tight_layout()
            fig.savefig(output / f'auc_coverage_{source}.png', dpi=160)
            plt.close(fig)
    for f in ['title_token_jaccard','title_char_trigram_dice','author_surname_jaccard','year_abs_diff']:
        if f not in manual or manual[f].notna().sum()==0: continue
        fig,ax=plt.subplots(figsize=(8,5))
        for label,name in [(0,'Non-match'),(1,'Match')]:
            vals=manual.loc[manual.label.eq(label),f].dropna()
            if len(vals):
                if f=='year_abs_diff': vals=vals.clip(upper=20);bins=np.arange(-.5,21.5,1)
                else: bins=np.linspace(0,1,21)
                ax.hist(vals,bins=bins,weights=np.ones(len(vals))/len(vals),alpha=.55,label=name)
        ax.set(title=f'{f} — manual train',xlabel=f+(' (20 = 20+ years)' if f=='year_abs_diff' else ''),ylabel='Proportion within class');ax.legend();fig.tight_layout();fig.savefig(output/f'{f}.png',dpi=160);plt.close(fig)
    if not manual.empty:
        corr=manual[feature_names].corr(method='spearman');corr.to_csv(output/'manual_spearman.csv')
        fig,ax=plt.subplots(figsize=(13,12)); im=ax.imshow(corr,vmin=-1,vmax=1,cmap='coolwarm');ax.set_xticks(range(len(corr)),corr.columns,rotation=90,fontsize=7);ax.set_yticks(range(len(corr)),corr.index,fontsize=7);fig.colorbar(im,ax=ax,shrink=.7);ax.set_title('Spearman correlation — manual train');fig.tight_layout();fig.savefig(output/'manual_correlation.png',dpi=160);plt.close(fig)
    return summary

if __name__=='__main__':
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument('train_features', type=Path)
    parser.add_argument('--candidates', type=Path, help='Source candidates for the initials mismatch audit')
    parser.add_argument('--output', type=Path, default=Path('analysis'))
    args = parser.parse_args()
    analyze_training_file(args.train_features, args.output, candidates=args.candidates)
