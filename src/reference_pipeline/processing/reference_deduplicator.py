"""Deduplicate references across versions of one arXiv paper."""
from __future__ import annotations

import json
from collections import defaultdict
from copy import deepcopy
from pathlib import Path
from typing import Any

# [THÊM] Bỏ qua chênh lệch do cách viết DOI, arXiv ID hoặc tiêu đề.
# [SỬA] Import theo cấu trúc package mới của pipeline.
from .reference_normalizer import normalize_arxiv_id, normalize_doi, normalize_text


# [SỬA] Giữ thứ tự matching và trả về trường đã dùng để giải thích cảnh báo.
def _match_field(a: dict[str, Any], b: dict[str, Any]) -> str | None:
    # 1. DOI: nếu cả hai đều có DOI thì phải giống nhau.
    doi_a = a.get("normalized_doi")
    doi_b = b.get("normalized_doi")

    if doi_a and doi_b:
        return "doi" if doi_a == doi_b else None

    # 2. arXiv ID: nếu cả hai đều có ID thì phải giống nhau.
    arxiv_a = a.get("normalized_arxiv_id")
    arxiv_b = b.get("normalized_arxiv_id")

    if arxiv_a and arxiv_b:
        return "arxiv_id" if arxiv_a == arxiv_b else None

    # 3. Exact normalized title + không xung đột year.
    title_a = a.get("normalized_title", "")
    title_b = b.get("normalized_title", "")

    if title_a and title_a == title_b:
        year_a = a.get("year")
        year_b = b.get("year")

        if year_a and year_b and year_a != year_b:
            return None

        return "title"

    return None


def _merge_records(
    target: dict[str, Any],
    source: dict[str, Any],
    matched_on: str,
) -> None:
    """Merge metadata from duplicate references."""

    conflicts = target.setdefault("metadata_conflicts", [])

    bib_fields = (
        "title",
        "authors",
        "author_text",
        "year",
        "doi",
        "arxiv_id",
        # [THÊM] Giữ metadata eprint từ các phiên bản bị gộp.
        "eprint",
        "archiveprefix",
        "primaryclass",
        "url",
        "journal",
        "booktitle",
        "volume",
        "number",
        "pages",
        "publisher",
        "institution",
        "organization",
        "month",
        "note",
        "entry_type",
    )

    for field in bib_fields:
        old = target.get(field)
        new = source.get(field)

        if old in (None, "", []):
            if new not in (None, "", []):
                target[field] = deepcopy(new)
                if field == "title":
                    target["normalized_title"] = normalize_text(target[field])
                elif field == "doi":
                    target["normalized_doi"] = normalize_doi(target[field])
                elif field == "arxiv_id":
                    target["normalized_arxiv_id"] = normalize_arxiv_id(target[field])
                elif field in ("authors", "author_text"):
                    target["normalized_authors"] = normalize_text(
                        target.get("author_text") or " ".join(target.get("authors") or [])
                    )

        elif new not in (None, "", []) and old != new:
            conflict = {
                "field": field,
                "kept_value": old,
                "other_value": new,
                "source_file": source.get("source_file"),
                # [THÊM] Ghi phiên bản và key của metadata xung đột.
                "matched_on": matched_on,
                "source_versions": source.get("source_versions", []),
                "source_keys": source.get("citation_keys", []),
            }

            if conflict not in conflicts:
                conflicts.append(conflict)

    # Merge source versions.
    target.setdefault("source_versions", [])

    for version in source.get("source_versions", []):
        if version not in target["source_versions"]:
            target["source_versions"].append(version)

    # Merge citation keys.
    target.setdefault("citation_keys", [])

    for key in source.get("citation_keys", []):
        if key and key not in target["citation_keys"]:
            target["citation_keys"].append(key)

    # Preserve raw variants.
    target.setdefault("raw_variants", [])

    raw = source.get("raw_content")

    if raw and raw not in target["raw_variants"]:
        target["raw_variants"].append(raw)


