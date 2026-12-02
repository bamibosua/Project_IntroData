"""Train-only title TF-IDF and per-pair cosine similarity."""

import numpy as np
import pandas as pd


class TitleTfidf:
    def __init__(self, titles, normalize):
        self.normalize = normalize
        # [THÊM] Mỗi tiêu đề chuẩn hóa xuất hiện một lần trong corpus train.
        documents = sorted({title for value in titles if (title := normalize(value))})
        self.document_count = len(documents)
        self.vectorizer = None
        if documents:
            from sklearn.feature_extraction.text import TfidfVectorizer

            self.vectorizer = TfidfVectorizer(
                tokenizer=str.split, token_pattern=None, lowercase=False,
                dtype=np.float32, norm='l2',
            )
            self.vectorizer.fit(documents)

    def score(self, left_titles, right_titles):
        result = np.full(len(left_titles), np.nan, dtype=np.float32)
        if self.vectorizer is None or not len(result):
            return result

        # Transform distinct titles once per batch; sparse dot product gives cosine after L2 normalization.
        codes, titles = pd.factorize(np.asarray([*left_titles, *right_titles], dtype=object))
        vectors = self.vectorizer.transform(titles)
        left_indices, right_indices = np.split(codes, 2)
        nonempty = vectors.getnnz(axis=1) > 0
        valid = nonempty[left_indices] & nonempty[right_indices]
        left = vectors[left_indices[valid]]
        right = vectors[right_indices[valid]]
        scores = np.asarray(left.multiply(right).sum(axis=1)).ravel()
        result[valid] = np.clip(scores, 0.0, 1.0)
        return result
