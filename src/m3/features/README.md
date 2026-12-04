# Milestone 3 — Feature Sets and Calculations

Each row describes a pair consisting of a BibTeX entry and a candidate reference from the same citing paper. The pipeline exports 39 feature columns across sets E1–E7. A `null` value means the feature could not be calculated. The meaning of `0` depends on the feature. It can indicate two different IDs, identical years, or a flag that is off. [Feature calculation code](build_features.py)

## 1. Feature sets E1–E7

[feature_selection.py](feature_selection.py) defines the columns in each set. The pipeline writes those lists to the Parquet metadata under `m3_feature_sets` so the model can select the corresponding columns.

| Set | Features | Composition |
| --- | ---: | --- |
| E1 | 31 | Original feature set used for comparison. |
| E2 | 15 | E3 excludes title length ratio, arXiv ID matching from DOI, signed year difference, and the title hint from the citation key. |
| E3 | 19 | Reduced subset of E1. |
| E4 | 20 | E3 plus TF-IDF. |
| E5 | 25 | E3 plus six candidate-relative features. |
| E6 | 26 | E3 plus TF-IDF and six candidate-relative features. This is the default. |
| E7 | 27 | E6 plus `eprint_arxiv_id_match`. |

### 1.1. Features by set

Each row represents one feature column in the Parquet files. A ✓ marks a feature included in the set. A dash (–) marks an excluded feature. See Section 2 for the formulas and return values.

| Feature | Group | E1 | E2 | E3 | E4 | E5 | E6 | E7 |
| --- | --- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `title_exact` | Title | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| `title_token_jaccard` | Title | ✓ | – | – | – | – | – | – |
| `title_token_containment` | Title | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| `title_char_trigram_dice` | Title | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| `title_length_ratio` | Title | ✓ | – | ✓ | ✓ | ✓ | ✓ | ✓ |
| `title_word_bigram_jaccard` | Title | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| `title_tfidf_cosine` | Title | – | – | – | ✓ | – | ✓ | ✓ |
| `author_surname_jaccard` | Authors | ✓ | – | – | – | – | – | – |
| `author_surname_containment` | Authors | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| `first_author_match` | Authors | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| `author_initials_overlap` | Authors | ✓ | – | – | – | – | – | – |
| `first_author_initials_match` | Authors | ✓ | – | – | – | – | – | – |
| `author_surname_order_overlap` | Authors | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| `author_count_ratio` | Authors | ✓ | – | – | – | – | – | – |
| `author_initials_jaccard` | Authors | ✓ | – | – | – | – | – | – |
| `arxiv_id_match` | arXiv ID, DOI, and year | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| `doi_match_ref_arxiv` | arXiv ID, DOI, and year | ✓ | – | ✓ | ✓ | ✓ | ✓ | ✓ |
| `eprint_arxiv_id_match` | arXiv ID, DOI, and year | – | – | – | – | – | – | ✓ |
| `bib_arxiv_id_ambiguous` | arXiv ID, DOI, and year | ✓ | – | – | – | – | – | – |
| `year_abs_diff` | arXiv ID, DOI, and year | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| `year_signed_diff` | arXiv ID, DOI, and year | ✓ | – | ✓ | ✓ | ✓ | ✓ | ✓ |
| `year_within_one` | arXiv ID, DOI, and year | ✓ | – | – | – | – | – | – |
| `year_abs_diff_arxiv` | arXiv ID, DOI, and year | ✓ | – | – | – | – | – | – |
| `ref_year_conflict` | arXiv ID, DOI, and year | ✓ | – | – | – | – | – | – |
| `bib_year_from_doi` | arXiv ID, DOI, and year | ✓ | – | – | – | – | – | – |
| `ref_year_from_arxiv` | arXiv ID, DOI, and year | ✓ | – | – | – | – | – | – |
| `key_author_match` | Citation key hints | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| `key_title_hint_match` | Citation key hints | ✓ | – | ✓ | ✓ | ✓ | ✓ | ✓ |
| `key_year_abs_diff` | Citation key hints | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| `title_available` | Availability flags | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| `authors_available` | Availability flags | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| `years_available` | Availability flags | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| `arxiv_id_available` | Availability flags | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| `title_similarity_rank` | Candidate-relative features | – | – | – | – | ✓ | ✓ | ✓ |
| `author_similarity_rank` | Candidate-relative features | – | – | – | – | ✓ | ✓ | ✓ |
| `title_score_gap_to_best_other` | Candidate-relative features | – | – | – | – | ✓ | ✓ | ✓ |
| `author_score_gap_to_best_other` | Candidate-relative features | – | – | – | – | ✓ | ✓ | ✓ |
| `title_score_relative_mean` | Candidate-relative features | – | – | – | – | ✓ | ✓ | ✓ |
| `candidate_count` | Candidate-relative features | – | – | – | – | ✓ | ✓ | ✓ |
| **Total features** | | **31** | **15** | **19** | **20** | **25** | **26** | **27** |

