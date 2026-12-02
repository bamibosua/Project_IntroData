"""Run Person 3 pipeline: validation -> candidates -> numeric X/y -> train analysis."""
import argparse
from contextlib import ExitStack
from pathlib import Path
from datetime import datetime
from itertools import chain
import json
import sys
from tempfile import TemporaryDirectory
from time import sleep

import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from src.m3_paths import CLEANED_DIR, FEATURES_DIR, LABELS_DIR, feature_inputs, input_signature
from src.milestone3_feature_engineering.feature_engineering.build_features import (
    BATCH_SIZE, FEATURE_COLUMNS, FEATURE_SCHEMA, FEATURE_SETS, feature_frame, normalize_feature_title,
)
from src.milestone3_feature_engineering.feature_engineering.candidate_generation import KEY, prepare, require, write_pairs
from src.milestone3_feature_engineering.feature_engineering.feature_analysis import analyze_training_file
from src.milestone3_feature_engineering.feature_engineering.relative_features import complete_entry_batches
from src.milestone3_feature_engineering.feature_engineering.tfidf_features import TitleTfidf

LABEL_COLS=['partition','groundtruth_arxiv_id','label_status','label_source']

def attach_labels(features,entries):
    if list(entries.index.names) != KEY:
        entries = entries.set_index(KEY)[LABEL_COLS]
    out = features.join(entries, on=KEY, how='left', validate='many_to_one')
    if out.partition.isna().any(): raise ValueError('Candidate has no entry_index record')
    out['label']=pd.Series(pd.NA,index=out.index,dtype='Int8')
    m=out.label_status.eq('matched'); n=out.label_status.eq('no_match')
    out.loc[m,'label']=out.loc[m,'ref_arxiv_id'].eq(out.loc[m,'groundtruth_arxiv_id']).astype('int8')
    out.loc[n,'label']=0
    return out

def publish_feature_file(staging, destination):
    # VS Code can briefly hold a file handle while loading a snapshot on Windows.
    for attempt in range(5):
        try:
            staging.replace(destination)
            return
        except PermissionError:
            if attempt == 4:
                raise
            sleep(0.2)