# [THÊM] Phân biệt lỗi citation key với các dấu hiệu cần kiểm tra thủ công.
def _collect_dedup_issues(
    unique: list[dict[str, Any]],
    key_targets: dict[str, dict[int, set[str]]],
) -> list[dict[str, Any]]:
    issues: list[dict[str, Any]] = []
    for key, targets in key_targets.items():
        if len(targets) < 2:
            continue
        versions = [version for group in targets.values() for version in group]
        same_version = len(versions) != len(set(versions))
        issues.append({
            "level": "ERROR" if same_version else "WARNING",
            "code": "CITE_KEY_CONFLICT_IN_VERSION" if same_version else "CITE_KEY_CONFLICT_ACROSS_VERSIONS",
            "key": key,
            "targets": [
                {"canonical_key": unique[index]["canonical_key"],
                 "title": unique[index].get("title"), "versions": sorted(group)}
                for index, group in targets.items()
            ],
        })

    case_keys: dict[str, list[dict[str, Any]]] = defaultdict(list)
    identifiers: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    normalizers = {
        "title": normalize_text,
        "doi": normalize_doi,
        "arxiv_id": normalize_arxiv_id,
        "year": str,
    }
    for ref in unique:
        canonical = ref["canonical_key"]
        target = {"key": canonical, "versions": ref["source_versions"]}
        if canonical:
            case_keys[canonical.casefold()].append(target)
        for field in ("doi", "arxiv_id"):
            value = normalizers[field](ref.get(field))
            if value:
                identifiers[(field, value)].append(target)
        for conflict in ref["metadata_conflicts"]:
            field = conflict["field"]
            normalize = normalizers.get(field)
            # [THÊM] Cảnh báo khi gộp theo tiêu đề nhưng metadata tác giả khác nhau.
            if field == "author_text" and conflict["matched_on"] == "title":
                normalize = normalize_text
            if normalize and normalize(conflict["kept_value"]) != normalize(conflict["other_value"]):
                issues.append({
                    "level": "WARNING", "code": "MERGED_METADATA_CONFLICT",
                    **target, **conflict,
                })

    for variants in case_keys.values():
        if len({target["key"] for target in variants}) > 1:
            issues.append({
                "level": "ERROR", "code": "BIBTEX_KEY_CASE_COLLISION",
                "targets": variants,
            })
    for (field, value), refs in identifiers.items():
        if len(refs) > 1:
            issues.append({
                "level": "WARNING", "code": "IDENTIFIER_REPEATED_AFTER_DEDUP",
                "field": field, "value": value, "targets": refs,
            })
    return issues


def build_cite_map(
    key_mapping: dict[str, dict[str, str]],
) -> tuple[dict[str, str], dict[str, list[str]]]:
    """
    Gom key_mapping của mọi version thành 1 map phẳng chỉ gồm các key bị THAY:
        {"Smolin1992GNewtonZero": "Smolin1992"}
    Key không đổi (key -> chính nó) không đưa vào.

    Trả về (cite_map, ambiguous):
      - ambiguous: key mà các version trỏ tới canonical khác nhau
        (vd v1: A -> B nhưng v2: A -> A). Các key này KHÔNG nằm trong cite_map
        vì không thể suy ra 1 đích duy nhất; cần xem lại thủ công.
    """
    targets: dict[str, set[str]] = {}
    for mapping in key_mapping.values():
        for old, new in mapping.items():
            targets.setdefault(old, set()).add(new)

    cite_map: dict[str, str] = {}
    ambiguous: dict[str, list[str]] = {}
    for old, news in targets.items():
        if len(news) > 1:
            ambiguous[old] = sorted(news)
        else:
            (new,) = news
            if new != old:
                cite_map[old] = new
    return dict(sorted(cite_map.items())), dict(sorted(ambiguous.items()))


