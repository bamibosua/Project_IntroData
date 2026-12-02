"""Resolve per-paper results in grouped and legacy reference outputs."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from tempfile import mkdtemp


PAPERS_WITH_REF = "papers_with_ref"
PAPERS_WITHOUT_REF = "papers_without_ref"
PAPER_OUTPUT_GROUPS = (PAPERS_WITH_REF, PAPERS_WITHOUT_REF)
EMPTY_MERGED_TEX = "empty_merged_tex"
MANUAL_REFERENCES = "manual_references"
NO_REF_GROUPS = (EMPTY_MERGED_TEX, MANUAL_REFERENCES)


# Operational reports stay next to the export so only deliverables live inside it.
REFERENCE_AUXILIARY_REPORTS = (
    "reference_processing_summary.json",
    "reference_field_errors.jsonl",
    "reference_field_errors.json",
    "no_reference_paper_ids.json",
)


def reference_reports_dir(output: Path) -> Path:
    if output.name == "reference_output":
        return output.parent / "meta" / "reference_reports"
    return output.with_name(f"{output.name}_reports")


def move_legacy_reference_reports(output: Path) -> None:
    """Move earlier root reports to the sibling report directory."""
    existing = [output / name for name in REFERENCE_AUXILIARY_REPORTS if (output / name).is_file()]
    if not existing:
        return
    reports = reference_reports_dir(output)
    if reports.resolve() != reports or any(file.resolve() != file for file in existing):
        raise ValueError(f"Expected regular paths for reference reports under {output.parent}")
    reports.mkdir(parents=True, exist_ok=True)
    archive = None
    for file in existing:
        destination = reports / file.name
        if destination.exists():
            # Preserve both snapshots when a previous sidecar already exists.
            if archive is None:
                archive = Path(mkdtemp(prefix="legacy-", dir=reports))
            destination = archive / file.name
        file.rename(destination)


def paper_output_paths(root: Path, paper: str) -> tuple[Path, ...]:
    without_ref = root / PAPERS_WITHOUT_REF
    return (
        root / PAPERS_WITH_REF / paper,
        *(without_ref / group / paper for group in NO_REF_GROUPS),
        without_ref / paper,
        root / paper,
    )


def iter_paper_output_dirs(root: Path) -> Iterator[Path]:
    # [SỬA] Duyệt ba tầng kết quả và giữ hỗ trợ các layout cũ khi đọc.
    with_ref = root / PAPERS_WITH_REF
    if with_ref.is_dir():
        yield from (path for path in with_ref.iterdir() if path.is_dir())
    for parent in (root / PAPERS_WITHOUT_REF, root):
        if not parent.is_dir():
            continue
        for name in NO_REF_GROUPS:
            group = parent / name
            if group.is_dir():
                yield from (path for path in group.iterdir() if path.is_dir())
        yield from (
            path for path in parent.iterdir()
            if path.is_dir() and path.name not in PAPER_OUTPUT_GROUPS + NO_REF_GROUPS
        )


def place_paper_output(
    root: Path, paper: str, *, has_references: bool, no_ref_group: str | None = None,
) -> Path:
    """Create or move the existing output folder into the paper's group."""
    root = root.resolve()
    if Path(paper).name != paper or not paper or paper in PAPER_OUTPUT_GROUPS + NO_REF_GROUPS:
        raise ValueError(f"Invalid paper folder name: {paper!r}")
    if no_ref_group is not None and (has_references or no_ref_group not in NO_REF_GROUPS):
        raise ValueError(f"Invalid no-reference group: {no_ref_group!r}")

    paths = paper_output_paths(root, paper)
    # [THÊM] Paper thiếu bằng chứng nằm ngay dưới papers_without_ref.
    parent = root / (PAPERS_WITH_REF if has_references else PAPERS_WITHOUT_REF)
    if no_ref_group is not None:
        parent = parent / no_ref_group
    destination = parent / paper
    existing = [path for path in paths if path.exists() or path.is_symlink()]
    if len(existing) > 1:
        raise FileExistsError(f"Multiple output folders for {paper}: {existing}")
    if destination.resolve() != destination or any(
        path.resolve() != path or not path.is_dir() for path in existing
    ):
        raise ValueError(f"Expected regular output directories for {paper} under {root}")

    # [THÊM] Chuyển cả thư mục khi chạy lại và paper đổi nhóm sau dedup.
    if existing and existing[0] != destination:
        destination.parent.mkdir(parents=True, exist_ok=True)
        existing[0].rename(destination)
    destination.mkdir(parents=True, exist_ok=True)
    return destination
