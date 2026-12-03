"""Shared path constants for Milestone 2 modules.

Constants-only module preserving existing Milestone 1/2 input/output paths.
"""
from __future__ import annotations

from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = PROJECT_ROOT / "data"
DATA_M1_DIR = DATA_DIR / "milestone1"
DATA_M2_DIR = DATA_DIR / "milestone2"
PAPERS_DIR = DATA_M1_DIR / "papers"
PARSED_DIR = DATA_M2_DIR / "parsed_structure"
CLEANED_DIR = DATA_M2_DIR / "cleaned_structure"
REFERENCES_DIR = DATA_M2_DIR / "reference_output"
DEDUP_DIR = DATA_M2_DIR / "dedup_fulltext"
SPOOL_DIR = DEDUP_DIR / "_spool"
META_DIR = DATA_M2_DIR / "meta"
WORK_DIR = META_DIR / "work"
LOGS_DIR = META_DIR / "logs"
BENCHMARKS_DIR = META_DIR / "benchmarks"
