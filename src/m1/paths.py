"""Shared path constants for Milestone 1 modules.

Constants-only module preserving existing Milestone 1 input/output paths.
"""
from __future__ import annotations

from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = PROJECT_ROOT / "data"
INPUT_M1_DIR = DATA_DIR / "input" / "milestone1"
DATA_M1_DIR = DATA_DIR / "milestone1"
DISCOVERY_DIR = DATA_M1_DIR / "discovery"
PAPERS_DIR = DATA_M1_DIR / "papers"
META_DIR = DATA_M1_DIR / "meta"
BENCHMARKS_DIR = META_DIR / "benchmarks"
DEFAULT_INDEX_JSON = INPUT_M1_DIR / "papers_index.json"
DEFAULT_OWNERSHIP_CSV = INPUT_M1_DIR / "id_ownership.csv"
DEFAULT_REFERENCES_META_DIR = META_DIR / "papers_references_meta"
DEFAULT_DOWNLOAD_META_DIR = META_DIR / "papers_download_meta"
