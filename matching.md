---
title: "Project Milestone 3 — Reference Matching Pipeline"
short_title: "Milestone 3 — Matching"
label: m3-matching
description: "Match the extracted BibTeX entries against the crawled reference metadata with a full machine learning pipeline, evaluated with MRR@5."
---

# Objectives

In this milestone, students will apply machine learning techniques to a real matching problem: the citation entries extracted from the parsed text are linked with their external metadata. Concretely, the BibTeX entries produced in Milestone 2 must be matched to the correct arXiv IDs among the reference metadata crawled in Milestone 1 via the Semantic Scholar API [@semantic-scholar-api; @semantic-scholar-platform]. This practice mimics the real-world data science workflow of entity resolution with unstructured text processing, standardization, feature engineering, and matching algorithms assembled into a complete pipeline.

# Description

Students must perform a matching task between the standardized BibTeX entries of Milestone 2, whose unified form is the `bibtex` table described there, and the crawled reference metadata of the same publications, the `references` table described in Milestone 1. The goal is to identify, for each extracted BibTeX entry, the arXiv-keyed reference it corresponds to. The full data science pipeline is described below.

## Data Cleaning

Perform any additional text preprocessing required to facilitate the matching process, with steps such as lowercasing, stop-word removal, or specific tokenization for author names and titles.

## Data Labelling

Students need to create a ground truth dataset by labelling associations between the extracted BibTeX entries and the crawled references of each publication. The task is to identify, for each BibTeX entry, the reference it corresponds to: a single correct association per entry, and none when no crawled reference matches. Pairs exist inside a publication only, so an association pairs one entry with one reference of the same publication. Students are required to:

- Manually label references for at least **5 publications**. Each manually-labeled publication must have at least **20 labeled BibTeX entries**, its quantity $Q$, with at least 100 labeled entries across the pool.

- Implement automatic matching with classic tools such as regex or string similarity heuristics and label at least **10%** of the publications outside the manual pool. The automatic matcher labels every BibTeX entry of the publications it is applied to.

These publication counts are per-member quantities: a group of $k$ members holds at least $5*k$ manually labeled publications with at least $100*k$ labeled entries in total, while the minimum quantity $Q$ of a manually-labeled publication stays as given, since it is a per-publication floor rather than a pool size, and it applies to manually labeled publications only. Automatically matched publications carry no per-publication label count, since the matcher labels every BibTeX entry of the publications it is applied to. Automatic labeling is measured against the whole remaining pool: at least 10 percent of the publications outside the manual pool must be labeled automatically, and the automatic pool must in any case hold at least $2*k$ publications so that the split below can draw its automatically matched publications.

Labeled entries define the ground truth for training and evaluation: for each labeled entry, its row in the candidate matrix of the Data Modeling section is completed, one positive when a true reference exists and an all-negative row otherwise. The internal format for these labels is up to the students but must be clearly documented in the group's repository and presented in the poster.

## Feature Engineering

Students must first frame the matching task as a specific supervised learning problem such as classification, regression, recommendation, or ranking, which determines the input format such as entry-reference pairs, triplets, or candidate lists. Based on this chosen input format, students must perform feature engineering to construct reasonable features for the model. These features can range from simple string matching scores or embeddings to complex statistical features.

Students must justify the creation of each feature in the poster and the repository documentation, explaining the underlying idea. This insight and idea should be illustrated with appropriate data analysis.

**Note:** In this feature engineering phase, students are allowed to construct features based on hierarchies previously formed in Milestone 2.

## Data Modeling

The target of this problem is to match the BibTeX entries standardized in Milestone 2 with the associated references in the crawled metadata of the same publication.

