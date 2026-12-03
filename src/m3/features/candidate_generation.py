"""Selected-publication Cartesian pairs for the Milestone 3 pipeline."""
import pandas as pd

KEY = ['arxiv_id', 'citation_key']
RKEY = ['arxiv_id', 'ref_arxiv_id']
SPLITS = {'train', 'valid', 'test'}
BIB_METADATA = ('title', 'authors', 'year', 'doi', 'journal', 'url', 'entry_type', 'eprint', 'archiveprefix')

def require(df, cols, name):
    missing = set(cols) - set(df.columns)
    if missing: raise ValueError(f'{name}: missing {sorted(missing)}; actual={list(df.columns)}')


def publication_coverage(bibtex, references):
    counts = pd.concat([
        bibtex.groupby('arxiv_id', observed=True).size().rename('n_bibtex'),
        references.groupby('arxiv_id', observed=True).size().rename('n_references'),
    ], axis=1).fillna(0).astype('int64')
    counts['expected_pairs'] = counts['n_bibtex'] * counts['n_references']
    return counts


def keys(df, cols, name):
    require(df, cols, name)
    for col in cols:
        bad = ~df[col].map(lambda v: isinstance(v, str) and bool(v) and v == v.strip())
        if bad.any(): raise ValueError(f'{name}: invalid {col}: {df.loc[bad, cols].head().to_dict("records")}')
    if df.duplicated(cols).any(): raise ValueError(f'{name}: duplicate keys {cols}')

def alias(df, target, choices):
    present = [c for c in [target, *choices] if c in df.columns]
    if not present: raise ValueError(f'Missing {target}; actual={list(df.columns)}')
    for c in present[1:]:
        if not df[present[0]].astype('string').fillna('').equals(df[c].astype('string').fillna('')):
            raise ValueError(f'Conflicting columns {present}')
    return df.drop(columns=present[1:]).rename(columns={present[0]: target})

def clean_labels(df, source, null_is_no_match=False):
    df = alias(df.copy(), 'groundtruth_arxiv_id', ['ground_truth_arxiv_id','ground_truth','matched_arxiv_id','target_arxiv_id','ref_arxiv_id','reference_arxiv_id'])
    keys(df, KEY, source)
    g = df['groundtruth_arxiv_id']
    if not g.map(lambda v: pd.isna(v) or isinstance(v,str)).all(): raise ValueError(f'{source}: target IDs must be strings')
    g = g.astype('string').str.strip().replace('', pd.NA)
    df['groundtruth_arxiv_id'] = g
    status_col = next((c for c in ['label_status','status'] if c in df), None)
    if status_col:
        s = df[status_col].astype('string').str.lower().str.strip().str.replace('-', '_').str.replace(' ', '_')
        s = s.replace({'match':'matched','nomatch':'no_match','unmatched':'no_match','unknown':'unlabeled','pending':'unlabeled','not_labeled':'unlabeled','unlabelled':'unlabeled'})
        if not s.isin(['matched','no_match','unlabeled']).all(): raise ValueError(f'{source}: unknown status values {s.unique().tolist()}')
    else:
        if g.isna().any() and not null_is_no_match:
            raise ValueError(f'{source}: null ground truth without label_status. Confirm with Person 2; use --null-means-no-match only if null rows are confirmed no-match.')
        s = pd.Series('matched', index=df.index).mask(g.isna(), 'no_match')
    if ((s.eq('matched') & g.isna()) | (~s.eq('matched') & g.notna())).any(): raise ValueError(f'{source}: status/ground truth conflict')
    df['label_status'] = s
    df['label_source'] = source
    return df[KEY + ['groundtruth_arxiv_id','label_status','label_source']]

