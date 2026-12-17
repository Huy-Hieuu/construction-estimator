"""Model readers. Each adapter turns one file format into the normalized `Building`.

Adding a format (STEP, DWG, Revit export...) means adding a reader here; nothing
downstream changes.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from pydantic import ValidationError

from estimator.model import Building


class AdapterError(ValueError):
    pass


def read_json(path: Path) -> Building:
    try:
        return Building.model_validate_json(path.read_bytes())
    except ValidationError as e:
        raise AdapterError(f"{path.name} is not a valid building JSON: {e}") from None


def read_ifc(path: Path) -> Building:
    from estimator.adapters.ifc import read  # imported lazily: IfcOpenShell is heavy

    return read(path)


ADAPTERS: dict[str, Callable[[Path], Building]] = {".ifc": read_ifc, ".json": read_json}


def load_model(path: Path) -> Building:
    reader = ADAPTERS.get(path.suffix.lower())
    if reader is None:
        raise AdapterError(f"unsupported file type '{path.suffix}'; supported: {', '.join(ADAPTERS)}")
    return reader(path)