If a publication has $m$ BibTeX entries and $n$ crawled references with arXiv IDs, its candidate space is an $m \times n$ binary matrix: row $i$ holds BibTeX entry $i$, column $j$ holds reference $j$, and cell $(i, j)$ carries a binary label that reads **yes** when entry $i$ corresponds to reference $j$ and **no** otherwise. Labeling is scoped to publications: the pools selected under Data Labelling contribute the labeled publications, and each labeled publication's matrix is completed *row-wise*, so every labeled entry carries exactly one yes cell holding its true reference when one exists while the remaining cells of its row are no. An entry with no true reference among the crawled references makes an entirely no-valued row. Unlabeled entries simply carry no rows.

The data split strategy is as follows:

- **Test Set:** Includes 1 publication from the manually labeled set and 1 publication from the automatically matched set.

- **Validation Set:** Includes 1 publication from the manually labeled set and 1 publication from the automatically matched set.

- **Training Set:** Consists of all remaining publications (the remaining manually labeled ones and the remaining automatically matched ones).

The one-publication counts of the Test and Validation sets are per-member quantities as well, so a group of $k$ members puts $k$ manually labeled and $k$ automatically matched publications into each of the two sets.

## Model Evaluation

Evaluate the trained model on the **Test set**, comprising the manually labeled and automatically matched publications defined above. For every labeled BibTeX entry, the model outputs a ranked list of the **top 5 candidate references**. Post-processing of the results is allowed.

The evaluation metric is **Mean Reciprocal Rank &#64;5, written MRR@5**.

$$\text{MRR@5} = \frac{1}{|Q|} \sum_{i=1}^{|Q|} \frac{1}{\text{rank}_i}$$

where $|Q|$ is the number of labeled BibTeX entries in the Test set, the same quantity $Q$ as in Data Labelling, and $\text{rank}_i$ is the position of the correct reference among the top-5 candidates of the $i$-th entry. If the correct reference does not appear among the five candidates, the score of that entry is **zero**.

# Requirement

Perform the full pipeline, covering cleaning, labelling, feature engineering, modeling, and evaluation, on the assigned publications. The matching results are published in the `predictions` table of the final Hugging Face dataset, specified in the Submission Format section. The table contains one row per BibTeX entry of each publication:

| **Column** | **Type** | **Content** |
|:---|:---|:---|
| arxiv_id | string, non-null | Publication the entry belongs to |
| partition | string, dictionary | `train`, `valid`, or `test` |
| citation_key | string, non-null | BibTeX entry name, its identifier |
| groundtruth_arxiv_id | string, nullable | The correct arXiv ID of the entry's true reference, when known |
| cand_1 to cand_5 | string, nullable | The model's ranked top-5 candidates: cand_1 best, cand_5 last |
*Columns of the predictions table*

**Important Note:** Only the publications that are used for the reference matching task, namely those in the Training, Validation, and Test sets, have rows in this table.

# Submission Format

## Final Data Submission (Hugging Face)

There is **no intermediate data submission** in this project. The final data submission happens in this milestone: the fully processed data is hosted as a public **Hugging Face dataset**, following the hosting instructions given by the Lab Instructors, and the dataset link is pasted via Moodle.

**Storage format: Parquet.** Publish the processed corpus as *sharded Parquet*, the Hub's standard dataset format which the viewer and the streaming backend read directly, in six tables with one unified, explicit schema. Keep the columns flat and primitive: one-level string lists for authors and revised dates are fine, while nested objects and serialized JSON blobs are not.

Milestones 1 and 2 already specified five of these tables beside the data they produce, and the predictions table below completes the set:

| **Table** | **Content** | **Described in** |
|:---|:---|:---|
| papers | the crawled paper metadata | Milestone 1 |
| references | the crawled reference metadata with one row per crawled reference and its citing paper, keeping the arXiv-keyed references only | Milestone 1 |
| elements | the parsed elements of all versions, deduplicated into one store | Milestone 2 |
| hierarchy | the per-version node-parent edges between elements | Milestone 2 |
| bibtex | the unified BibTeX entries after deduplication | Milestone 2 |
| predictions | the matching results with columns given below | this milestone |
*Tables of the published dataset and where their column specs live*