def prepare(bib, ref, manual, auto, splits, null_is_no_match=False):
    ref = alias(ref.copy(), 'ref_arxiv_id', ['reference_arxiv_id'])
    keys(bib, KEY, 'bibtex'); keys(ref, RKEY, 'references'); keys(splits,['arxiv_id'],'splits')
    require(splits,['partition'],'splits')
    if not splits.partition.isin(SPLITS).all(): raise ValueError('partition must be train/valid/test')
    if set(splits.partition) != SPLITS: raise ValueError('All three partitions must exist')
    manual = clean_labels(manual, 'manual', null_is_no_match)
    auto = clean_labels(auto, 'automatic', null_is_no_match)
    if set(manual.arxiv_id) & set(auto.arxiv_id): raise ValueError('Manual and automatic publication pools overlap')
    labels = pd.concat([manual,auto], ignore_index=True)
    keys(labels, KEY, 'labels')
    selected = set(splits.arxiv_id)
    if not selected <= set(labels.arxiv_id): raise ValueError('Selected publication lacks label records')
    if not set(labels.arxiv_id) <= selected: raise ValueError('Label publications missing from splits')
    if not selected <= set(bib.arxiv_id): raise ValueError('Selected publication missing from BibTeX')
    bib = bib[bib.arxiv_id.isin(selected)].copy(); ref = ref[ref.arxiv_id.isin(selected)].copy()
    entries = bib[KEY].merge(splits[['arxiv_id','partition']], on='arxiv_id', validate='many_to_one')
    if len(labels.merge(entries[KEY],on=KEY)) != len(labels): raise ValueError('Labels contain unknown citation keys; reconcile with unified M2 table')
    entries = entries.merge(labels,on=KEY,how='left',validate='one_to_one')
    entries['label_status'] = entries.label_status.fillna('unlabeled')
    sources = labels[['arxiv_id','label_source']].drop_duplicates().set_index('arxiv_id').label_source
    entries['label_source'] = entries.arxiv_id.map(sources)
    entries['candidate_count'] = entries.arxiv_id.map(ref.groupby('arxiv_id').size()).fillna(0).astype('int64')
    matched = entries.loc[entries.label_status.eq('matched'), KEY+['groundtruth_arxiv_id']]
    check = matched.merge(ref[RKEY],left_on=['arxiv_id','groundtruth_arxiv_id'],right_on=RKEY,how='left',indicator=True)
    if check['_merge'].ne('both').any(): raise ValueError(f'Ground truth not in candidate set: {check.loc[check._merge.ne("both"),KEY+["groundtruth_arxiv_id"]].head().to_dict("records")}')
    if (entries.label_source.eq('automatic') & entries.label_status.eq('unlabeled')).any(): raise ValueError('Automatic publications must have labels for all entries')
    return bib, ref, entries

def pair_frames(bib,ref):
    # Only IDs + actual metadata; no ground truth or partition in X construction.
    bcols = KEY + [c for c in BIB_METADATA if c in bib]
    rcols = RKEY + [c for c in ['ref_title','ref_authors','ref_submission_date'] if c in ref]
    b = bib[bcols].rename(columns={c:'bib_'+c for c in bcols if c not in KEY})
    r = ref[rcols]
    groups = {p:g for p,g in r.groupby('arxiv_id',sort=False)}
    for pub, block in b.groupby('arxiv_id',sort=False):
        if pub not in groups: continue
        # Chunk by BibTeX rows, preserving all reference candidates.
        other = groups[pub]; step = max(1, 32768 // len(other))
        for i in range(0,len(block),step): yield block.iloc[i:i+step].merge(other,on='arxiv_id',how='inner')

def write_pairs(bib,ref,entries,path):
    import pyarrow as pa
    import pyarrow.parquet as pq
    # Derive stable types from full selected input, not a possibly all-null batch.
    b = bib[KEY + [c for c in BIB_METADATA if c in bib]].rename(columns={c:'bib_'+c for c in BIB_METADATA})
    r = ref[RKEY+[c for c in ['ref_title','ref_authors','ref_submission_date'] if c in ref]]
    bs=pa.Schema.from_pandas(b,preserve_index=False); rs=pa.Schema.from_pandas(r,preserve_index=False)
    schema=pa.schema([*bs,*[f for f in rs if f.name!='arxiv_id']])
    count=0
    with pq.ParquetWriter(path,schema,compression='snappy') as w:
        for frame in pair_frames(bib,ref):
            w.write_table(pa.Table.from_pandas(frame,schema=schema,preserve_index=False)); count+=len(frame)
    expected=int(entries.candidate_count.sum())
    if count!=expected: raise ValueError(f'Candidate count mismatch: {count} != {expected}')
    return count