All seven sets share 15 features. E4 adds TF-IDF to E3, E5 adds six candidate-relative features to E3, and E6 includes both additions. E7 adds `eprint_arxiv_id_match` to E6.

## 2. Feature calculations

### 2.1. Title

Title comparisons use normalized text. Normalization preserves Greek characters, so `\alpha` and `α` can match, and `α` and `β` remain distinct.

| Feature | Calculation | Return value | Use and limitations |
| --- | --- | --- | --- |
| `title_exact` | Compares the full normalized title strings. | `1` if identical, `0` if different, and `null` if either title is missing. | Easy to interpret when titles are clean. A small wording difference can reduce the score to `0`. |
| `title_token_jaccard` | Counts shared unique words and divides by the number of unique words across both titles. | `0` to `1`. Returns `1` for identical word sets and `null` if either set is empty. | Used in E1. Word order has no effect, and each distinct word has equal weight. |
| `title_token_containment` | Counts shared unique words and divides by the size of the smaller word set. | `0` to `1`. Returns `1` when every word in the smaller set appears in the larger set and `null` if either set is empty. | Useful for shortened titles. A short, generic title can also score `1`, so the length ratio can provide context. |
| `title_char_trigram_dice` | Computes the Sørensen–Dice coefficient on sets of consecutive three-character sequences. It divides twice the number of shared trigrams by the sum of the two set sizes. | `0` to `1`. Returns `null` if either title has fewer than three characters. | Tolerates minor spelling errors. Titles on similar topics can share many trigrams. |
| `title_length_ratio` | Divides the shorter normalized title length by the longer one. | Greater than `0` and at most `1`. Returns `null` if either title is missing. | Captures large differences in length. Unrelated titles can have the same length. |
| `title_word_bigram_jaccard` | Divides the number of shared adjacent word pairs by the number of distinct adjacent word pairs across both titles. | `0` to `1`. Returns `null` if either title has fewer than two words. | Captures local word order. Shortening a title can lower the score. |
| `title_tfidf_cosine` | Computes cosine similarity between the two title TF-IDF vectors. The vocabulary and weights are fitted on titles from `train`. | `0` to `1`. Returns `null` if either title has no word in the training vocabulary. | Gives more weight to rare words. The same fitted vocabulary and weights are used for `valid` and `test`. |

**Shortened title example.** `Deep Learning` and `Deep Learning for Image Recognition` have a Jaccard score of `2/5 = 0.4` and a containment score of `2/2 = 1`. Both words in the short title appear in the long title.

**Spelling error example.** `Learning` has six trigrams and `Learnig` has five. They share `lea`, `ear`, `arn`, and `rni`, giving a Dice score of `2 × 4 / (6 + 5) ≈ 0.727`.

### 2.2. Authors