The dataset repository itself is simple:

    └── <dataset-repo>/
        ├── README.md
        └── data/
            ├── papers/
            ├── references/
            ├── elements/
            ├── hierarchy/
            ├── bibtex/
            └── predictions/

At the root, a **dataset card**, a `README.md` with YAML metadata, tells the Hub how the tables map to files:

**Dataset card metadata (README.md):**

```
---
configs:
- config_name: papers
  data_files:
  - split: train
    path: data/papers/*.parquet
- config_name: references
  data_files:
  - split: train
    path: data/references/*.parquet
- ...one config per table...
---
```

The working organization between milestones is up to each group, and Milestones 1 and 2 suggest what information to keep, since these tables are only the publishing format for the final submission. Avoid custom loading scripts: the filename patterns and the card above are all the Hub needs. **NO late submission is permitted**.

## Source Code

This milestone's code is committed to the same single public GitHub repository used in Milestones 1 and 2, continuing the cumulative history that documents the group's progress. The repository contains only source files such as Python files with the `.py` or `.ipynb` extensions and excludes data files, compiled executables, and other non-source materials, together with:

```
<group-repo>/
|-- src # folder containing the source code
|   |-- *.{py/ipynb}
|   |-- requirements.txt # To re-produce the environment
|-- README.md # Instructions on environment setup, code execution, feature and label documentation
```

This milestone is submitted via Moodle as a group: the poster file (see below) and the public links to the Hugging Face dataset and to the shared code repository. All the submissions above should be in the official language of your program.

## Poster and Poster Session

The final grading format is a **poster session**. Each group submits **one pptx file containing a single-page poster** in the form factor of **portrait A2** for review. The poster should present the group's selected pieces of work: those representing the *highest quality*, the *most outstanding* results, and the work the group believes makes it *distinct from the others*. Examples include the engineered features with their justification and analysis, the model and its MRR results, and notable statistics of the parsing and matching pipeline.

Upon acceptance of the review, the group **prints the poster** and **presents it at the final poster session**.

# Grading Criteria

Your grade is determined upon five main criteria as listed below:

- **ML Pipeline Implementation:** Correct implementation of cleaning, labeling, feature engineering, and modeling steps for reference matching.

- **Evaluation & Analysis:** Proper use of MRR, clear justification of features, and insightful analysis of the results, as presented in the poster and the repository documentation. Note that students using external-knowledge methods such as LLMs or pretrained models shall be judged in separation from the other students.

- **Dataset Schema:** The published Parquet dataset conforms to the table and column specification, ready for streaming.

- **Code Quality & Reproducibility:** Clean, runnable code with clear instructions.

- **Poster & Session:** Quality of the selected work, the single-page portrait A2 poster, and the poster session presentation.


---

# Bản dịch Tiếng Việt — Project Milestone 3: Reference Matching Pipeline

**Tiêu đề ngắn:** Milestone 3 — Matching (`m3-matching`)  
**Mô tả:** Khớp các mục BibTeX đã trích xuất với metadata tài liệu tham khảo đã thu thập bằng một pipeline học máy (machine learning) hoàn chỉnh, đánh giá bằng chỉ số MRR@5.

---

# Mục tiêu

Trong milestone này, sinh viên sẽ áp dụng các kỹ thuật học máy vào một bài toán khớp thực tế: các mục trích dẫn được rút trích từ văn bản đã phân tích sẽ được liên kết với metadata bên ngoài của chúng. Cụ thể, các mục BibTeX tạo ra ở Milestone 2 phải được khớp với đúng mã arXiv ID trong số các metadata tài liệu tham khảo đã crawl ở Milestone 1 thông qua Semantic Scholar API. Quy trình này mô phỏng luồng công việc khoa học dữ liệu thực tế về hợp nhất thực thể (entity resolution) kết hợp xử lý văn bản phi cấu trúc, chuẩn hóa, trích xuất đặc trưng và các thuật toán khớp thành một pipeline hoàn chỉnh.

---

# Mô tả

