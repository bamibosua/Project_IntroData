r"""Sao chep merged.tex cua cac paper trong danh sach no-reference ID.

KHONG di chuyen / xoa / chinh sua file goc.
Moi paper duoc luu theo dang: paper_without_ref/<arxiv_id>/<version>/merged.tex.

Vi du chay tai thu muc project (PowerShell):
    python .\Project_IntroData\src\reference_pipeline\export_papers_without_ref.py `
      --ids .\reference_output_reports\no_reference_paper_ids.json `
      --source .\Project_IntroData\parsed_structure\parsed_structure `
      --dest .\Project_IntroData\paper_without_ref
"""
from __future__ import annotations

import argparse
import filecmp
import json
import re
import shutil
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

ID_PATTERN = re.compile(r"^\d{4}[-.]\d{4,5}$")
TEX_NAMES = ("merged.tex", "merge.tex")  # uu tien ten chuan merged.tex


def load_ids(json_file: Path) -> list[str]:
    """Doc JSON array ID, loai bo trung, khong tu them ID ngoai danh sach."""
    data = json.loads(json_file.read_text(encoding="utf-8-sig"))
    if not isinstance(data, list):
        raise ValueError("File --ids phai la JSON array: [\"2511-11721\", ...]")
    unique_ids = []
    seen = set()
    for index, item in enumerate(data):
        if not isinstance(item, str) or not ID_PATTERN.fullmatch(item):
            raise ValueError(f"ID khong hop le tai vi tri {index}: {item!r}")
        paper_id = item.replace(".", "-")
        if paper_id not in seen:
            seen.add(paper_id)
            unique_ids.append(paper_id)
    return unique_ids


def find_source_paper(source: Path, paper_id: str) -> Path | None:
    """Tim dung paper duoc yeu cau; cho phep ten thu muc dang dau cham."""
    candidates = [source / paper_id, source / paper_id.replace("-", ".", 1)]
    for candidate in candidates:
        if candidate.is_dir():
            return candidate
    return None


def find_tex(folder: Path) -> Path | None:
    for name in TEX_NAMES:
        candidate = folder / name
        if candidate.is_file():
            return candidate
    return None


def copy_one(src: Path, dst: Path, *, overwrite: bool, dry_run: bool) -> str:
    """Khong xoa file cu. Mac dinh khong ghi de file da ton tai va khac noi dung."""
    if dst.exists():
        if not dst.is_file():
            return "destination_not_file"
        if filecmp.cmp(src, dst, shallow=False):
            return "already_identical"
        if not overwrite:
            return "different_existing_file"
    if dry_run:
        return "would_copy"
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dst)
    return "copied"