| Feature | Calculation | Return value | Use and limitations |
| --- | --- | --- | --- |
| `author_surname_jaccard` | Divides the number of shared surnames by the number of distinct surnames across both lists. | `0` to `1`. Returns `null` if either surname set is empty. | Detects shared surnames. Shortened author lists can lower the score. |
| `author_surname_containment` | Divides the number of shared surnames by the size of the smaller surname set. | `0` to `1`. Returns `null` if either surname set is empty. | Useful when BibTeX lists only some of the authors. A single common surname can produce a high score. |
| `first_author_match` | Compares the first parsed surname from each list. | `1` if the surnames match, `0` if they differ, and `null` if either surname is unavailable. | Works when the first author remains in the same position. Different authors can share a surname. |
| `author_initials_overlap` | Counts surnames for which at least one pair of given names or initials is compatible, then divides by the smaller number of parsed surname groups. | `0` to `1`. Returns `null` if either side has no parseable names. | Useful when one side abbreviates given names. Different authors can share a surname and initials. |
| `first_author_initials_match` | Compares the first authors' surnames and given names or initials. | `1` if compatible, `0` if incompatible, and `null` if either first author cannot be parsed. | Adds given-name evidence to the surname comparison. Its quality depends on accurate name parsing. |
| `author_surname_order_overlap` | Counts surnames that match at the same position and divides by the length of the shorter surname list, after removing markers such as `et al.`. | `0` to `1`. Returns `null` if either list has fewer than two surnames. | Uses author order. Reordering authors or omitting names from the middle of a list can reduce the score. |
| `author_count_ratio` | Divides the smaller number of authors with parsed surnames by the larger number. | Greater than `0` and at most `1`. Returns `null` if either side has no parsed surnames. | Captures differences in author list length, including shortened lists. |
| `author_initials_jaccard` | Counts surname groups with compatible given names or initials and divides by the sum of the two group counts minus the compatible count. | `0` to `1`. Returns `null` if either side has no parseable names. | The score falls when the lists contain many different surnames. |

### 2.3. arXiv ID, DOI, and year

The BibTeX year comes from the year field, with the arXiv DOI as a fallback. The candidate year comes from `ref_submission_date` when it can be parsed, with the arXiv ID as a fallback.

| Feature | Calculation | Return value | Use and limitations |
| --- | --- | --- | --- |
| `arxiv_id_match` | Extracts arXiv IDs from the BibTeX DOI, URL, journal, title, and eprint fields. Checks the citation key only when those fields yield no ID. Compares the unique extracted ID with the normalized candidate ID. | `1` for matching IDs, `0` for different valid IDs, and `null` if a valid ID is unavailable on either side. | A strong signal when the source ID is reliable. Conflicting BibTeX IDs make the comparison unavailable. |
| `doi_match_ref_arxiv` | Extracts the ID from a `bib_doi` in the form `10.48550/arXiv.…` and compares it with `ref_arxiv_id`. | `1` for matching IDs, `0` for different valid IDs, and `null` if either ID is unavailable. | Works with an arXiv ID on the reference side. The BibTeX ID comes specifically from the DOI. |
| `eprint_arxiv_id_match` | Extracts an arXiv ID from `bib_eprint` and compares it with `ref_arxiv_id`. If `bib_archiveprefix` is `arXiv`, the eprint value is normalized as an arXiv ID. If the prefix is missing, eprint must contain an explicit arXiv identifier. | `1` for matching IDs, `0` for different valid IDs, and `null` if either ID is unavailable. | Used in E7. It provides a separate score when identifier sources disagree. |
| `bib_arxiv_id_ambiguous` | Checks whether the BibTeX entry yields multiple distinct arXiv IDs. | `1` if multiple IDs are found, `0` otherwise. | Flags conflicting identifiers. When the flag is `1`, `arxiv_id_match` is `null`. |
| `year_abs_diff` | Computes the absolute difference between the BibTeX year and the candidate year. | An integer of at least `0`, or `null` if either year is unavailable. | Nearby years support a match. A preprint and its published version can have different years. |
| `year_signed_diff` | Subtracts the candidate year from the BibTeX year. | A signed integer, or `null` if either year is unavailable. | Shows whether the BibTeX year is earlier than, equal to, or later than the candidate year. |
| `year_within_one` | Checks whether the absolute year difference is at most one year. | `1` for a difference of zero or one year, `0` for a larger difference, and `null` if either year is unavailable. | Captures a small gap between a preprint and a published version. |
| `year_abs_diff_arxiv` | Computes the absolute difference between the BibTeX year and the year derived from the candidate's arXiv ID. | A nonnegative integer, or `null` if either year is unavailable. | Uses the ID-derived year even when a candidate date is available. |
| `ref_year_conflict` | Compares the year from the candidate date with the year from its arXiv ID. | `1` if the years differ, `0` if they agree, and `null` if either source is unavailable. | Flags year discrepancies for review. |
| `bib_year_from_doi` | Tracks whether the arXiv DOI supplied the BibTeX year. | `1` if the original year was missing and the DOI supplied it, `0` otherwise. | Records the source of the year used in the comparison. |
| `ref_year_from_arxiv` | Tracks whether the candidate year came from its arXiv ID. | `1` if the ID supplied the year, `0` if the date supplied it or the year remains unknown. | Use with `years_available` to interpret a `0` value. |

