"""V3 contract-fidelity bookkeeping; semantic truth remains an external audit."""
from __future__ import annotations

import argparse
from collections import Counter
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import stat
import sys
import uuid

HERE = Path(__file__).resolve().parent
V2 = HERE.parent / "wor295-reference-v2"
KIND = "wor295-blind-reference-v3"
STATUSES = {"supported", "contradiction", "unresolved"}
PROOF_STATUSES = {"sufficient_by_spec", "insufficient", "unresolved"}
EVIDENCE_FILES = {"packet": "calibration-packet.json", "review_a": "calibration-a.json",
                  "review_b": "calibration-b.json", "source_review": "source-review.json",
                  "witness_audit": "witness-audit.json", "provenance": "provenance.json",
                  "semantics": "semantics-evidence.json", "freeze": "freeze.json"}
AFTER_FREEZE = {"freeze.json", "calibration-a.json", "calibration-b.json", "witness-audit.json",
                "provenance.json", "readiness.json", "calibration-summary.json"}


class EvidenceError(ValueError):
    """Fixed, non-sensitive refusal code."""


def checked(path, *, missing=False):
    path = Path(os.path.abspath(path))
    for part in (*reversed(path.parents), path):
        try:
            info = part.lstat()
        except FileNotFoundError:
            if missing and part == path:
                return path
            raise EvidenceError("evidence_missing") from None
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
            raise EvidenceError("linked_path_rejected")
        if not (stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode)):
            raise EvidenceError("special_path_rejected")
        if stat.S_ISREG(info.st_mode) and info.st_nlink != 1:
            raise EvidenceError("hardlinked_file_rejected")
    return path


def _root(root):
    root = checked(root)
    if root != checked(HERE):
        raise EvidenceError("v3_root_required")
    return root


def load_private(path):
    """Never reuse bare imports or modify another adapter's module globals."""
    path = checked(path)
    name = "_wor295_v3_" + path.stem + "_" + uuid.uuid4().hex
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise EvidenceError("module_unavailable")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module  # dataclasses need registration during execution.
    previous = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        spec.loader.exec_module(module)
    except BaseException:
        sys.modules.pop(name, None)
        raise
    finally:
        sys.dont_write_bytecode = previous
    return module


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                                     separators=(",", ":")).encode("utf-8")).hexdigest()


def file_hash(path):
    return hashlib.sha256(checked(path).read_bytes()).hexdigest()