def export_papers(
    ids_path: Path, source: Path, dest: Path, report: Path,
    *, overwrite: bool = False, dry_run: bool = False,
) -> dict:
    ids_path = ids_path.resolve()
    source = source.resolve()
    dest = dest.resolve()
    report = report.resolve()

    # Neu nguoi go lenh bo duoi .json, tim file JSON cung ten.
    if not ids_path.suffix and not ids_path.is_file():
        ids_path = ids_path.with_suffix(".json")
    if not ids_path.is_file():
        raise FileNotFoundError(f"Khong tim thay danh sach ID: {ids_path}")
    if not source.is_dir():
        raise NotADirectoryError(f"Khong tim thay thu muc parsed_structure: {source}")
    if dest == source or source in dest.parents:
        raise ValueError("--dest khong duoc nam trong --source de tranh sao chep lap lai")
    if report == ids_path or report == dest:
        raise ValueError("Duong dan bao cao bi trung voi input/output")

    ids = load_ids(ids_path)
    print(f"[START] {len(ids)} paper IDs | source={source} | dest={dest}")
    print(f"        Mode: {'DRY RUN' if dry_run else 'COPY'} | overwrite={overwrite}")
    stats = Counter()
    stats["papers_requested"] = len(ids)
    records: list[dict] = []

    for n, paper_id in enumerate(ids, start=1):
        src_paper = find_source_paper(source, paper_id)
        row = {"arxiv_id": paper_id, "source_paper": str(src_paper) if src_paper else None,
               "versions": [], "status": ""}
        if src_paper is None:
            row["status"] = "paper_folder_missing"
            stats["papers_missing_folder"] += 1
            print(f"[MISSING PAPER] {paper_id}")
            records.append(row)
            continue

        stats["papers_found"] += 1
        # Giu nguyen ten version goc: v1, v2, v3...; moi version copy mot merged.tex.
        version_dirs = sorted([p for p in src_paper.iterdir() if p.is_dir()], key=lambda p: p.name)
        # Truong hop du lieu khong chia version va dat merged.tex ngay tai paper root.
        if not version_dirs and find_tex(src_paper):
            version_dirs = [src_paper]

        if not version_dirs:
            row["status"] = "no_version_dirs"
            stats["papers_without_versions"] += 1
            print(f"[NO VERSIONS] {paper_id}")
            records.append(row)
            continue

        copied_for_paper = 0
        for version_folder in version_dirs:
            version = version_folder.name if version_folder != src_paper else "root"
            tex = find_tex(version_folder)
            entry = {"version": version, "source_tex": str(tex) if tex else None,
                     "destination_tex": None, "status": ""}
            stats["versions_seen"] += 1
            if tex is None:
                entry["status"] = "merged_tex_missing"
                stats["merged_tex_missing"] += 1
                print(f"[MISSING TEX] {paper_id}/{version}: khong co merged.tex hay merge.tex")
            else:
                dst_folder = dest / paper_id
                if version_folder != src_paper:
                    dst_folder = dst_folder / version
                dst = dst_folder / "merged.tex"
                entry["destination_tex"] = str(dst)
                try:
                    result = copy_one(tex, dst, overwrite=overwrite, dry_run=dry_run)
                    entry["status"] = result
                    stats[result] += 1
                    if result in ("copied", "already_identical", "would_copy"):
                        copied_for_paper += 1
                    elif result in ("different_existing_file", "destination_not_file"):
                        print(f"[CONFLICT] {paper_id}/{version}: {result}: {dst}")
                except (OSError, shutil.Error) as error:
                    entry["status"] = "copy_error"
                    entry["error"] = f"{type(error).__name__}: {error}"
                    stats["copy_error"] += 1
                    print(f"[COPY ERROR] {paper_id}/{version}: {error}")
            row["versions"].append(entry)

        row["status"] = "has_copied_or_existing_tex" if copied_for_paper else "no_tex_exported"
        if copied_for_paper:
            stats["papers_with_tex"] += 1
        else:
            stats["papers_without_tex"] += 1
        records.append(row)
        if n % 100 == 0 or n == len(ids):
            print(f"[PROGRESS] {n}/{len(ids)} papers | copied={stats['copied']} | missing_tex={stats['merged_tex_missing']}")

    result = {
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "source": str(source), "destination": str(dest), "ids_file": str(ids_path),
        "dry_run": dry_run, "overwrite": overwrite,
        "summary": dict(stats), "papers": records,
    }
    # Luu report ngoai paper_without_ref de ben trong chi co cac paper va merged.tex.
    if not dry_run:
        report.parent.mkdir(parents=True, exist_ok=True)
        report.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print("\n[SUMMARY]", json.dumps(result["summary"], ensure_ascii=False))
    if not dry_run:
        print(f"[REPORT] {report}")
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description="Copy merged.tex of paper IDs without references")
    parser.add_argument("--ids", type=Path, required=True, help="JSON array containing arXiv IDs")
    parser.add_argument("--source", type=Path, required=True, help="parsed_structure/parsed_structure")
    parser.add_argument("--dest", type=Path, default=Path("reference_output/no_reference_papers"))
    parser.add_argument("--report", type=Path, default=None,
                        help="JSON report path; default: <dest_parent>/paper_without_ref_export_report.json")
    parser.add_argument("--dry-run", action="store_true", help="Preview only, do not write files")
    parser.add_argument("--overwrite", action="store_true", help="Allow replacing changed files at destination")
    args = parser.parse_args()
    report = args.report or args.dest.parent / "paper_without_ref_export_report.json"
    export_papers(args.ids, args.source, args.dest, report,
                  overwrite=args.overwrite, dry_run=args.dry_run)


if __name__ == "__main__":
    main()