Sinh viên phải thực hiện bài toán khớp giữa các mục BibTeX đã chuẩn hóa ở Milestone 2 (dạng thống nhất là bảng `bibtex` được mô tả tại đó) và metadata tài liệu tham khảo đã crawl của chính các bài báo đó (bảng `references` được mô tả ở Milestone 1). Mục tiêu là xác định, cho mỗi mục BibTeX đã trích xuất, tài liệu tham khảo có khóa arXiv tương ứng với nó. Toàn bộ pipeline khoa học dữ liệu được mô tả dưới đây.

## Làm sạch dữ liệu (Data Cleaning)

Thực hiện mọi bước tiền xử lý văn bản bổ sung cần thiết để hỗ trợ quá trình khớp, chẳng hạn như chuyển về chữ thường, loại bỏ stop-word, hoặc tách từ (tokenization) chuyên biệt cho tên tác giả và tiêu đề.

## Gán nhãn dữ liệu (Data Labelling)

Sinh viên cần tạo một tập dữ liệu chuẩn (ground truth) bằng cách gán nhãn mối liên kết giữa các mục BibTeX đã trích xuất và các tài liệu tham khảo đã crawl của từng bài báo. Nhiệm vụ là xác định, cho mỗi mục BibTeX, tài liệu tham khảo tương ứng với nó: tối đa một liên kết đúng cho mỗi mục, và không có liên kết nào khi không có tài liệu tham khảo đã crawl nào khớp. Các cặp chỉ tồn tại bên trong cùng một bài báo, do đó một liên kết sẽ ghép một mục BibTeX với một tài liệu tham khảo của chính bài báo đó. Sinh viên được yêu cầu:

- Gán nhãn thủ công (manual labeling) các tài liệu tham khảo cho ít nhất **5 bài báo (publications)**. Mỗi bài báo được gán nhãn thủ công phải có ít nhất **20 mục BibTeX được gán nhãn**, gọi là số lượng $Q$, với tổng cộng ít nhất 100 mục được gán nhãn trên toàn nhóm bài đó.
- Cài đặt bộ khớp tự động bằng các công cụ cổ điển như regex hoặc heuristic đo độ tương đồng chuỗi và gán nhãn cho ít nhất **10%** số bài báo nằm ngoài tập thủ công. Bộ khớp tự động sẽ gán nhãn cho toàn bộ mọi mục BibTeX của những bài báo mà nó được áp dụng.

Các số lượng bài báo này tính theo **từng thành viên**: một nhóm gồm $k$ thành viên phải có ít nhất $5 \times k$ bài báo được gán nhãn thủ công với tổng cộng ít nhất $100 \times k$ mục được gán nhãn, trong khi mức sàn $Q \ge 20$ mục cho mỗi bài báo gán nhãn thủ công vẫn giữ nguyên vì đó là ngưỡng tối thiểu theo từng bài chứ không phải kích thước chung của tập (và chỉ áp dụng cho các bài gán nhãn thủ công). Các bài báo khớp tự động không bị ràng buộc số lượng nhãn tối thiểu trên từng bài vì bộ khớp tự động gán nhãn cho toàn bộ mục BibTeX của các bài đó. Tỷ lệ gán nhãn tự động được đo trên phần còn lại của tập dữ liệu: ít nhất 10% số bài báo ngoài tập thủ công phải được gán nhãn tự động, và tập tự động trong mọi trường hợp phải có ít nhất $2 \times k$ bài báo để bước chia dữ liệu bên dưới có thể lấy đủ các bài khớp tự động.

Các mục đã được gán nhãn tạo nên ground truth cho việc huấn luyện và đánh giá: với mỗi mục đã gán nhãn, dòng tương ứng của nó trong ma trận ứng viên ở mục Mô hình hóa dữ liệu sẽ được điền đầy đủ — một ô dương (positive) khi tồn tại tài liệu tham khảo đúng, và toàn bộ hàng đều âm (negative) trong trường hợp ngược lại. Định dạng nội bộ cho các nhãn này do sinh viên tự chọn nhưng phải được ghi tài liệu rõ ràng trong repository của nhóm và trình bày trên poster.