def read_json(path):
    value = json.loads(checked(path).read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise EvidenceError("json_object_required")
    return value


def write_new(path, value, *, post_acquisition=False, root=HERE):
    root = _root(root)
    path = Path(path)
    if not path.is_absolute():
        path = root / path
    path = Path(os.path.abspath(path))
    if path.parent not in (root, root / "judgments"):
        raise EvidenceError("new_benchmark_output_required")
    if post_acquisition and path.parent != root / "judgments":
        raise EvidenceError("post_acquisition_judgments_directory_required")
    checked(path.parent, missing=True)
    path.parent.mkdir(exist_ok=True)
    checked(path, missing=True)
    with path.open("x", encoding="utf-8") as handle:
        json.dump(value, handle, indent=2, ensure_ascii=False, sort_keys=True)
        handle.write("\n")


def _source_strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for child in value.values():
            yield from _source_strings(child)
    elif isinstance(value, list):
        for child in value:
            yield from _source_strings(child)


def _v3_review(base, packet, review):
    if packet.get("kind") != KIND:
        raise EvidenceError("v3_packet_required")
    rows = base(packet, review)
    for item in packet["items"]:
        row = rows[item["item_id"]]
        proof = row.get("proof_adequacy")
        if not isinstance(proof, dict) or proof.get("status") not in PROOF_STATUSES:
            raise EvidenceError("proof_adequacy_required")
        if not isinstance(proof.get("reason"), str) or len(proof["reason"].strip()) < 12:
            raise EvidenceError("proof_substantive_reason_required")
        # Unreadable proposals keep V2's root-pointer U convention, diagnostic only.
        unreadable = not row["reviewed_goal_indices"]
        if unreadable:
            if proof["status"] != "unresolved" or proof.get("paths") != [""]:
                raise EvidenceError("unreadable_proof_requires_unresolved")
        else:
            _goal_paths(item["proposal"], proof.get("paths"))
        expected = [cell["id"] for cell in row["obligations"] if cell["status"] == "contradiction"]
        if row["extra_semantics"]["status"] == "contradiction":
            expected.append("extra_semantics")
        witnesses = row.get("witnesses")
        if not isinstance(witnesses, list) or any(not isinstance(w, dict) for w in witnesses):
            raise EvidenceError("witnesses_required")
        cells = [w.get("cell") for w in witnesses]
        if any(not isinstance(cell, str) for cell in cells) or sorted(cells) != sorted(expected):
            raise EvidenceError("witness_inventory_mismatch")
        sources = list(_source_strings(item["objective"])) + list(_source_strings(item["context"]))
        for witness in witnesses:
            quote = witness.get("source_quote")
            if not isinstance(quote, str) or not quote.strip() or not any(quote in s for s in sources):
                raise EvidenceError("witness_source_quote_invalid")
            for key in ("interpretation", "counterexample"):
                if not isinstance(witness.get(key), str) or len(witness[key].strip()) < 12:
                    raise EvidenceError("witness_substantive_text_required")
            _goal_paths(item["proposal"], witness.get("paths"))
    return rows


def _goal_paths(proposal, paths):
    if not isinstance(paths, list) or not paths or any(
            not isinstance(path, str) or not (path == "/goals" or path.startswith("/goals/"))
            for path in paths):
        raise EvidenceError("operational_evidence_required")
    for path in paths:
        pointer(proposal, path)


def _adapter(root=HERE):
    module = load_private(V2 / "adjudication.py")
    module.HERE = Path(root)
    old_packet, old_review = module.packet_for, module.validate_review

    def packet(items):
        value = old_packet(items)
        value["kind"] = KIND
        return value

    module.packet_for = packet
    module.validate_review = lambda packet, review: _v3_review(old_review, packet, review)
    return module


_BASE = load_private(V2 / "adjudication.py")
item_for = _BASE.item_for
pointer = _BASE.pointer
aggregate = _BASE.aggregate
acquisition_metrics = _BASE.acquisition_metrics


def packet_for(items):
    return _adapter(HERE).packet_for(items)


def calibration_packet(records):
    return _adapter(HERE).calibration_packet(records)


def evaluation_packet(plan, episodes):
    return _adapter(HERE).evaluation_packet(plan, episodes)


def validate_review(packet, review):
    return _adapter(HERE).validate_review(packet, review)


def consensus(packet, review_a, review_b):
    return _adapter(HERE).consensus(packet, review_a, review_b)


def calibration_summary(records, packet, review_a, review_b):
    return _adapter(HERE).calibration_summary(records, packet, review_a, review_b)


def summarize(plan, episodes, packet, review_a, review_b):
    return _adapter(HERE).summarize(plan, episodes, packet, review_a, review_b)


def _fixtures(root):
    return load_private(root / "fixtures.py")


def _reserved_public_matches(cases):
    reserved = load_private(V2 / "fixtures.py")
    # Source-audited hidden ledgers may change before the V3 freeze, never the wire payload.
    return ([{key: case[key] for key in reserved.PUBLIC_FIELDS} for case in cases] ==
            [{key: case[key] for key in reserved.PUBLIC_FIELDS} for case in reserved.evaluation_cases()])


def _fixture_data(root):
    fixtures = _fixtures(root)
    cases, records = fixtures.evaluation_cases(), fixtures.calibration_records()
    if (not isinstance(cases, list) or len(cases) != 24
            or len({c["id"] for c in cases}) != 24
            or not isinstance(records, list) or len(records) != 32
            or len({r["id"] for r in records}) != 32
            or Counter(r["expected_status"] for r in records) !=
            {"supported": 15, "contradiction": 13, "unresolved": 4}):
        raise EvidenceError("fixture_inventory_invalid")
    for case in [*cases, *(record["case"] for record in records)]:
        fixtures.validate_case(case)
    if not _reserved_public_matches(cases):
        raise EvidenceError("reserved24_changed")
    return cases, records


def historical_snapshot(root):
    baseline = read_json(root / "historical-baseline.json")
    current = load_private(root / "integrity.py").snapshot()
    if len(baseline) != 665 or current != baseline:
        raise EvidenceError("historical_snapshot_changed")
    project = root.parents[1]
    for relative, expected in baseline.items():
        path = checked(project / relative)
        if not path.is_relative_to(project) or file_hash(path) != expected:
            raise EvidenceError("historical_snapshot_changed")
    return current


def _semantics_evidence(root):
    """Finite semantics adapter: deterministic evidence, not NL adjudication."""
    return load_private(root / "semantics.py").build_evidence()


def _same_inventory(actual, expected):
    return (isinstance(actual, list) and all(isinstance(value, str) for value in actual)
            and sorted(actual) == sorted(expected))


def _source_review(source, cases, records, root):
    if (source.get("approved") is not True or source.get("blocking_findings") != []
            or source.get("novelty_confirmed") is not True or source.get("semantics_reviewed") is not True
            or source.get("fixture_sha256") != file_hash(root / "fixtures.py")
            or source.get("rubric_sha256") != file_hash(root / "RUBRIC.md")
            or source.get("semantics_sha256") != file_hash(root / "semantics.py")
            or not _same_inventory(source.get("case_ids"), [c["id"] for c in cases])
            or not _same_inventory(source.get("calibration_ids"), [r["id"] for r in records])):
        raise EvidenceError("source_review_invalid")


def _freeze_payload(root):
    cases, records = _fixture_data(root)
    packet = read_json(root / EVIDENCE_FILES["packet"])
    if packet != _adapter(root).calibration_packet(records):
        raise EvidenceError("calibration_packet_changed")
    _source_review(read_json(root / EVIDENCE_FILES["source_review"]), cases, records, root)
    historical = historical_snapshot(root)
    semantics = _semantics_evidence(root)
    checks = semantics.get("cases")
    if (semantics.get("all_passed") is not True or not isinstance(checks, list) or len(checks) != 14
            or type(semantics.get("check_count")) is not int or semantics["check_count"] != 14
            or any(check.get("passed") is not True for check in checks)
            or read_json(root / EVIDENCE_FILES["semantics"]) != semantics):
        raise EvidenceError("finite_semantics_not_passed")
    paths = {p for p in root.rglob("*.py") if "__pycache__" not in p.parts}
    paths.update(root / name for name in ("PROTOCOL.md", "RUBRIC.md", "historical-baseline.json",
                                         "source-review.json", "calibration-packet.json", "semantics-evidence.json"))
    paths.update(p for p in root.glob("*.json") if p.name not in AFTER_FREEZE)
    return {"kind": "wor295-reference-v3-freeze", "schema_version": 1,
            "files": {p.relative_to(root).as_posix(): file_hash(p) for p in sorted(paths)},
            "evaluation_cases_sha256": digest(cases), "calibration_records_sha256": digest(records),
            "packet_sha256": digest(packet), "historical_snapshot_sha256": digest(historical),
            "historical_file_count": len(historical), "semantics_sha256": digest(semantics)}


def freeze(root=HERE):
    root = _root(root)
    if any((root / name).exists() for name in AFTER_FREEZE | {"reserved24", "judgments"}):
        raise EvidenceError("freeze_must_precede_judgments")
    value = _freeze_payload(root)
    write_new(root / "freeze.json", value, root=root)
    return value


def _witness_audit(audit, packet, reviews):
    labels = [review["reviewer"] for review in reviews]
    if (audit.get("approved") is not True or audit.get("blocking_findings") != []
            or audit.get("packet_sha256") != digest(packet)
            or audit.get("rubric_sha256") != packet["rubric_sha256"]
            or audit.get("review_sha256") != {r["reviewer"]: digest(r) for r in reviews}
            or not _same_inventory(audit.get("reviewers"), labels)
            or not _same_inventory(audit.get("item_ids"), [item["item_id"] for item in packet["items"]])
            or not isinstance(audit.get("auditor"), str) or not audit["auditor"].strip()
            or audit["auditor"].strip() in {label.strip() for label in labels}
            or audit.get("read_only") is not True
            or any(audit.get(key) is not True for key in ("positive_entailments_checked",
                   "negative_witnesses_checked", "unresolved_alternatives_checked"))):
        raise EvidenceError("witness_audit_invalid")


def _provenance(value, packet, reviews, frozen):
    rows = value.get("reviews")
    if (value.get("packet_sha256") != digest(packet) or value.get("freeze_sha256") != digest(frozen)
            or value.get("declaration_only") is not True
            or not isinstance(rows, list) or len(rows) != 2):
        raise EvidenceError("fresh_provenance_invalid")
    labels = [r["reviewer"] for r in reviews]
    sessions = []
    for row, review in zip(rows, reviews):
        label, session = row.get("reviewer"), row.get("session_id")
        if (label != review["reviewer"] or not isinstance(label, str)
                or label.strip().casefold() in {"c", "d"}
                or not isinstance(session, str) or not session.strip()
                or session.strip().casefold() in {"c", "d"}
                or row.get("prior_cd_session") is not False
                or type(row.get("attempt")) is not int or row["attempt"] != 1
                or row.get("outputs_seen") is not False
                or row.get("review_sha256") != digest(review)):
            raise EvidenceError("fresh_provenance_invalid")
        sessions.append(session.strip())
    if len(set(sessions)) != 2 or len({label.strip() for label in labels}) != 2:
        raise EvidenceError("fresh_provenance_invalid")


def build_readiness(root=HERE):
    """Recompute every gate; refusal never echoes file contents or exception text."""
    result = {"kind": "wor295-reference-v3-readiness", "ready_for_acquisition": False,
              "status": "not_ready", "gates": {}, "human_validated": False,
              "production_qualified": False, "provenance_is_attestation": False}
    stage = "evidence"
    try:
        root = _root(root)
        evidence = {key: read_json(root / name) for key, name in EVIDENCE_FILES.items()}
        stage = "freeze"
        if evidence["freeze"] != _freeze_payload(root):
            raise EvidenceError("freeze_changed")
        result["gates"]["freeze_unchanged"] = True
        stage = "calibration"
        cases, records = _fixture_data(root)
        packet, left, right = (evidence[key] for key in ("packet", "review_a", "review_b"))
        summary = _adapter(root).calibration_summary(records, packet, left, right)
        result["calibration"] = summary
        result["gates"]["calibration_passed"] = summary["passed"] is True
        stage = "source_review"
        _source_review(evidence["source_review"], cases, records, root)
        result["gates"]["source_review_valid"] = True
        stage = "witness_audit"
        _witness_audit(evidence["witness_audit"], packet, [left, right])
        result["gates"]["witness_audit_valid"] = True
        stage = "provenance"
        _provenance(evidence["provenance"], packet, [left, right], evidence["freeze"])
        result["gates"]["fresh_review_provenance"] = True
        result.update(evidence_files=dict(EVIDENCE_FILES),
                      evidence_sha256={key: digest(value) for key, value in evidence.items()},
                      evidence_file_sha256={key: file_hash(root / name) for key, name in EVIDENCE_FILES.items()},
                      fixture_sha256=file_hash(root / "fixtures.py"), rubric_sha256=file_hash(root / "RUBRIC.md"),
                      evaluation_cases_sha256=digest(cases), calibration_records_sha256=digest(records))
        result["ready_for_acquisition"] = all(result["gates"].values())
        result["status"] = "ready" if result["ready_for_acquisition"] else "not_ready"
        if not result["ready_for_acquisition"]:
            result["refusal"] = {"stage": "calibration", "code": "calibration_failed"}
    except Exception as exc:
        result["refusal"] = {"stage": stage,
                             "code": str(exc) if isinstance(exc, EvidenceError) else "evidence_invalid"}
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("pack-calibration", "freeze", "readiness", "pack-evaluation", "evaluate"))
    parser.add_argument("--campaign", choices=("reserved24",))
    for name in ("packet", "a", "b", "output"):
        parser.add_argument("--" + name, type=Path)
    args = parser.parse_args(argv)
    try:
        if args.action == "freeze":
            value = freeze()
        elif args.action == "readiness":
            value = build_readiness()
            write_new("readiness.json", value)
            write_new("calibration-summary.json", value.get("calibration", {"status": "not_ready", "refusal": value.get("refusal")}))
        else:
            if args.output is None:
                raise EvidenceError("output_required")
            if args.action == "pack-calibration":
                value = calibration_packet(_fixtures(HERE).calibration_records())
            else:
                if args.campaign != "reserved24":
                    raise EvidenceError("reserved24_required")
                acquire = load_private(HERE / "acquire.py")
                plan, episodes, manifest = acquire.load_campaign(args.campaign, root=HERE)
                if args.action == "pack-evaluation":
                    value, _ = evaluation_packet(plan, episodes)
                else:
                    if any(path is None for path in (args.packet, args.a, args.b)):
                        raise EvidenceError("evaluation_reviews_required")
                    paths = [p if p.is_absolute() else HERE / p for p in (args.packet, args.a, args.b)]
                    value = summarize(plan, episodes, *(read_json(p) for p in paths))
                    value["acquisition"] = acquisition_metrics(episodes, manifest)
                    value["acquisition_integrity"] = {"verified_load": True, **{key: manifest[key] for key in
                        ("frozen_before", "frozen_after", "route_drift", "plan_sha256")}}
            write_new(args.output, value, post_acquisition=args.action in ("pack-evaluation", "evaluate"))
        print(json.dumps({"status": value.get("status", "written"), "sha256": digest(value),
                          "refusal": value.get("refusal")}, sort_keys=True))
        return 1 if (value.get("ready_for_acquisition") is False
                     or value.get("reference_gate_passed") is False) else 0
    except Exception as exc:
        print(json.dumps({"status": "refused", "code": str(exc) if isinstance(exc, EvidenceError) else "evidence_invalid"}))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