def pipeline(input_dir, output_dir, null_is_no_match=False, *, labels_dir=None):
    # [THÊM] Đọc trực tiếp bảng Người 1 và Người 2 đã xuất vào thư mục chung.
    labels_dir = input_dir if labels_dir is None else labels_dir
    paths = feature_inputs(input_dir, labels_dir)
    signature = input_signature(paths)
    split_summary = labels_dir / 'split_summary.json'
    if split_summary.is_file():
        metadata = json.loads(split_summary.read_text(encoding='utf-8'))
        expected = metadata.get('cleaned_inputs')
        if expected is not None and expected != input_signature(paths[:2]):
            raise ValueError('Labels were produced from different cleaned tables. Run labeling on the current inputs.')
    data = []
    for path in paths:
        print(f'[INPUT] {path}', flush=True)
        frame = pd.read_parquet(path)
        print(f'  rows={len(frame):,}; columns={frame.columns.tolist()}', flush=True)
        data.append(frame)
    if input_signature(paths) != signature:
        raise ValueError('M3 inputs changed while reading them. Retry after the upstream stage is finished.')
    bib,ref,entries=prepare(*data,null_is_no_match=null_is_no_match)
    del data
    require(bib,['title','authors','year','doi','journal','url'],'bibtex');require(ref,['ref_title','ref_authors','ref_submission_date'],'references')
    # [THÊM] Fit một lần từ title của các publication thuộc train; dùng lại cho cả ba split.
    train_pubs = set(entries.loc[entries.partition.eq('train'), 'arxiv_id'])
    tfidf = TitleTfidf(chain(
        bib.loc[bib.arxiv_id.isin(train_pubs), 'title'],
        ref.loc[ref.arxiv_id.isin(train_pubs), 'ref_title'],
    ), normalize_feature_title)
    print(f'[TF-IDF] {tfidf.document_count:,} distinct train titles', flush=True)
    # Unique run directory: no stale output or silent overwrite. COMPLETE is written last.
    output_dir.mkdir(parents=True,exist_ok=True)
    run=output_dir/('run_'+datetime.now().strftime('%Y%m%d_%H%M%S_%f'));run.mkdir()
    # Keep the three model splits together under this run.
    features_dir = run / 'features'
    features_dir.mkdir()
    print(f'[OUTPUT] {run}',flush=True)
    entries.to_parquet(run/'entry_index.parquet',index=False)
    print(f'[CANDIDATES] {int(entries.candidate_count.sum()):,} expected',flush=True)
    count=write_pairs(bib,ref,entries,run/'candidate_pairs_clean.parquet')
    del bib, ref
    # Index the entry labels once and reuse the lookup across feature batches.
    entry_labels = entries.set_index(KEY)[LABEL_COLS]
    schema = pa.schema(
        [*FEATURE_SCHEMA, *(pa.field(key, pa.string()) for key in LABEL_COLS), pa.field('label', pa.int8())],
        metadata=FEATURE_SCHEMA.metadata,
    )
    totals={p:{'pairs':0,'positive':0,'negative':0,'unlabeled':0} for p in ['train','valid','test']}
    live_path = run / 'feature.parquet'
    print(f'[FEATURE VIEW] {live_path}', flush=True)
    positive_keys = []
    with TemporaryDirectory(prefix='.feature-write-', dir=run) as working:
        staging = Path(working)
        preview = staging / 'preview.parquet'
        complete = staging / 'complete.parquet'
        with ExitStack() as stack:
            writers = {
                partition: stack.enter_context(
                    pq.ParquetWriter(features_dir / f'{partition}_features.parquet', schema, compression='snappy')
                )
                for partition in totals
            }
            combined = stack.enter_context(pq.ParquetWriter(complete, schema, compression='snappy'))
            pairs = stack.enter_context(pq.ParquetFile(run / 'candidate_pairs_clean.parquet'))
            batches = complete_entry_batches(pairs.iter_batches(batch_size=BATCH_SIZE))
            for i, batch in enumerate(batches):
                f = attach_labels(feature_frame(batch, tfidf), entry_labels)
                full_batch = pa.Table.from_pandas(f, schema=schema, preserve_index=False)
                combined.write_table(full_batch)

                # Close each preview before replacing the visible Parquet file.
                pq.write_table(full_batch, preview, compression='snappy')
                try:
                    publish_feature_file(preview, live_path)
                except PermissionError:
                    print(f'[FEATURE VIEW] {live_path.name} is open. Refresh will retry next batch.', flush=True)

                positive_keys.extend(map(tuple, f.loc[f.label.eq(1).fillna(False), KEY].itertuples(index=False, name=None)))
                for partition, group in f.groupby('partition', sort=False):
                    writers[partition].write_table(pa.Table.from_pandas(group, schema=schema, preserve_index=False))
                    t = totals[partition]
                    t['pairs'] += len(group)
                    t['positive'] += int(group.label.eq(1).sum())
                    t['negative'] += int(group.label.eq(0).sum())
                    t['unlabeled'] += int(group.label.isna().sum())
                if i % 10 == 0:
                    print(f'[FEATURES] {sum(t["pairs"] for t in totals.values()):,}/{count:,}', flush=True)

        expected = set(map(tuple, entries.loc[entries.label_status.eq('matched'), KEY].itertuples(index=False, name=None)))
        if len(positive_keys) != len(expected) or set(positive_keys) != expected:
            raise ValueError('Invalid positive labels')
        if sum(t['pairs'] for t in totals.values()) != count:
            raise ValueError('Feature row count mismatch')
        try:
            publish_feature_file(complete, live_path)
        except PermissionError:
            # Preserve the complete file if a viewer keeps the preview locked.
            fallback = run / 'feature_complete.parquet'
            complete.rename(fallback)
            print(f'[FEATURE VIEW] Close the open preview. Complete file: {fallback}', flush=True)
        else:
            print(f'[FEATURE VIEW] Complete file: {live_path}', flush=True)
    pub_counts=entries[['arxiv_id','partition','label_source']].drop_duplicates().groupby(['partition','label_source']).size().reset_index(name='publications').to_dict('records')
    stats={'candidate_pairs':count,'entries':len(entries),'entries_without_candidates':int(entries.candidate_count.eq(0).sum()),'feature_count':len(FEATURE_COLUMNS),'partition_counts':totals,'publication_counts':pub_counts}
    stats['input_files'] = signature
    stats['feature_set_sizes'] = {name: len(columns) for name, columns in FEATURE_SETS.items()}
    stats['tfidf_train_documents'] = tfidf.document_count
    stats['analysis'] = analyze_training_file(
        features_dir / 'train_features.parquet', run / 'analysis',
        candidates=run / 'candidate_pairs_clean.parquet',
    )
    (run/'pipeline_statistics.json').write_text(json.dumps(stats,indent=2),encoding='utf8')
    (run/'COMPLETE').write_text('OK\n',encoding='utf8')
    print(json.dumps(stats,indent=2));print(f'[DONE] {run}',flush=True)
    return run

def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input', type=Path, help='Legacy directory containing all five inputs')
    parser.add_argument('--cleaned-dir', type=Path, help='Cleaning output directory')
    parser.add_argument('--labels-dir', type=Path, help='Labeling output directory')
    parser.add_argument('--output', type=Path, default=FEATURES_DIR)
    parser.add_argument(
        '--null-means-no-match', action='store_true',
        help='Use only if every explicit null target row is a confirmed no-match.',
    )
    args = parser.parse_args(argv)
    if args.input is not None and (args.cleaned_dir is not None or args.labels_dir is not None):
        parser.error('--input cannot be combined with --cleaned-dir or --labels-dir')
    pipeline(
        args.input or args.cleaned_dir or CLEANED_DIR, args.output, args.null_means_no_match,
        labels_dir=args.input or args.labels_dir or LABELS_DIR,
    )


if __name__ == '__main__':
    main()