### 2.4. Citation key hints

The pipeline extracts hints from structured citation keys such as `smith2020deep`.

| Feature | Calculation | Return value | Use and limitations |
| --- | --- | --- | --- |
| `key_author_match` | Compares the surname parsed from the key with the candidate's first author surname. | `1` if the surnames match, `0` if they differ, and `null` if either surname is unavailable. | A secondary signal because citation key conventions vary. |
| `key_title_hint_match` | Looks for the normalized word or phrase parsed from the key in the normalized candidate title. | `1` if found, `0` if absent, and `null` if the hint or title is unavailable. | Matches a whole word or phrase. |
| `key_year_abs_diff` | Computes the absolute difference between the year parsed from the key and the candidate year. | A nonnegative integer, or `null` if either year is unavailable. | The key provides a year hint. |

### 2.5. Availability flags

| Feature | Return value |
| --- | --- |
| `title_available` | `1` if both titles are usable after normalization, `0` otherwise. |
| `authors_available` | `1` if at least one surname can be parsed on both sides, `0` otherwise. |
| `years_available` | `1` if both years are available for comparison, `0` otherwise. |
| `arxiv_id_available` | `1` if both valid IDs are available for `arxiv_id_match`, `0` otherwise. |

### 2.6. Candidate-relative features

[relative_features.py](relative_features.py) calculates these features across all candidates for the same BibTeX entry before joining labels or sampling rows.

| Feature | Calculation | Return value |
| --- | --- | --- |
| `title_similarity_rank` | Ranks candidates by title trigram score in descending order. | An integer rank starting at `1`. Tied scores share a rank. Returns `null` for a missing score. |
| `author_similarity_rank` | Ranks candidates by author surname containment in descending order. | An integer rank starting at `1`. Tied scores share a rank. Returns `null` for a missing score. |
| `title_score_gap_to_best_other` | Subtracts the highest title trigram score among the other candidates from the current candidate's score. | A signed number, `0` if tied for the highest score, or `null` if a comparison score is unavailable. |
| `author_score_gap_to_best_other` | Subtracts the highest surname containment score among the other candidates from the current candidate's score. | A signed number, `0` if tied for the highest score, or `null` if a comparison score is unavailable. |
| `title_score_relative_mean` | Subtracts the mean of the available title trigram scores in the group from the current candidate's score. | A signed number, or `null` if the candidate has no score. |
| `candidate_count` | Counts all candidates for the BibTeX entry. | A positive integer in the pair table. Entries with `0` candidates are recorded in `entry_index.parquet`. |

## 3. Keys and metadata

| Field | Return value | Purpose |
| --- | --- | --- |
| `arxiv_id` | The citing paper's arXiv ID as a string. | Identifies the paper containing the BibTeX entry. |
| `citation_key` | The BibTeX entry's citation key as a string. | Identifies the BibTeX entry together with `arxiv_id`. |
| `ref_arxiv_id` | The candidate reference's arXiv ID as a string. | Identifies a candidate pair together with the other two keys. |
| `bib_cited_arxiv_id` | The unique arXiv ID found on the BibTeX side, or `null`. | Helps trace the ID extracted from the DOI, URL, or another BibTeX field. |
| `bib_doi_arxiv_year` | The preprint year derived from the arXiv DOI, or `null`. | Helps trace the source of the inferred year during review. |

The three keys and two diagnostic fields support data joins and output checks. The model selects feature columns from sets E1–E7.

See the [feature evaluation report](evaluate.md) for coverage, ROC-AUC, and comparisons across feature sets.