## Kỹ thuật đặc trưng (Feature Engineering)

Sinh viên trước hết phải định hình bài toán khớp dưới dạng một bài toán học có giám sát (supervised learning) cụ thể như phân loại (classification), hồi quy (regression), gợi ý (recommendation) hoặc xếp hạng (ranking) — điều này quyết định định dạng đầu vào như cặp mục–tài liệu tham khảo, bộ ba (triplets), hay danh sách ứng viên. Dựa trên định dạng đầu vào đã chọn, sinh viên thực hiện feature engineering để xây dựng các đặc trưng hợp lý cho mô hình. Các đặc trưng này có thể từ điểm khớp chuỗi đơn giản, embedding cho đến các đặc trưng thống kê phức tạp.

Sinh viên phải giải thích lý do tạo ra từng đặc trưng trên poster và trong tài liệu của repository, làm rõ ý tưởng đằng sau chúng. Các nhận định và ý tưởng này nên được minh họa bằng phân tích dữ liệu phù hợp.

**Lưu ý:** Trong giai đoạn feature engineering này, sinh viên được phép xây dựng đặc trưng dựa trên cấu trúc phân cấp (`elements`, `hierarchy`) đã tạo ở Milestone 2.

## Mô hình hóa dữ liệu (Data Modeling)

Mục tiêu của bài toán là khớp các mục BibTeX đã chuẩn hóa ở Milestone 2 với các tài liệu tham khảo tương ứng trong metadata đã crawl của cùng bài báo.

Nếu một bài báo có $m$ mục BibTeX và $n$ tài liệu tham khảo đã crawl có arXiv ID, không gian ứng viên của nó là một ma trận nhị phân $m \times n$: hàng $i$ là mục BibTeX thứ $i$, cột $j$ là tài liệu tham khảo thứ $j$, và ô $(i, j)$ mang nhãn nhị phân **yes** khi mục $i$ tương ứng với tài liệu tham khảo $j$ và **no** trong trường hợp ngược lại. Việc gán nhãn được giới hạn theo từng bài báo: các tập bài được chọn ở mục Gán nhãn dữ liệu đóng góp các bài báo có nhãn, và ma trận của từng bài có nhãn được điền *theo từng hàng*, sao cho mỗi mục đã gán nhãn có đúng một ô `yes` ứng với tài liệu tham khảo đúng (nếu có) và toàn bộ các ô còn lại trên hàng đó là `no`. Một mục không có tài liệu tham khảo đúng trong số các tài liệu đã crawl sẽ tạo thành một hàng toàn giá trị `no`. Các mục chưa được gán nhãn đơn giản là không có hàng nào.

Chiến lược chia dữ liệu như sau:

- **Tập Test:** Gồm 1 bài báo từ tập gán nhãn thủ công và 1 bài báo từ tập khớp tự động.
- **Tập Validation:** Gồm 1 bài báo từ tập gán nhãn thủ công và 1 bài báo từ tập khớp tự động.
- **Tập Training:** Gồm toàn bộ các bài báo còn lại (các bài gán nhãn thủ công còn lại và các bài khớp tự động còn lại).

Số lượng 1 bài báo của tập Test và Validation cũng tính theo **từng thành viên**, nên một nhóm $k$ thành viên sẽ đưa $k$ bài gán nhãn thủ công và $k$ bài khớp tự động vào mỗi tập (Test và Validation).

## Đánh giá mô hình (Model Evaluation)

Đánh giá mô hình đã huấn luyện trên **tập Test**, gồm các bài báo gán nhãn thủ công và khớp tự động đã định nghĩa ở trên. Với mỗi mục BibTeX đã gán nhãn, mô hình xuất ra danh sách xếp hạng gồm **5 tài liệu tham khảo ứng viên hàng đầu (top 5)**. Cho phép hậu xử lý (post-processing) kết quả.

