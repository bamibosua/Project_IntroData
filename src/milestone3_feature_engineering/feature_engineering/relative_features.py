"""Candidate-relative features on complete BibTeX entry groups."""

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc

ENTRY_KEYS = ['arxiv_id', 'citation_key']


def complete_entry_batches(batches):
    """Keep the last group across chunks so every emitted group is complete."""
    pending = []
    pending_key = None
    emitted = set()
    for batch in batches:
        if not len(batch):
            continue
        left, right = [batch.column(key) for key in ENTRY_KEYS]
        changes = pc.or_(pc.not_equal(left[:-1], left[1:]), pc.not_equal(right[:-1], right[1:]))
        boundaries = np.flatnonzero(changes.to_numpy(zero_copy_only=False)) + 1
        first_key = (left[0].as_py(), right[0].as_py())
        if first_key != pending_key:
            if first_key in emitted:
                raise ValueError(f'Candidates for {first_key} must be contiguous')
            emitted.add(first_key)
        for index in boundaries:
            key = (left[int(index)].as_py(), right[int(index)].as_py())
            if key in emitted:
                raise ValueError(f'Candidates for {key} must be contiguous')
            emitted.add(key)
        if len(boundaries):
            stop = int(boundaries[-1])
            yield pa.Table.from_batches([*pending, batch.slice(0, stop)])
            pending = [batch.slice(stop)]
        else:
            if first_key != pending_key and pending:
                yield pa.Table.from_batches(pending)
                pending = []
            pending.append(batch)
        pending_key = (left[-1].as_py(), right[-1].as_py())
    if pending:
        yield pa.Table.from_batches(pending)


def _rank_and_gap(score, keys):
    group = score.groupby(keys, sort=False)
    rank = group.rank(method='min', ascending=False)
    maximum = group.transform('max')
    is_top = score.eq(maximum)
    top_count = is_top.groupby(keys, sort=False).transform('sum')
    # Ties compare to the other equally good candidate, giving a gap of zero.
    runner_up = score.mask(is_top).groupby(keys, sort=False).transform('max')
    best_other = maximum.mask(is_top & top_count.eq(1), runner_up)
    return rank, score - best_other


def add_relative_features(frame):
    # [THÊM] Xếp hạng trên toàn bộ ứng viên trước khi ghép nhãn hoặc lấy mẫu.
    keys = [frame[key] for key in ENTRY_KEYS]
    title = frame['title_char_trigram_dice']
    author = frame['author_surname_containment']
    frame['title_similarity_rank'], frame['title_score_gap_to_best_other'] = _rank_and_gap(title, keys)
    frame['author_similarity_rank'], frame['author_score_gap_to_best_other'] = _rank_and_gap(author, keys)
    frame['title_score_relative_mean'] = title - title.groupby(keys, sort=False).transform('mean')
    frame['candidate_count'] = frame['ref_arxiv_id'].groupby(keys, sort=False).transform('size')
    return frame