def save_cite_map(
    cite_map: dict[str, str],
    pub_id: str,
    folder: str | Path,
    filename: str = "cite_map.json",
) -> Path | None:
    """
    Ghi <folder>/cite_map.json dạng {pub_id: {old_key: new_key}}.
    Không có key nào bị thay -> không ghi file (và xóa file cũ nếu có).
    """
    path = Path(folder) / filename
    if not cite_map:
        if path.exists():
            path.unlink()
        return None
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps({pub_id: cite_map}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return path

def save_global_cite_map(
    all_cite_maps: dict[str, dict[str, str]],
    output_dir: str | Path,
    filename: str = "cite_key.json",
) -> Path:
    """
    Save citation key mappings of all publications
    into one global JSON file.
    """

    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    path = output_dir / filename

    path.write_text(
        json.dumps(
            dict(sorted(all_cite_maps.items())),
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )

    return path

def deduplicate_references(
    version_references: dict[str, list[dict[str, Any]]],
    *,
    pub_id: str | None = None,
    cite_map_dir: str | Path | None = None,
    audit_issues: list[dict[str, Any]] | None = None,
) -> tuple[list[dict[str, Any]], dict[str, dict[str, str]]]:
    """
    Input: {"v1": [normalized refs], "v2": [...]}
    Output: unique references and citation-key mappings per version.
    Match by DOI, arXiv ID, exact title, or identical text for untitled citations.

    Tham số thêm (tùy chọn, không đổi kiểu trả về):
      pub_id       : id publication, vd "2511.11981"
      cite_map_dir : thư mục ghi cite_map.json (thư mục chứa reference.bib)
      audit_issues : danh sách nhận kết quả kiểm tra dedup nếu được cung cấp
    Cả hai được truyền thì cite_map.json được ghi sau khi dedup xong.
    """
    unique: list[dict[str, Any]] = []
    key_mapping: dict[str, dict[str, str]] = {}
    exact_raw_groups: dict[str, list[int]] = defaultdict(list)
    # [THÊM] Hai nhóm khác nhau có thể cùng canonical key nên theo dõi bằng chỉ số.
    key_targets: dict[str, dict[int, set[str]]] = {}

    for version, references in version_references.items():
        key_mapping[version] = {}

        for ref in references:
            key = ref.get("citation_key") or ""
            candidate = None
            matched_on = None

            raw = ref.get("raw_content") or ""
            raw_signature = " ".join(raw.split()) if raw and not ref.get("normalized_title") else ""
            # An identical source bibliography can omit the title in both versions.
            raw_matches = exact_raw_groups.get(raw_signature, ()) if raw_signature else ()
            for index, existing in enumerate(unique):
                matched_on = _match_field(existing, ref)
                if matched_on is None and index in raw_matches and not existing.get("normalized_title"):
                    same_doi = (not existing.get("normalized_doi") or not ref.get("normalized_doi")
                                or existing["normalized_doi"] == ref["normalized_doi"])
                    same_arxiv = (not existing.get("normalized_arxiv_id") or not ref.get("normalized_arxiv_id")
                                  or existing["normalized_arxiv_id"] == ref["normalized_arxiv_id"])
                    same_year = not existing.get("year") or not ref.get("year") or existing["year"] == ref["year"]
                    if same_doi and same_arxiv and same_year:
                        matched_on = "raw_content"
                if matched_on:
                    candidate = existing
                    group_index = index
                    break

            if candidate is None:
                group_index = len(unique)
                candidate = deepcopy(ref)
                candidate["canonical_key"] = key
                candidate["citation_keys"] = [key] if key else []
                candidate["source_versions"] = [version]
                candidate["raw_variants"] = (
                    [ref["raw_content"]] if ref.get("raw_content") else []
                )
                candidate["metadata_conflicts"] = []
                unique.append(candidate)
                if raw_signature:
                    exact_raw_groups[raw_signature].append(group_index)
            else:
                assert matched_on is not None
                _merge_records(candidate, {
                    **ref,
                    "source_versions": [version],
                    "citation_keys": [key] if key else [],
                }, matched_on)

            if key:
                key_mapping[version][key] = candidate["canonical_key"]
                if audit_issues is not None:
                    key_targets.setdefault(key, {}).setdefault(group_index, set()).add(version)

    if audit_issues is not None:
        audit_issues.extend(_collect_dedup_issues(unique, key_targets))

    if pub_id and cite_map_dir is not None:
        cite_map, ambiguous = build_cite_map(key_mapping)
        save_cite_map(cite_map, pub_id, cite_map_dir)
        if ambiguous:
            print(f"[WARNING] {pub_id}: {len(ambiguous)} ambiguous citation key(s) across versions "
                  f"(excluded from cite_map.json).")

    return unique, key_mapping