Chỉ số đánh giá là **Mean Reciprocal Rank @5, viết là MRR@5**:

$$\text{MRR@5} = \frac{1}{|Q|} \sum_{i=1}^{|Q|} \frac{1}{\text{rank}_i}$$

trong đó $|Q|$ là số mục BibTeX đã gán nhãn trong tập Test (cùng đại lượng $Q$ ở mục Gán nhãn dữ liệu), và $\text{rank}_i$ là vị trí của tài liệu tham khảo đúng trong top-5 ứng viên của mục thứ $i$. Nếu tài liệu tham khảo đúng không xuất hiện trong 5 ứng viên hàng đầu, điểm của mục đó bằng **0**.

---

# Yêu cầu

Thực hiện đầy đủ pipeline gồm làm sạch, gán nhãn, kỹ thuật đặc trưng, mô hình hóa và đánh giá trên các bài báo được giao. Kết quả khớp được công bố trong bảng `predictions` của bộ dữ liệu Hugging Face cuối cùng, quy định ở mục Định dạng nộp bài. Bảng này gồm một dòng cho mỗi mục BibTeX của từng bài báo:

| **Cột** | **Kiểu** | **Nội dung** |
|:---|:---|:---|
| `arxiv_id` | string, non-null | Bài báo mà mục BibTeX thuộc về |
| `partition` | string, dictionary | `train`, `valid`, hoặc `test` |
| `citation_key` | string, non-null | Tên khóa của mục BibTeX (định danh của mục) |
| `groundtruth_arxiv_id` | string, nullable | Mã arXiv ID đúng của tài liệu tham khảo thật (khi biết) |
| `cand_1` đến `cand_5` | string, nullable | Top-5 ứng viên được mô hình xếp hạng: `cand_1` tốt nhất, `cand_5` cuối cùng |

**Lưu ý quan trọng:** Chỉ những bài báo được dùng cho tác vụ reference matching — tức những bài nằm trong tập Training, Validation và Test — mới có dòng trong bảng này.

---

# Định dạng nộp bài

## Nộp dữ liệu cuối cùng (Hugging Face)

Không có đợt nộp dữ liệu trung gian trong đồ án này. Đợt nộp dữ liệu cuối cùng diễn ra tại milestone này: toàn bộ dữ liệu đã xử lý được lưu trữ dưới dạng **Hugging Face dataset** công khai theo hướng dẫn của giảng viên hướng dẫn thực hành, và dán link dataset vào Moodle.

**Định dạng lưu trữ: Parquet.** Xuất bản toàn bộ dữ liệu đã xử lý dưới dạng *sharded Parquet* (định dạng chuẩn của Hub giúp trình xem và streaming backend đọc trực tiếp) trong sáu bảng với schema thống nhất, tường minh. Giữ các cột phẳng và kiểu nguyên thủy: danh sách chuỗi 1 cấp (cho `authors` và các ngày chỉnh sửa) là hợp lệ, còn object lồng nhau hoặc chuỗi JSON bọc bên trong là không hợp lệ.

Milestone 1 và 2 đã đặc tả năm bảng cùng dữ liệu của chúng, và bảng `predictions` hoàn thiện bộ sáu bảng:

| **Bảng** | **Nội dung** | **Đặc tả tại** |
|:---|:---|:---|
| `papers` | Metadata các bài báo đã crawl | Milestone 1 |
| `references` | Metadata các tài liệu tham khảo đã crawl (1 dòng/tài liệu tham khảo & bài trích dẫn, chỉ giữ các mục có arXiv ID) | Milestone 1 |
| `elements` | Các phần tử đã parse của mọi version, đã khử trùng lặp vào một kho chung | Milestone 2 |
| `hierarchy` | Các cạnh cha–con giữa các phần tử theo từng version | Milestone 2 |
| `bibtex` | Các mục BibTeX hợp nhất sau khi khử trùng lặp | Milestone 2 |
| `predictions` | Kết quả khớp với các cột nêu ở trên | Milestone 3 |

