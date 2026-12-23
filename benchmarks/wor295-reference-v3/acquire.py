"""Isolated V2 acquisition policy with recomputed V3 readiness, offline by default."""
from __future__ import annotations

import argparse
import importlib.util
import json
from pathlib import Path
import sys
import uuid

HERE = Path(__file__).resolve().parent
_spec = importlib.util.spec_from_file_location("_wor295_v3_bookkeeping_" + uuid.uuid4().hex,
                                              HERE / "adjudication.py")
bookkeeping = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = bookkeeping
_previous = sys.dont_write_bytecode
sys.dont_write_bytecode = True
try:
    _spec.loader.exec_module(bookkeeping)
finally:
    sys.dont_write_bytecode = _previous

KIND = "wor295-reference-v3-acquisition"
SEED = 295303
CASE_COUNT = 24


class AcquisitionError(RuntimeError):
    """Fixed non-sensitive refusal code."""


def _root(root):
    root = bookkeeping.checked(root)
    if root != bookkeeping.checked(HERE):
        raise AcquisitionError("v3_root_required")
    return root


def _readiness(root):
    root = _root(root)
    current = bookkeeping.build_readiness(root=root)
    if current.get("ready_for_acquisition") is not True:
        raise AcquisitionError("readiness_not_qualified")
    try:
        snapshot = bookkeeping.read_json(root / "readiness.json")
    except (ValueError, OSError):
        raise AcquisitionError("readiness_unreadable") from None
    if snapshot != current:
        raise AcquisitionError("readiness_snapshot_mismatch")
    return current


def _engine(root):
    root = _root(root)
    module = bookkeeping.load_private(bookkeeping.V2 / "acquire.py")
    # The inherited functions resolve these globals internally. Never mutate V2.
    module.HERE, module.KIND, module.SEED = root, KIND, SEED
    module.AcquisitionError = AcquisitionError
    module.legacy = bookkeeping.load_private(bookkeeping.V2.parent / "wor295-prospective" / "campaign.py")
    module._readiness = _readiness
    module._fixtures = lambda root: bookkeeping._fixtures(root)
    original_cases, original_output = module._cases, module._output_path

    def cases(root):
        values = original_cases(root)
        if not bookkeeping._reserved_public_matches(values):
            raise AcquisitionError("reserved24_changed")
        return values

    def output_path(output, root):
        path = original_output(output, _root(root))
        if path.name != "reserved24":
            raise AcquisitionError("reserved24_required")
        return path

    module._cases, module._output_path = cases, output_path
    original_inventory = module.source_inventory
    module.HISTORICAL = (*module.HISTORICAL, "wor295-reference-v2")

    def inventory(root):
        historical = bookkeeping.historical_snapshot(root)
        sources = original_inventory(root)
        sources = {key: value for key, value in sources.items() if not key.endswith(".pyc")}
        return {**historical, **sources}

    module.source_inventory = inventory
    return module


def source_inventory(root=HERE):
    return _engine(root).source_inventory(Path(root))


def prepare(output, *, root=HERE):
    return _engine(root).prepare(output, root=Path(root))


def run_campaign(output, *, live=False, root=HERE):
    return _engine(root).run_campaign(output, live=live, root=Path(root))


def load_campaign(output, *, root=HERE):
    return _engine(root).load_campaign(output, root=Path(root))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("prepare", "run", "read"):
        command = commands.add_parser(name)
        command.add_argument("--output", type=Path, required=True)
        if name == "run":
            command.add_argument("--live", action="store_true")
    args = parser.parse_args(argv)
    try:
        if args.command == "prepare":
            prepare(args.output, root=HERE)
            result = {"status": "prepared", "case_count": CASE_COUNT}
        else:
            manifest = (run_campaign(args.output, live=args.live, root=HERE) if args.command == "run"
                        else load_campaign(args.output, root=HERE)[2])
            result = {key: manifest.get(key) for key in ("status", "episodes_recorded", "counts")}
        print(json.dumps(result, sort_keys=True))
        return 0 if result["status"] in {"prepared", "completed"} else 1
    except Exception as exc:
        print(json.dumps({"status": "refused", "code": str(exc) if isinstance(
            exc, (AcquisitionError, bookkeeping.EvidenceError)) else "acquisition_invalid"}, sort_keys=True))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
