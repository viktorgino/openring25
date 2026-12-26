# SPDX-License-Identifier: MIT
"""Loader and schema accessor for OpenRing25 declarative YAML specifications."""

from __future__ import annotations

from pathlib import Path
from typing import Any
import yaml

DEFAULT_FRAME_SPEC_PATH: Path = (
    Path(__file__).resolve().parents[2] / "specs" / "frame_format.yaml"
)


def load_frame_format_spec(path: Path | None = None) -> dict[str, Any]:
    """Load and validate the OpenRing25 frame_format.yaml specification."""
    target = DEFAULT_FRAME_SPEC_PATH if path is None else Path(path)
    if not target.is_file():
        raise FileNotFoundError(f"OpenRing25 frame specification not found: {target}")
    data = yaml.safe_load(target.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or data.get("schema_id") != "openring25.frame_format.v1":
        raise ValueError(
            f"Invalid or unsupported OpenRing25 frame specification schema in {target}"
        )
    return data