Cấu trúc repository của dataset rất đơn giản:

```text
└── <dataset-repo>/
    ├── README.md
    └── data/
        ├── papers/
        ├── references/
        ├── elements/
        ├── hierarchy/
        ├── bibtex/
        └── predictions/
```

Tại thư mục gốc, một **dataset card** (`README.md` có YAML metadata) chỉ cho Hub cách ánh xạ các bảng tới các file:

```yaml
---
configs:
- config_name: papers
  data_files:
  - split: train
    path: data/papers/*.parquet
- config_name: references
  data_files:
  - split: train
    path: data/references/*.parquet
- ...mỗi bảng một config...
---
```

Cách tổ chức dữ liệu làm việc giữa các milestone tùy thuộc từng nhóm; Milestone 1 và 2 đã gợi ý những thông tin cần giữ lại vì các bảng trên chỉ là định dạng xuất bản cuối cùng. Tránh dùng custom loading script: quy tắc đặt tên file và dataset card ở trên là tất cả những gì Hub cần. **KHÔNG chấp nhận nộp trễ**.

## Mã nguồn (Source Code)

Mã nguồn của milestone này được commit vào cùng một public GitHub repository duy nhất đã dùng ở Milestone 1 và 2, tiếp nối lịch sử phát triển của nhóm. Repository chỉ chứa mã nguồn (`.py`, `.ipynb`) và loại trừ file dữ liệu, file thực thi biên dịch cùng các tài nguyên không phải mã nguồn, với cấu trúc:

```text
<group-repo>/
|-- src # thư mục chứa mã nguồn
|   |-- *.{py/ipynb}
|   |-- requirements.txt # để tái lập môi trường
|-- README.md # hướng dẫn cài đặt môi trường, chạy code, tài liệu hóa feature và nhãn
```

Milestone này được nộp qua Moodle theo nhóm: file poster (xem bên dưới) cùng link công khai tới Hugging Face dataset và GitHub repository dùng chung. Mọi nội dung nộp đều phải dùng ngôn ngữ chính thức của chương trình học.

## Poster và Buổi báo cáo Poster

Hình thức chấm điểm cuối cùng là **poster session**. Mỗi nhóm nộp **1 file `.pptx` chứa một poster 1 trang duy nhất** khổ **A2 dọc (portrait A2)** để xét duyệt. Poster cần trình bày các phần tâm đắc nhất của nhóm: những kết quả chất lượng cao nhất, nổi bật nhất và điểm khác biệt của nhóm so với các nhóm khác. Ví dụ: các đặc trưng đã thiết kế kèm phân tích/lý giải, mô hình và kết quả MRR, cùng các thống kê đáng chú ý của pipeline parsing và matching.

Sau khi được duyệt, nhóm **in poster** và **thuyết trình tại buổi poster session cuối kỳ**.

---

# Tiêu chí chấm điểm

Điểm số được quyết định dựa trên năm tiêu chí chính sau:

- **Cài đặt ML Pipeline:** Cài đặt đúng các bước làm sạch, gán nhãn, kỹ thuật đặc trưng và mô hình hóa cho bài toán reference matching.
- **Đánh giá & Phân tích:** Sử dụng đúng MRR, lý giải rõ ràng các đặc trưng và phân tích sâu sắc kết quả trên poster và tài liệu repository. Lưu ý rằng các nhóm dùng phương pháp tri thức bên ngoài như LLM hoặc mô hình pretrained sẽ được chấm tách riêng khỏi các sinh viên khác.
- **Schema bộ dữ liệu:** Bộ dữ liệu Parquet công bố tuân thủ đúng đặc tả bảng và cột, sẵn sàng cho streaming.
- **Chất lượng code & Khả năng tái lập:** Code sạch, chạy được kèm hướng dẫn rõ ràng.
- **Poster & Thuyết trình:** Chất lượng nội dung chọn lọc, poster 1 trang khổ A2 dọc và phần trình bày tại buổi poster session.
