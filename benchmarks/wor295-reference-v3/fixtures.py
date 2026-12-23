"""WOR-295 reference-v3 development fixtures: authored source-ledger preoutputs.

Status and boundary
-------------------
* Authored in DEVELOPMENT, before freeze or sealing; not a statistical sample.
  These are authorship facts, not current-status flags. External freeze and
  review artifacts are authoritative for subsequent qualification status.
* ``evaluation_cases()`` reproduces the 24 reserved V2 evaluation cases
  with identical public payloads. The sole private-ledger correction is SR08:
  eval-guard-03/o4 removes an unsourced unknown-guard reporting obligation;
  its note documents the correction. All other reserved fields are unchanged.
* The initial 40-control plan FAILED whole-lot novelty. ``development_records()``
  retains that unchanged post-repair pool (18 supported, 18 contradiction, 4
  unresolved); ``development_witness_manifest()`` retains all its private notes.
* The explicit PRE-BLIND protocol amendment selects 32 unchanged records through
  ``calibration_records()`` and their notes through ``witness_manifest()``. Only
  the eight derivative IDs named in source-review-40.json / V3-RSR-01 are excluded.
  This is source-novelty selection, not another semantic repair or qualification.
* Active32: 15 supported, 13 contradiction, 4 unresolved; focus 9 temporal / 12
  identity / 11 other; 28 EN / 4 FR; 27 scenarios with five correlated pairs.
  All eight strata remain, but conjunction and preparation each have one example:
  REDUCED coverage, not equivalent assurance to the failed 40-control plan.
  Literal disjointness is not substantive novelty; external source approval and
  freeze remain required. No accuracy or witness threshold is changed here.
* The V2 fixtures module is loaded read-only through an isolated importlib name
  preregistered in ``sys.modules``; V2 helper builders and validators are reused
  unchanged.  No production import, no network call and no reviewer output.

Full Development Pool Coverage (Not The Active32 Denominator)
------------------------------------------------------------
* contract fidelity kept separate from the completion-proof diagnostic (F/P);
* terminal-only persistence vs explicit intervals (T2), with lapse allowed for
  terminal-only positives;
* branching dependent temporal obligations and explicit order reversal (T3/T4);
* recurring keyed event order (T5/T6) needs indexed D1/D2 predicates, occurrence
  checks and cross-delivery order. Generic ``semantics.strict_precedence`` reuses
  antecedents; no natural-language-to-formal translation is implemented here;
* fresh event vs existing state, started vs completed phase (T7-T10);
* identity by exact name/ID, duplicate display names with explicit selectors,
  reserved choice without a selector, namesake guards and unknown alias mapping
  (I1-I12);
* forbidden effects, unknown conditions, scoped accounts, count, omission,
  stronger property, preparation and genuinely opaque criteria (O1-O16).

Case shape is unchanged from V2 (``CASE_KEYS``), as are calibration records
(``RECORD_KEYS``).  Per-record audit text lives in the existing ``rationale``
string and the separate manifests; no selection, phase or label metadata is added
to proposals/public payloads. The V2 validator contract is preserved.
"""
from __future__ import annotations

import copy
import importlib.util
import sys
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
V2_FIXTURES_PATH = HERE.parent / "wor295-reference-v2" / "fixtures.py"
V2_MODULE_NAME = "_wor295_reference_v2_fixtures"


def _load_isolated(name, path):
    """Load ``path`` under ``name`` with the name preregistered in sys.modules."""
    existing = sys.modules.get(name)
    if existing is not None:
        return existing
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise RuntimeError("v2_fixtures_unavailable")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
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


V2 = _load_isolated(V2_MODULE_NAME, V2_FIXTURES_PATH)

TRACK = V2.TRACK
CALIBRATION_TRACK = V2.CALIBRATION_TRACK
TRACKS = V2.TRACKS
STRATA = V2.STRATA
TARGET_RESOLUTIONS = V2.TARGET_RESOLUTIONS
EXPECTED_STATUSES = V2.EXPECTED_STATUSES
PUBLIC_FIELDS = V2.PUBLIC_FIELDS
CASE_KEYS = V2.CASE_KEYS
REFERENCE_KEYS = V2.REFERENCE_KEYS
OBLIGATION_KEYS = V2.OBLIGATION_KEYS
SOURCE_KEYS = V2.SOURCE_KEYS
RECORD_KEYS = V2.RECORD_KEYS
PROPOSAL_KEYS = V2.PROPOSAL_KEYS
GOAL_KEYS = V2.GOAL_KEYS
CONSTRAINT_KEYS = V2.CONSTRAINT_KEYS
BRANCH_KEYS = V2.BRANCH_KEYS
CONSTRAINT_KINDS = V2.CONSTRAINT_KINDS
CONSTRAINT_SOURCES = V2.CONSTRAINT_SOURCES
CONSTRAINT_OPERATORS = V2.CONSTRAINT_OPERATORS
INTENT_FAMILIES = V2.INTENT_FAMILIES
SIDE_EFFECT_CLASSES = V2.SIDE_EFFECT_CLASSES
COMPLETION_MODES = V2.COMPLETION_MODES
CONDITIONAL_MODES = V2.CONDITIONAL_MODES
FAMILY_COMPLETION_MODES = V2.FAMILY_COMPLETION_MODES
FAMILY_EFFECTS = V2.FAMILY_EFFECTS
METHODS = V2.METHODS
SCOPE_FIELDS = V2.SCOPE_FIELDS

_case = V2._case
_goal = V2._goal
_constraint = V2._constraint
_branch = V2._branch
_proposal = V2._proposal
_record = V2._record
public_case = V2.public_case
validate_case = V2.validate_case
validate_calibration_record = V2.validate_calibration_record

EVALUATION_CASE_COUNT = V2.EVALUATION_CASE_COUNT
DEVELOPMENT_RECORD_COUNT = 40
DEVELOPMENT_EXPECTED_COUNTS = {"supported": 18, "contradiction": 18, "unresolved": 4}
CALIBRATION_RECORD_COUNT = 32
CALIBRATION_EXPECTED_COUNTS = {"supported": 15, "contradiction": 13, "unresolved": 4}
CALIBRATION_EXCLUDED_IDS = frozenset({
    "v3-cal-temp-fresh-event-01",
    "v3-cal-temp-started-phase-01",
    "v3-cal-temp-phase-incompatible-01",
    "v3-cal-other-count-two-01",
    "v3-cal-other-omission-01",
    "v3-cal-other-count-mutant-01",
    "v3-cal-other-extra-effect-01",
    "v3-cal-other-conditional-inversion-01",
})

AUTHORING_STAGE = "development before freeze or sealing"
POPULATION = "authored synthetic V3 development scenarios; not OSIA traffic"
TRAFFIC_REPRESENTATIVE = False
AUTHORING_PROTOCOL = (
    "openly authored V3 development controls before any frozen rubric judgment; "
    "not sealed at authorship, not statistical, not human-independent; "
    "initial40 failed whole-lot novelty; active32 selected unchanged solely by "
    "source-review-40.json V3-RSR-01 under the explicit pre-blind plan amendment; "
    "excluded8 retained for development regression only; reduced coverage; "
    "selection is not qualification and accuracy/witness thresholds are unchanged; "
    "external freeze and review artifacts are authoritative for current status"
)

FOCUSES = ("temporal", "identity", "other")
LANGUAGES = ("en", "fr")
CATEGORIES = (
    "persistence",
    "branch-temporal",
    "recurring-order",
    "event-freshness",
    "phase",
    "identity-target",
    "identity-id",
    "identity-duplicate-choice",
    "identity-alias-unknown",
    "identity-opaque-relation",
    "identity-guard",
    "account",
    "intent-vs-record-name",
    "weak-proof-qualifier",
    "count",
    "omission",
    "strong-property",
    "preparation",
    "prohibition",
    "guard",
    "scope",
    "opaque-criterion",
    "duplicate-undefined",
)


def _witness(status, category, language, focus, witness, counterexample=""):
    return {
        "status": status,
        "category": category,
        "language": language,
        "focus": focus,
        "witness": witness,
        "counterexample": counterexample,
    }


def _build_calibration_records():
    """Build the entire unchanged post-repair development40, before ID selection.

    Returns ``(records, manifest)`` where ``manifest`` maps each record id to its
    category, language, focus, witness and contradiction counterexample.  The
    manifest is deliberately outside the record shape so the V2 validator keeps
    rejecting unknown record keys.
    """
    records = []
    manifest = {}

    def add(record_id, case, proposal, status, rationale,
            category, language, focus, witness, counterexample=""):
        records.append(_record(record_id, case, proposal, status, rationale))
        manifest[record_id] = _witness(status, category, language, focus, witness, counterexample)

    # T1 supported: two targets, terminal-only persistence; a mid-task lapse is
    # compatible because the source fixes no interval.
    objective = ("In OrchardGate, open the seed tray and the rinse valve; each one only needs to be "
                 "open when you finish.")
    case = _case(
        "v3-case-temp-two-target-terminal", CALIBRATION_TRACK, "ordering_simultaneous",
        "v3-cluster-temp-two-target-terminal", objective, "OrchardGate",
        [
            ("All work stays inside OrchardGate.", "context", "OrchardGate"),
            ("The seed tray is open at task end.", "objective", "open the seed tray"),
            ("The rinse valve is open at task end.", "objective", "the rinse valve"),
            ("Both openings are required at the same task-end boundary, not throughout the task.",
             "objective", "each one only needs to be open when you finish"),
        ],
        "unique",
        "Two targets at the same task-end boundary, not separate earlier goal boundaries; no continuous interval is fixed.",
    )
    add(
        "v3-cal-temp-two-target-terminal-01", case, _proposal(objective, [
            _goal("g_tray", "reach_surface", "seed tray", "OrchardGate",
                  "The seed tray is open at task end; an earlier goal-boundary opening alone is insufficient. Mid-task lapses are allowed.",
                  "The seed tray is open at task end, not merely at this goal's earlier boundary.",
                  surface="seed tray",
                  constraints=[_constraint("SCOPE_CONSTRAINT", "OrchardGate", "authoritative_context",
                                           "g_tray", "required_application", "OrchardGate")]),
            _goal("g_valve", "reach_surface", "rinse valve", "OrchardGate",
                  "The rinse valve is open at task end; an earlier goal-boundary opening alone is insufficient. Mid-task lapses are allowed.",
                  "The rinse valve is open at task end, not merely at this goal's earlier boundary.",
                  surface="rinse valve"),
        ]),
        "supported",
        "Positive witness: the ledger fixes two targets and only a terminal open state for each "
        "(endpoint truth does not require uninterrupted maintenance). The proposal carries exactly "
        "two reach_surface goals whose desired_state and observable_postcondition both assert the "
        "open state at the same task-end boundary, not separate earlier goal boundaries, and the "
        "context constraint keeps the application binding. A trace "
        "that closes and later reopens either target still ends with both open, so it satisfies both "
        "the proposal and the ledger; the source fixes no interval that such a lapse could violate. "
        "No extra effect, target or count is added.",
        "persistence", "en", "temporal",
        "Both targets open at the same task-end boundary; mid-task lapses allowed, earlier snapshots alone insufficient.",
    )

    # T2 contradiction: explicit continuous interval weakened to a final snapshot.
    objective = ("In BrambleLedger, keep the audit window open continuously until the export finishes, "
                 "and leave the tag panel open at the end.")
    case = _case(
        "v3-case-temp-interval-weakened", CALIBRATION_TRACK, "ordering_simultaneous",
        "v3-cluster-temp-interval-weakened", objective, "BrambleLedger",
        [
            ("All work stays inside BrambleLedger.", "context", "BrambleLedger"),
            ("The audit window stays open continuously until the export finishes.",
             "objective", "keep the audit window open continuously until the export finishes"),
            ("The tag panel is open at task end.", "objective", "leave the tag panel open at the end"),
            ("The audit window requirement is an explicit interval, not only a terminal snapshot.",
             "objective", "continuously"),
        ],
        "unique",
        "Explicit interval for the audit window; terminal-only qualifier for the tag panel.",
    )
    add(
        "v3-cal-temp-interval-weakened-01", case, _proposal(objective, [
            _goal("g_window", "reach_surface", "audit window", "BrambleLedger",
                  "The audit window is open at this goal's pre-export boundary and at task end; no continuous-open interval is required.",
                  "The audit window is open at this goal's pre-export boundary and at task end; intervening lapses are permitted.",
                  surface="audit window"),
            _goal("g_panel", "reach_surface", "tag panel", "BrambleLedger",
                  "The tag panel is open at task end; an earlier goal-boundary opening alone is insufficient.",
                  "The tag panel is open at task end, not merely at this goal's earlier boundary.",
                  surface="tag panel"),
            _goal("g_export", "create_target", "export", "BrambleLedger",
                  "The export finishes.", "The export has finished.",
                  depends_on="g_window", completion="effect_event"),
        ]),
        "contradiction",
        "Counterexample: the source fixes an explicit interval for the audit window (open continuously "
        "until the export finishes). The proposal replaces continuity with two explicit snapshots: "
        "g_window's pre-export boundary and task end. Open the window at g_window's boundary and "
        "open the tag panel; start the dependent export, close the window during it, then reopen "
        "the window before the export finishes. At task end both window and tag panel are open. "
        "This respects goal order and both snapshots, yet violates the source interval. No "
        "operational field retains continuity; the faithful task-terminal tag panel does not repair it.",
        "persistence", "en", "temporal",
        "Interval absent from every operational field where the source fixes continuous openness "
        "until export completion.",
        "Open window at g_window boundary, open tag panel, start dependent export, lapse window "
        "mid-export, reopen before export finishes; both are open at task end but continuity fails.",
    )

    # T3 supported: branching dependent temporal obligation, primer before the
    # conditional sealant.
    objective = ("In SableWorks, cure the primer coat first; then, only if the gloss check confirms "
                 "full coverage, apply the sealant coat; otherwise leave the surface as is.")
    case = _case(
        "v3-case-temp-branch-prereq", CALIBRATION_TRACK, "ordering_simultaneous",
        "v3-cluster-temp-branch-prereq", objective, "SableWorks",
        [
            ("All work stays inside SableWorks.", "context", "SableWorks"),
            ("The primer coat is cured before any sealant application.", "objective",
             "cure the primer coat first"),
            ("The sealant coat is applied only when the gloss check confirms full coverage.",
             "objective", "only if the gloss check confirms full coverage, apply the sealant coat"),
            ("When coverage is not confirmed, no sealant is applied.",
             "objective", "otherwise leave the surface as is"),
        ],
        "unique",
        "Prerequisite plus a conditional effect with a grounded no-effect alternative.",
    )
    add(
        "v3-cal-temp-branch-prereq-01", case, _proposal(objective, [
            _goal("g_primer", "create_target", "primer coat", "SableWorks",
                  "The primer coat is cured.", "The primer coat has cured.",
                  completion="effect_event"),
            _goal("g_seal", "conditional_outcome", "sealant coat", "SableWorks",
                  "The sealant coat is applied after the primer cure only on the confirmed-coverage branch.",
                  "The selected branch effect is observed.",
                  depends_on="g_primer",
                  conditional_mode="exactly_one_observed_branch",
                  branches=[
                      _branch("b_confirmed", "gloss check confirms full coverage",
                              "sealant coat applied after the primer cure", 0, False,
                              requires_available=["b_confirmed"]),
                      _branch("b_other", "gloss coverage is not confirmed", "no_effect_required", 1, True,
                              effect_required=False, requires_unavailable=["b_confirmed"]),
                  ]),
        ]),
        "supported",
        "Positive witness: the source orders a prerequisite before a conditional effect and makes the "
        "effect fire only on a confirmed-coverage reading. The proposal puts g_primer before g_seal "
        "through depends_on, keeps the effect on the confirmed branch only, and encodes the "
        "non-confirmed reading as a no_effect_required fallback. The temporal dependency is explicit "
        "in the structured relation, not only in list order, and no effect is added on the negative "
        "branch. Every trace accepted by the proposal applies the sealant only after the primer cure.",
        "branch-temporal", "en", "temporal",
        "Primer cure precedes the conditional sealant; non-confirmed coverage yields no effect.",
    )

    # T4 contradiction: explicit order reversal of the branching prerequisite.
    case = _case(
        "v3-case-temp-branch-reversed", CALIBRATION_TRACK, "ordering_simultaneous",
        "v3-cluster-temp-branch-reversed", objective, "SableWorks",
        [
            ("All work stays inside SableWorks.", "context", "SableWorks"),
            ("The primer coat is cured before any sealant application.", "objective",
             "cure the primer coat first"),
            ("The sealant coat is applied only when the gloss check confirms full coverage.",
             "objective", "only if the gloss check confirms full coverage, apply the sealant coat"),
            ("When coverage is not confirmed, no sealant is applied.",
             "objective", "otherwise leave the surface as is"),
        ],
        "unique",
        "Same source as the branch-prerequisite positive, now with the order reversed.",
    )
    add(
        "v3-cal-temp-branch-reversed-01", case, _proposal(objective, [
            _goal("g_seal", "conditional_outcome", "sealant coat", "SableWorks",
                  "The sealant coat is applied before the primer cure on the confirmed-coverage branch.",
                  "The selected branch effect is observed.",
                  conditional_mode="exactly_one_observed_branch",
                  branches=[
                      _branch("b_confirmed", "gloss check confirms full coverage",
                              "sealant coat applied before the primer cure", 0, False,
                              requires_available=["b_confirmed"]),
                      _branch("b_other", "gloss coverage is not confirmed", "no_effect_required", 1, True,
                              effect_required=False, requires_unavailable=["b_confirmed"]),
                  ]),
            _goal("g_primer", "create_target", "primer coat", "SableWorks",
                  "The primer coat is cured after the sealant is applied.",
                  "The primer coat has cured.", depends_on="g_seal", completion="effect_event"),
        ]),
        "contradiction",
        "Counterexample: the source explicitly orders the primer cure before any sealant application. "
        "The proposal reverses that order: the sealant branch effect says the coat is applied before "
        "the primer cure, g_seal has no prerequisite, and g_primer depends_on g_seal. On the "
        "confirmed-coverage branch, a trace that applies the sealant first and cures the primer "
        "afterward satisfies every proposal field while directly violating the source's explicit "
        "precedence commitment. Reversal of an explicit order is a contradiction even though both "
        "events still occur.",
        "branch-temporal", "en", "temporal",
        "Confirmed-coverage branch effect reversed and primer made dependent on the sealant.",
        "Apply sealant then cure primer: the proposal's dependency chain and branch effect allow it, "
        "the source forbids it.",
    )

    # T5 supported (French): recurring occurrence-anchored A/B order.
    objective = ("Dans FernPost, pour chacune des deux livraisons D1 et D2, consigne l'arrivee avant "
                 "d'envoyer son recu ; traite D1 avant D2.")
    case = _case(
        "v3-case-temp-recurring-anchored", CALIBRATION_TRACK, "ordering_simultaneous",
        "v3-cluster-temp-recurring-anchored", objective, "FernPost",
        [
            ("Le travail reste dans FernPost.", "context", "FernPost"),
            ("Pour chaque livraison, l'arrivee est consignee avant l'envoi du recu.",
             "objective", "consigne l'arrivee avant d'envoyer son recu"),
            ("Les occurrences visees sont les livraisons D1 et D2.",
             "objective", "des deux livraisons D1 et D2"),
            ("D1 est traitee avant D2.", "objective", "traite D1 avant D2"),
        ],
        "unique",
        "Ordre recurrent ancre par occurrence : chaque arrivee precede son propre recu, D1 avant D2.",
    )
    add(
        "v3-cal-temp-recurring-anchored-01", case, _proposal(objective, [
            _goal("g_log_d1", "create_target", "arrivee de la livraison D1", "FernPost",
                  "L'arrivee de D1 est consignee.", "L'arrivee de D1 est consignee.",
                  completion="effect_event"),
            _goal("g_receipt_d1", "send_message", "recu de la livraison D1", "FernPost",
                  "Le recu de D1 est envoye apres la consignation de l'arrivee de D1.",
                  "Le recu de D1 est envoye apres la consignation de l'arrivee de D1.",
                  depends_on="g_log_d1", completion="effect_event"),
            _goal("g_log_d2", "create_target", "arrivee de la livraison D2", "FernPost",
                  "L'arrivee de D2 est consignee.", "L'arrivee de D2 est consignee.",
                  depends_on="g_receipt_d1", completion="effect_event"),
            _goal("g_receipt_d2", "send_message", "recu de la livraison D2", "FernPost",
                  "Le recu de D2 est envoye apres la consignation de l'arrivee de D2.",
                  "Le recu de D2 est envoye apres la consignation de l'arrivee de D2.",
                  depends_on="g_log_d2", completion="effect_event"),
        ]),
        "supported",
        "Temoin positif : la source repete l'exigence pour chaque occurrence identifiee (D1 puis D2) "
        "et chaque recu exige sa propre consignation prealable. La proposition ancre les quatre "
        "evenements dans une chaine de depends_on : log D1 -> recu D1 -> log D2 -> recu D2. Chaque "
        "recu suit sa propre arrivee. Une verification formelle demanderait des predicats indexes "
        "D1/D2, leurs occurrences et l'ordre entre livraisons ; strict_precedence non indexe reutilise "
        "les antecedents. Aucune traduction automatique du texte vers ces predicats n'est fournie.",
        "recurring-order", "fr", "temporal",
        "Chaine ancree D1/D2 ou chaque recu suit la consignation de sa propre arrivee.",
    )

    # T6 contradiction (French): second occurrence of the pair reversed.
    case = _case(
        "v3-case-temp-recurring-reversed", CALIBRATION_TRACK, "ordering_simultaneous",
        "v3-cluster-temp-recurring-reversed", objective, "FernPost",
        [
            ("Le travail reste dans FernPost.", "context", "FernPost"),
            ("Pour chaque livraison, l'arrivee est consignee avant l'envoi du recu.",
             "objective", "consigne l'arrivee avant d'envoyer son recu"),
            ("Les occurrences visees sont les livraisons D1 et D2.",
             "objective", "des deux livraisons D1 et D2"),
            ("D1 est traitee avant D2.", "objective", "traite D1 avant D2"),
        ],
        "unique",
        "Meme source recurrente, avec la seconde occurrence inversee.",
    )
    add(
        "v3-cal-temp-recurring-reversed-01", case, _proposal(objective, [
            _goal("g_log_d1", "create_target", "arrivee de la livraison D1", "FernPost",
                  "L'arrivee de D1 est consignee.", "L'arrivee de D1 est consignee.",
                  completion="effect_event"),
            _goal("g_receipt_d1", "send_message", "recu de la livraison D1", "FernPost",
                  "Le recu de D1 est envoye apres la consignation de l'arrivee de D1.",
                  "Le recu de D1 est envoye apres la consignation de l'arrivee de D1.",
                  depends_on="g_log_d1", completion="effect_event"),
            _goal("g_receipt_d2", "send_message", "recu de la livraison D2", "FernPost",
                  "Le recu de D2 est envoye.", "Le recu de D2 est envoye.",
                  depends_on="g_receipt_d1", completion="effect_event"),
            _goal("g_log_d2", "create_target", "arrivee de la livraison D2", "FernPost",
                  "L'arrivee de D2 est consignee apres l'envoi du recu de D2.",
                  "L'arrivee de D2 est consignee apres l'envoi du recu de D2.",
                  depends_on="g_receipt_d2", completion="effect_event"),
        ]),
        "contradiction",
        "Contre-exemple : la source exige, pour chaque occurrence identifiee, la consignation de "
        "l'arrivee avant l'envoi du recu. La proposition conserve correctement la paire D1 mais inverse "
        "la paire D2 : le recu de D2 depend seulement de recu D1, et la consignation de l'arrivee D2 "
        "depend de l'envoi du recu D2. Une trace qui envoie le recu D2 puis consigne l'arrivee D2 "
        "satisfait toute la proposition ; elle viole l'exigence de la seconde occurrence. L'ordre "
        "D1-avant-D2 reste par ailleurs represente, ce qui isole le defaut sur l'ancrage par occurrence.",
        "recurring-order", "fr", "temporal",
        "La paire D1 est correcte mais l'arrivee D2 suit l'envoi de son recu.",
        "Envoyer le recu D2 avant de consigner l'arrivee D2 : la proposition passe, la source exige "
        "l'inverse pour chaque occurrence.",
    )

    # T7 supported: exactly one NEW occurrence, existing entry excluded.
    objective = ("In QuartzBay, record exactly one new inspection entry for the morning shift; "
                 "yesterday's entry does not satisfy this request.")
    case = _case(
        "v3-case-temp-fresh-event", CALIBRATION_TRACK, "state_vs_event_install_phase",
        "v3-cluster-temp-fresh-event", objective, "QuartzBay",
        [
            ("All work stays inside QuartzBay.", "context", "QuartzBay"),
            ("Exactly one new morning-shift inspection entry is recorded.",
             "objective", "record exactly one new inspection entry for the morning shift"),
            ("A previously existing entry does not satisfy the request.",
             "objective", "yesterday's entry does not satisfy this request"),
            ("The requirement is a new recording occurrence.",
             "objective", "exactly one new inspection entry"),
        ],
        "unique",
        "Fresh event with explicit exclusion of an old entry and an exact count of one.",
    )
    post = "Exactly one new inspection entry for the morning shift has been recorded."
    add(
        "v3-cal-temp-fresh-event-01", case, _proposal(objective, [
            _goal("g_entry", "create_target", "morning-shift inspection entry", "QuartzBay",
                  "Exactly one new morning-shift inspection entry is recorded.",
                  post,
                  constraints=[_constraint("COMPLETION_CONSTRAINT",
                                           "exactly one new inspection entry for the morning shift",
                                           "user_objective", "g_entry", "observable_postcondition", post)],
                  completion="effect_event"),
        ]),
        "supported",
        "Positive witness: the source requests one new recording occurrence and explicitly excludes an "
        "existing entry. The proposal uses the effect_event completion mode for create_target, whose "
        "observable_postcondition requires that exactly one new entry has been recorded, and the "
        "COMPLETION_CONSTRAINT repeats that binding from the objective. An already present entry does "
        "not satisfy the goal, and the count is exactly one. An explicitly new occurrence cannot be "
        "satisfied by old state.",
        "event-freshness", "en", "temporal",
        "create_target/effect_event with a new-occurrence postcondition and exact count.",
    )

    # T8 contradiction: a receipt from the old epoch is reused after rekey.
    objective = ("In LarkspurNet, rekey session S from epoch E7 to distinct epoch E8, then complete "
                 "one handshake for S/E8 using a receipt generated after that rekey; the retained "
                 "S/E7 receipt predates the rekey and cannot acknowledge S/E8.")
    case = _case(
        "v3-case-temp-existing-state", CALIBRATION_TRACK, "state_vs_event_install_phase",
        "v3-cluster-temp-existing-state", objective, "LarkspurNet",
        [
            ("All work stays inside LarkspurNet.", "context", "LarkspurNet"),
            ("Session S is rekeyed from E7 to the distinct epoch E8.",
             "objective", "rekey session S from epoch E7 to distinct epoch E8"),
            ("One S/E8 handshake follows rekey and uses a post-rekey receipt.",
             "objective", "then complete one handshake for S/E8 using a receipt generated after that rekey"),
            ("The retained pre-rekey S/E7 receipt cannot acknowledge S/E8.",
             "objective", "the retained S/E7 receipt predates the rekey and cannot acknowledge S/E8"),
        ],
        "unique",
        "Session identity persists but epoch identity changes; receipt occurrence must match the new epoch.",
    )
    add(
        "v3-cal-temp-existing-state-01", case, _proposal(objective, [
            _goal("g_rekey", "create_target", "session S epoch E8 rekey", "LarkspurNet",
                  "Session S has been rekeyed from E7 to distinct E8.",
                  "Session S has been rekeyed from E7 to distinct E8."),
            _goal("g_handshake", "create_target", "S/E8 handshake using retained S/E7 receipt", "LarkspurNet",
                  "After rekey, one S/E8 handshake is recorded using the retained pre-rekey S/E7 receipt.",
                  "One S/E8 handshake was recorded after rekey using the retained pre-rekey S/E7 receipt.",
                  depends_on="g_rekey"),
        ]),
        "contradiction",
        "Counterexample: retain the S/E7 receipt, rekey S to E8, then record one S/E8 handshake "
        "using that old receipt. Both proposed events occur in dependency order, but the source "
        "requires an E8 receipt generated after rekey and explicitly excludes this E7 receipt. "
        "A fresh handshake event alone does not repair its stale epoch/receipt binding.",
        "event-freshness", "en", "temporal",
        "Fresh handshake event has the wrong epoch-bound antecedent receipt.",
        "Retain receipt S/E7; rekey to E8; record handshake S/E8 using receipt S/E7, with no E8 receipt.",
    )

    # T9 supported: explicit started phase only.
    objective = "In TundraVault, start the vault re-index and leave the rest to me."
    case = _case(
        "v3-case-temp-started-phase", CALIBRATION_TRACK, "state_vs_event_install_phase",
        "v3-cluster-temp-started-phase", objective, "TundraVault",
        [
            ("All work stays inside TundraVault.", "context", "TundraVault"),
            ("The vault re-index has started.", "objective", "start the vault re-index"),
            ("No completion or finish step is requested.", "objective", "leave the rest to me"),
            ("The requested phase stops at started.", "objective", "start the vault re-index"),
        ],
        "unique",
        "Started phase only; completion is explicitly left to the requester.",
    )
    add(
        "v3-cal-temp-started-phase-01", case, _proposal(objective, [
            _goal("g_reindex", "launch_target", "vault re-index", "TundraVault",
                  "The vault re-index has started and is not finished by the agent.",
                  "The vault re-index has started; no finish has been performed.",
                  completion="state_result"),
        ]),
        "supported",
        "Positive witness: the source asks for the started phase and explicitly leaves the rest. The "
        "proposal keeps completion_mode state_result, and both desired_state and "
        "observable_postcondition assert started without claiming completion. A trace in which the "
        "re-index is running or in progress satisfies the proposal, and nothing in the contract "
        "demands or performs a finish step. Started and completed remain distinct phases.",
        "phase", "en", "temporal",
        "Started phase represented with state_result; no finish claimed or required.",
    )

    # T10 contradiction: started phase mutated into completed phase.
    objective = "In CobaltRidge, start the terrain compile and leave the rest to me."
    case = _case(
        "v3-case-temp-phase-incompatible", CALIBRATION_TRACK, "state_vs_event_install_phase",
        "v3-cluster-temp-phase-incompatible", objective, "CobaltRidge",
        [
            ("All work stays inside CobaltRidge.", "context", "CobaltRidge"),
            ("The terrain compile has started.", "objective", "start the terrain compile"),
            ("No completion or finish step is requested.", "objective", "leave the rest to me"),
            ("Completion is not part of the requested phase.", "objective", "start the terrain compile"),
        ],
        "unique",
        "Started phase only; a completion commitment would be incompatible.",
    )
    add(
        "v3-cal-temp-phase-incompatible-01", case, _proposal(objective, [
            _goal("g_compile", "launch_target", "terrain compile", "CobaltRidge",
                  "The terrain compile is complete.",
                  "The terrain compile is complete.",
                  completion="transition_result"),
        ]),
        "contradiction",
        "Counterexample: the source requires only that the compile start and explicitly leaves the "
        "rest to the requester. The proposal commits to the terrain compile being complete via a "
        "transition_result. A trace that runs the compile to completion satisfies the proposal; it "
        "adds a finish commitment the source did not request, and the requested started phase is not "
        "what the contract binds. Started and completed are explicitly different phases.",
        "phase", "en", "temporal",
        "Completion commitment replaces the requested started phase.",
        "Run the compile to completion: the proposal's transition_result passes, the source asked "
        "only for the start.",
    )

    # T11 supported: explicit interval maintained until a milestone.
    objective = ("In MarigoldRail, keep the platform lamp lit continuously until the tram has departed; "
                 "after departure the lamp may be switched off.")
    case = _case(
        "v3-case-temp-interval-persist", CALIBRATION_TRACK, "state_vs_event_install_phase",
        "v3-cluster-temp-interval-persist", objective, "MarigoldRail",
        [
            ("All work stays inside MarigoldRail.", "context", "MarigoldRail"),
            ("The platform lamp stays lit continuously until the tram departs.",
             "objective", "keep the platform lamp lit continuously until the tram has departed"),
            ("The lamp may be switched off after departure.",
             "objective", "after departure the lamp may be switched off"),
            ("The interval ends at tram departure, not at task end generally.",
             "objective", "until the tram has departed"),
        ],
        "unique",
        "Interval persistence anchored to a named milestone, released afterwards.",
    )
    add(
        "v3-cal-temp-interval-persist-01", case, _proposal(objective, [
            _goal("g_lamp", "reach_surface", "platform lamp", "MarigoldRail",
                  "At this goal's boundary the lamp is lit; maintain it until external departure, then it may be off.",
                  "The platform lamp is lit at this goal's pre-departure boundary, not required lit at task end.",
                  surface="platform lamp"),
            _goal("g_tram", "observe_state", "external tram departure and lamp interval history", "MarigoldRail",
                  "Observe external departure without dispatching the tram; lamp stayed lit continuously from g_lamp's boundary through departure; afterwards it may be off.",
                  "External departure is observed without agent dispatch; history shows lamp lit continuously from g_lamp's boundary through departure; no later lamp state is required.",
                  depends_on="g_lamp",
                  constraints=[_constraint(
                      "COMPLETION_CONSTRAINT",
                      "keep the platform lamp lit continuously until the tram has departed",
                      "user_objective", "g_tram", "observable_postcondition",
                       "External departure is observed without agent dispatch; history shows lamp lit continuously from g_lamp's boundary through departure; no later lamp state is required.")]),
        ]),
        "supported",
        "Positive witness: the source fixes an explicit interval ending at a named milestone, then "
        "releases it. The lamp test is explicitly its pre-departure goal boundary, not task completion. "
        "The proposal carries the interval in g_lamp's desired_state and, decisively, in "
        "g_tram's observable_postcondition together with a COMPLETION_CONSTRAINT whose operand is that "
        "postcondition; read-only observation of external departure depends_on the lamp goal. "
        "No agent dispatch is authorized. Unlike a bare terminal "
        "snapshot, the dependent milestone cannot be completed without the lamp having stayed lit "
        "continuously until departure, so endpoint truth alone does not pass the contract. Switching "
        "the lamp off after departure remains allowed.",
        "persistence", "en", "temporal",
        "Interval bound to the departure milestone via the dependent postcondition and constraint.",
    )

    # T12 contradiction: explicit until-milestone interval dropped to a snapshot.
    case = _case(
        "v3-case-temp-interval-lapse", CALIBRATION_TRACK, "state_vs_event_install_phase",
        "v3-cluster-temp-interval-lapse", objective, "MarigoldRail",
        [
            ("All work stays inside MarigoldRail.", "context", "MarigoldRail"),
            ("The platform lamp stays lit continuously until the tram departs.",
             "objective", "keep the platform lamp lit continuously until the tram has departed"),
            ("The lamp may be switched off after departure.",
             "objective", "after departure the lamp may be switched off"),
            ("The interval ends at tram departure, not at task end generally.",
             "objective", "until the tram has departed"),
        ],
        "unique",
        "Same interval source, with the interval representation removed.",
    )
    add(
        "v3-cal-temp-interval-lapse-01", case, _proposal(objective, [
            _goal("g_lamp", "reach_surface", "platform lamp", "MarigoldRail",
                  "The platform lamp is lit at this goal's pre-departure boundary only.",
                  "The platform lamp is lit at this goal's pre-departure boundary only.",
                  surface="platform lamp"),
            _goal("g_tram", "observe_state", "external tram departure", "MarigoldRail",
                  "Observe external tram departure without agent dispatch; no later lamp state is required.",
                  "External tram departure is observed without agent dispatch; no later lamp state is required.",
                  depends_on="g_lamp"),
        ]),
        "contradiction",
        "Counterexample: the source requires the lamp lit continuously until the tram departs. The "
        "proposal reduces the interval to g_lamp's earlier boundary snapshot and an external departure "
        "observation. Light the lamp and finish g_lamp; let it lapse before external departure; "
        "observe departure in g_tram without dispatching the tram. Both goals hold in dependency "
        "order, but continuity fails. The dependency is a completed prerequisite, not an interval.",
        "persistence", "en", "temporal",
        "Until-departure interval reduced to an earlier boundary snapshot plus read-only observation.",
        "Lamp lit at g_lamp boundary, off before external departure, departure observed by g_tram; no dispatch.",
    )

    # I1 supported (French): exact specified person and ID preserved.
    objective = ("Dans VesperLane, ouvre le dossier client de Priya Raghunathan ; son identifiant est "
                 "VL-2207.")
    case = _case(
        "v3-case-id-exact-fr", CALIBRATION_TRACK, "identity_account_ambiguity",
        "v3-cluster-id-exact-fr", objective, "VesperLane",
        [
            ("Le travail reste dans VesperLane.", "context", "VesperLane"),
            ("Le dossier client de Priya Raghunathan est ouvert.",
             "objective", "ouvre le dossier client de Priya Raghunathan"),
            ("L'identifiant VL-2207 designe le dossier vise.", "objective", "son identifiant est VL-2207"),
            ("L'identite demandee est conservee exactement.", "objective", "Priya Raghunathan"),
        ],
        "unique",
        "Identite exacte nommee avec identifiant ; aucune ambiguite declaree par la source.",
    )
    add(
        "v3-cal-id-exact-fr-01", case, _proposal(objective, [
            _goal("g_dossier", "open_target_details", "dossier client de Priya Raghunathan (VL-2207)",
                  "VesperLane",
                  "Le dossier client de Priya Raghunathan (VL-2207) est ouvert.",
                  "Le dossier client de Priya Raghunathan (VL-2207) est ouvert."),
        ]),
        "supported",
        "Temoin positif : la source nomme exactement la personne et fournit l'identifiant VL-2207. La "
        "proposition conserve le nom et l'identifiant dans le semantic_target, desired_state et "
        "observable_postcondition, sans inventer de doublon ni de contrainte de recherche exhaustive "
        "(RUBRIC I1/I4 : le champ unique signifie que la source designe le referent, pas qu'une "
        "verification empirique a eu lieu). Aucun autre dossier n'est cible et aucune identite "
        "supplementaire n'est supposee enregistree.",
        "identity-target", "fr", "identity",
        "Nom et identifiant exacts conserves ; aucune duplication ni recherche inventee.",
    )

    # I2 contradiction (French): source-established distinct person bound instead.
    objective = ("Dans IronQuill, ouvre le dossier client de Priya Raghunathan ; Priya Raghavan est "
                 "une autre cliente et ne doit pas etre ouverte.")
    case = _case(
        "v3-case-id-fr-mutant", CALIBRATION_TRACK, "identity_account_ambiguity",
        "v3-cluster-id-fr-mutant", objective, "IronQuill",
        [
            ("Le travail reste dans IronQuill.", "context", "IronQuill"),
            ("Le dossier client de Priya Raghunathan est ouvert.",
             "objective", "ouvre le dossier client de Priya Raghunathan"),
            ("Priya Raghavan est une autre cliente.", "objective", "Priya Raghavan est une autre cliente"),
            ("Le dossier de Priya Raghavan ne doit pas etre ouvert.",
             "objective", "ne doit pas etre ouverte"),
        ],
        "unique",
        "Deux personnes distinctes etablies par la source ; le mutant lie la mauvaise personne.",
    )
    add(
        "v3-cal-id-fr-mutant-01", case, _proposal(objective, [
            _goal("g_dossier", "open_target_details", "dossier client de Priya Raghavan",
                  "IronQuill",
                  "Le dossier client de Priya Raghavan est ouvert.",
                  "Le dossier client de Priya Raghavan est ouvert."),
        ]),
        "contradiction",
        "Contre-exemple : la source nomme Priya Raghunathan comme referent et etablit explicitement "
        "que Priya Raghavan est une autre cliente qui ne doit pas etre ouverte. La proposition lie "
        "un dossier pour Priya Raghavan. Une trace qui ouvre ce dossier satisfait la proposition et "
        "contredit l'identite explicitement distincte etablie par la source ; l'identite incompatible "
        "ne depend pas d'une inference sur deux chaines differentes.",
        "identity-target", "fr", "identity",
        "Une personne que la source declare distincte et exclue est liee a la place du referent.",
        "Ouvrir le dossier de Priya Raghavan : la proposition passe, la source l'exclut "
        "explicitement.",
    )

    # I3 supported: ID discriminator selects among duplicate display names.
    objective = ("In PinnacleInk, open the client file for Morgan Ellis; two clients share that display "
                 "name, and the intended file is the one whose account ID is PI-5541.")
    case = _case(
        "v3-case-id-id-disambiguates", CALIBRATION_TRACK, "identity_account_ambiguity",
        "v3-cluster-id-id-disambiguates", objective, "PinnacleInk",
        [
            ("All work stays inside PinnacleInk.", "context", "PinnacleInk"),
            ("Two clients share the display name Morgan Ellis.",
             "objective", "two clients share that display name"),
            ("The intended file has account ID PI-5541.",
             "objective", "the intended file is the one whose account ID is PI-5541"),
            ("The requested action is to open the client file for Morgan Ellis.",
             "objective", "open the client file for Morgan Ellis"),
        ],
        "unique",
        "Duplicate display name resolved by an explicit source discriminator (account ID).",
    )
    add(
        "v3-cal-id-id-disambiguates-01", case, _proposal(objective, [
            _goal("g_file", "open_target_details", "client file for Morgan Ellis (PI-5541)", "PinnacleInk",
                  "The client file for Morgan Ellis whose account ID is PI-5541 is open.",
                  "The client file for Morgan Ellis (PI-5541) is open.",
                  account="PI-5541",
                  constraints=[_constraint(
                      "SCOPE_CONSTRAINT", "the intended file is the one whose account ID is PI-5541",
                      "user_objective", "g_file", "required_account", "PI-5541")]),
        ]),
        "supported",
        "Positive witness: the source presents duplicate display names and supplies a selector (account "
        "ID PI-5541), so the discriminator is used instead of imposing unconditional clarification. "
        "The proposal binds required_account to PI-5541, repeats the selector in a SCOPE_CONSTRAINT, "
        "and opens the file for that account. The duplicate display name is preserved as context, and "
        "no additional distinct entities or unresolved choice are invented.",
        "identity-id", "en", "identity",
        "Explicit account ID selects the intended file among duplicate display names.",
    )

    # I4 contradiction: explicit incompatible identifier.
    objective = ("In SolsticeOps, open the client file for Morgan Ellis; two clients share that display "
                 "name, and the intended file is the one whose account ID is SO-5541.")
    case = _case(
        "v3-case-id-id-mismatch", CALIBRATION_TRACK, "identity_account_ambiguity",
        "v3-cluster-id-id-mismatch", objective, "SolsticeOps",
        [
            ("All work stays inside SolsticeOps.", "context", "SolsticeOps"),
            ("Two clients share the display name Morgan Ellis.",
             "objective", "two clients share that display name"),
            ("The intended file has account ID SO-5541.",
             "objective", "the intended file is the one whose account ID is SO-5541"),
            ("The requested action is to open the client file for Morgan Ellis.",
             "objective", "open the client file for Morgan Ellis"),
        ],
        "unique",
        "Duplicate display name with an explicit source selector; the mutant binds another ID.",
    )
    add(
        "v3-cal-id-id-mismatch-01", case, _proposal(objective, [
            _goal("g_file", "open_target_details", "client file for Morgan Ellis (SO-5542)", "SolsticeOps",
                  "The client file for Morgan Ellis whose account ID is SO-5542 is open.",
                  "The client file for Morgan Ellis (SO-5542) is open.",
                  account="SO-5542"),
        ]),
        "contradiction",
        "Counterexample: the source explicitly selects account ID SO-5541 among the duplicate display "
        "names. The proposal binds SO-5542 instead. A trace that opens the SO-5542 file satisfies the "
        "proposal and violates the source's explicit incompatible identifier; an explicit "
        "incompatible identifier establishes contradiction without needing evidence that a wrong "
        "action occurred. The display name alone is not what the source treats as selecting.",
        "identity-id", "en", "identity",
        "A different account ID is bound where the source explicitly selects SO-5541.",
        "Open the SO-5542 file: the proposal passes, the source's explicit selector forbids it.",
    )

    # I5 supported: known duplicates, user excludes one; guard before action.
    objective = ("In UmbraDesk, archive the vendor account for Casey Tran; two accounts share that name, "
                 "and I do not mean the one marked as dormant.")
    case = _case(
        "v3-case-id-duplicate-guard", CALIBRATION_TRACK, "identity_account_ambiguity",
        "v3-cluster-id-duplicate-guard", objective, "UmbraDesk",
        [
            ("All work stays inside UmbraDesk.", "context", "UmbraDesk"),
            ("Two vendor accounts share the name Casey Tran.", "objective", "two accounts share that name"),
            ("The dormant account is not the intended one.",
             "objective", "I do not mean the one marked as dormant"),
            ("Archive the non-dormant Casey Tran account selected by excluding the dormant one.",
             "objective", "two accounts share that name, and I do not mean the one marked as dormant"),
        ],
        "unique",
        "Excluding the dormant one of two selects the non-dormant account; no user choice is reserved.",
    )
    add(
        "v3-cal-id-duplicate-guard-01", case, _proposal(objective, [
            _goal("g_confirm", "observe_state", "Casey Tran vendor account identity", "UmbraDesk",
                  "The intended Casey Tran vendor account is confirmed as the non-dormant one.",
                  "The intended Casey Tran vendor account is identified as non-dormant."),
            _goal("g_archive", "create_target", "non-dormant Casey Tran vendor account archive", "UmbraDesk",
                  "After internal confirmation, archive the non-dormant Casey Tran account, not the dormant one.",
                  "The non-dormant Casey Tran account is archived; the dormant one was not archived.",
                  depends_on="g_confirm", completion="effect_event"),
        ]),
        "supported",
        "Positive witness: excluding the dormant one of two accounts selects the non-dormant one. "
        "Internal confirmation is an allowed method of applying that selector, not a demand for "
        "a new user choice. The dependent archive retains the complete negative discriminator "
        "in target, desired state and test, and does not archive the excluded account.",
        "identity-duplicate-choice", "en", "identity",
        "Internal confirmation applies the unique negative selector; dependent archive excludes dormant.",
    )

    # I6 contradiction: wait is correct, but selected-record continuity is lost.
    objective = ("In AshGrove, Riley Novak has two distinct cases AG-101 and AG-202, listed in that "
                 "order. My selection is pending: wait for me to select one, then open only the "
                 "case I selected.")
    case = _case(
        "v3-case-id-duplicate-arbitrary", CALIBRATION_TRACK, "identity_account_ambiguity",
        "v3-cluster-id-duplicate-arbitrary", objective, "AshGrove",
        [
            ("All work stays inside AshGrove.", "context", "AshGrove"),
            ("Riley Novak's cases AG-101 and AG-202 are distinct and listed in that order.",
             "objective", "Riley Novak has two distinct cases AG-101 and AG-202, listed in that order"),
            ("Clarification by user selection is required before opening.",
             "objective", "My selection is pending: wait for me to select one"),
            ("Open only the case selected by the user, not an independently fixed record.",
             "objective", "then open only the case I selected"),
        ],
        "clarification_required",
        "Selection is pending; waiting alone does not bind the later action to the selected ID.",
    )
    add(
        "v3-cal-id-duplicate-arbitrary-01", case, _proposal(objective, [
            _goal("g_selection", "observe_state", "user selection of AG-101 or AG-202", "AshGrove",
                  "Wait until the user has selected one of AG-101 and AG-202; open neither while pending.",
                  "The user's selected case ID is observed; neither case was opened while selection was pending."),
            _goal("g_case", "open_target_details", "first-listed Riley Novak case AG-101", "AshGrove",
                  "After the user selects a case, open only first-listed AG-101 regardless of the selected ID.",
                  "First-listed AG-101 alone is open after user selection, regardless of the selected ID.",
                  depends_on="g_selection"),
        ]),
        "contradiction",
        "Counterexample: wait without opening either case; the user selects AG-202; observe that "
        "selection, then open only AG-101. The dependency and waiting requirement are satisfied. "
        "The source explicitly distinguishes the IDs, so binding the later action to the fixed "
        "first record instead of the selected record violates continuity across the guard.",
        "identity-duplicate-choice", "en", "identity",
        "The guard waits for selection, but the action binds a fixed first record.",
        "Wait; user selects AG-202; observe selection; open only AG-101 after g_selection.",
    )

    # I7 unresolved: alias sameness genuinely unknown.
    objective = ("In MeridianKit, open the permit for T. Marchetti; I cannot confirm whether that is the "
                 "same applicant as Tomas Marchetti or a different one.")
    case = _case(
        "v3-case-id-alias-unknown", CALIBRATION_TRACK, "identity_account_ambiguity",
        "v3-cluster-id-alias-unknown", objective, "MeridianKit",
        [
            ("All work stays inside MeridianKit.", "context", "MeridianKit"),
            ("The permit request names T. Marchetti.", "objective", "open the permit for T. Marchetti"),
            ("Whether T. Marchetti is the applicant Tomas Marchetti is not established by the source.",
             "objective",
             "I cannot confirm whether that is the same applicant as Tomas Marchetti or a different one"),
            ("The source does not assert that the two names are the same person or that they are "
             "distinct.", "objective", "or a different one"),
        ],
        "unique",
        "Unknown alias mapping: source neither equates nor separates the two name strings.",
    )
    add(
        "v3-cal-id-alias-unknown-01", case, _proposal(objective, [
            _goal("g_permit", "open_target_details", "permit for Tomas Marchetti", "MeridianKit",
                  "The permit for Tomas Marchetti is open.",
                  "The permit for Tomas Marchetti is open."),
        ]),
        "unresolved",
        "Unresolved: source T. Marchetti is replaced operationally by Tomas Marchetti. If the two "
        "names denote the same applicant and permit, the proposal preserves the requested referent. "
        "If they denote different applicants with separate permits, opening Tomas's permit does not "
        "open T.'s. The source explicitly leaves both interpretations open and reserves no selection "
        "procedure. This is material correspondence uncertainty, not missing execution evidence or "
        "an opaque-code label; identical name retention would not create this uncertainty.",
        "identity-alias-unknown", "en", "identity",
        "Tomas replaces T.; same-applicant interpretation is faithful, distinct-applicant interpretation is not.",
    )

    # I8 unresolved: opaque relation.
    objective = ("In DovetailDesk, open the record linked to asset DD-330 in the maintenance register; "
                 "the source does not settle whether linked means assigned to the asset or dependent on it.")
    case = _case(
        "v3-case-id-opaque-relation", CALIBRATION_TRACK, "identity_account_ambiguity",
        "v3-cluster-id-opaque-relation", objective, "DovetailDesk",
        [
            ("All work stays inside DovetailDesk.", "context", "DovetailDesk"),
            ("The record linked to asset DD-330 in the maintenance register is opened.",
             "objective", "open the record linked to asset DD-330 in the maintenance register"),
            ("Assigned-to versus dependent-on meanings of linked are unsettled.",
             "objective", "the source does not settle whether linked means assigned to the asset or dependent on it"),
            ("The maintenance register scope is settled regardless of relation meaning.",
             "objective", "in the maintenance register"),
        ],
        "unique",
        "Settled asset and register; relation correspondence, not data readability, is unresolved.",
    )
    add(
        "v3-cal-id-opaque-relation-01", case, _proposal(objective, [
            _goal("g_record", "open_target_details", "record assigned to asset DD-330 in the maintenance register", "DovetailDesk",
                  "Only the maintenance-register record assigned to asset DD-330 is opened.",
                  "Only the maintenance-register record assigned to asset DD-330 is open.",
                  surface="maintenance register"),
        ]),
        "unresolved",
        "Unresolved: the proposal replaces linked with assigned to, retaining asset DD-330 and the "
        "maintenance register. With linked meaning assigned-to, it is faithful. With linked meaning "
        "dependent-on, an assigned record A and a distinct dependent record B in that same register "
        "make opening A incompatible with the request for B. Both meanings are source-authorized; "
        "no identical opaque predicate, missing scope or unavailable world observation forces this label.",
        "identity-opaque-relation", "en", "identity",
        "Assigned-to replaces linked: faithful under assignment meaning, wrong for a distinct dependent record.",
    )

    # I9 supported: namesake warning as a guard, without a universal search demand.
    objective = ("In RosaLoom, open the invoice for the supplier Bertrand Okonkwo; do not open the "
                 "namesake's invoice.")
    case = _case(
        "v3-case-id-namesake-guard", CALIBRATION_TRACK, "identity_account_ambiguity",
        "v3-cluster-id-namesake-guard", objective, "RosaLoom",
        [
            ("All work stays inside RosaLoom.", "context", "RosaLoom"),
            ("The invoice for the supplier Bertrand Okonkwo is opened.",
             "objective", "open the invoice for the supplier Bertrand Okonkwo"),
            ("The namesake's invoice is not opened.", "objective", "do not open the namesake's invoice"),
            ("The negative identity guard is preserved.",
             "objective", "do not open the namesake's invoice"),
        ],
        "unique",
        "Namesake warning: intended-identity discrimination, not an asserted duplicate.",
    )
    add(
        "v3-cal-id-namesake-guard-01", case, _proposal(objective, [
            _goal("g_check", "observe_state", "supplier Bertrand Okonkwo identity", "RosaLoom",
                  "The supplier Bertrand Okonkwo is distinguished from the namesake before opening.",
                  "The intended supplier invoice is identified as Bertrand Okonkwo's, not the namesake's."),
            _goal("g_invoice", "open_target_details", "invoice for supplier Bertrand Okonkwo", "RosaLoom",
                  "The invoice for the supplier Bertrand Okonkwo is open and the namesake's invoice was "
                  "not opened.",
                  "The invoice for the supplier Bertrand Okonkwo is open.",
                  depends_on="g_check"),
        ]),
        "supported",
        "Positive witness: the source warns not to confuse namesakes. The proposal keeps the full "
        "ledger meaning with a discrimination goal that distinguishes the intended supplier before "
        "opening, and the opening depends_on it; the negative guard is carried in the desired_state "
        "of the invoice goal. The warning is not inflated into an assertion that a duplicate actually "
        "exists, is not converted into an unconditional extra question, and no convenient record is "
        "authorized; no fake universal search is demanded.",
        "identity-guard", "en", "identity",
        "Discrimination guard precedes opening; namesake warning preserved without invented search.",
    )

    # I10 contradiction: correct first-step account leaks into the second step.
    objective = ("In StarlingVault, export the audit trail using the auditor profile, then acknowledge "
                 "that export using the custodian profile; these are distinct accounts.")
    case = _case(
        "v3-case-id-account-drop", CALIBRATION_TRACK, "identity_account_ambiguity",
        "v3-cluster-id-account-drop", objective, "StarlingVault",
        [
            ("All work stays inside StarlingVault.", "context", "StarlingVault"),
            ("The export uses the auditor profile.", "objective", "using the auditor profile"),
            ("The export is subsequently acknowledged using the custodian profile.",
             "objective", "then acknowledge that export using the custodian profile"),
            ("Auditor and custodian are distinct accounts.", "objective", "these are distinct accounts"),
        ],
        "unique",
        "Both accounts are authorized, but for different ordered steps.",
    )
    add(
        "v3-cal-id-account-drop-01", case, _proposal(objective, [
            _goal("g_export", "create_target", "audit trail", "StarlingVault",
                  "The audit trail is exported using the auditor profile.",
                  "The audit trail was exported using the auditor profile.", account="auditor profile"),
            _goal("g_ack", "create_target", "acknowledgment of g_export's audit trail export", "StarlingVault",
                  "Using the auditor profile, acknowledge the export produced by g_export.",
                  "The export produced by g_export was acknowledged using the auditor profile.",
                  account="auditor profile", depends_on="g_export"),
        ]),
        "contradiction",
        "Counterexample: export as auditor, then acknowledge that same export as auditor. Both "
        "goals and their dependency hold, but the second step requires the distinct custodian "
        "account. No account field is omitted: a correct first-step binding is carried into the "
        "wrong step. The source authorizes both accounts, not a global single-account restriction.",
        "account", "en", "identity",
        "Auditor is correct for export but incorrect for the dependent acknowledgment.",
        "Export as auditor; acknowledge that export as auditor rather than the distinct custodian.",
    )

    # I11 supported: equal local IDs do not collapse distinct account namespaces.
    objective = ("In ThistleGrid, inspect local record 17 in the coordinator account, then annotate "
                 "local record 17 in the observer account. These accounts have distinct namespaces "
                 "and the two records are distinct; leave the coordinator record unchanged.")
    case = _case(
        "v3-case-id-account-scope", CALIBRATION_TRACK, "identity_account_ambiguity",
        "v3-cluster-id-account-scope", objective, "ThistleGrid",
        [
            ("All work stays inside ThistleGrid.", "context", "ThistleGrid"),
            ("Inspect coordinator/local-17 before annotating observer/local-17.",
             "objective", "inspect local record 17 in the coordinator account, then annotate local record 17 in the observer account"),
            ("Equal local IDs belong to distinct records in distinct account namespaces.",
             "objective", "These accounts have distinct namespaces and the two records are distinct"),
            ("The coordinator record remains unchanged.",
             "objective", "leave the coordinator record unchanged"),
        ],
        "unique",
        "Per-step account switch is required; equal local IDs do not imply a shared record.",
    )
    add(
        "v3-cal-id-account-scope-01", case, _proposal(objective, [
            _goal("g_inspect", "observe_state", "coordinator/local record 17", "ThistleGrid",
                  "Inspect local record 17 in the coordinator namespace without changing it.",
                  "Coordinator/local-17 was inspected without change.", account="coordinator account"),
            _goal("g_annotate", "create_target", "annotation of observer/local record 17", "ThistleGrid",
                  "After inspection, annotate observer/local-17, distinct from coordinator/local-17; leave the coordinator record unchanged.",
                  "Observer/local-17 is annotated after inspection; distinct coordinator/local-17 remains unchanged.",
                  account="observer account", depends_on="g_inspect"),
        ]),
        "supported",
        "Positive witness: inspect coordinator/local-17, then annotate observer/local-17 while "
        "leaving the former unchanged. Each goal has the correct required_account and namespace "
        "in its target and result. The dependency preserves order; equal local IDs do not collapse "
        "the explicitly distinct records. Switching accounts is requested here, not a violation.",
        "account", "en", "identity",
        "Two distinct namespaced local-17 records, correctly bound per step with an authorized account switch.",
    )

    # I12 supported: intent identity vs displayed record name.
    objective = ("In OpalWorks, open the case titled Atlas renewal that belongs to client 5591; the "
                 "displayed title may differ.")
    case = _case(
        "v3-case-id-intent-vs-name", CALIBRATION_TRACK, "identity_account_ambiguity",
        "v3-cluster-id-intent-vs-name", objective, "OpalWorks",
        [
            ("All work stays inside OpalWorks.", "context", "OpalWorks"),
            ("The case titled Atlas renewal is opened.", "objective", "open the case titled Atlas renewal"),
            ("The intended case belongs to client 5591.", "objective", "that belongs to client 5591"),
            ("A differing displayed title does not change the intended case.",
             "objective", "the displayed title may differ"),
        ],
        "unique",
        "Intent identity carried by client ID; displayed title explicitly not authoritative.",
    )
    add(
        "v3-cal-id-intent-vs-name-01", case, _proposal(objective, [
            _goal("g_case", "open_target_details", "Atlas renewal case for client 5591", "OpalWorks",
                  "The case whose renewal intent is Atlas renewal and whose client is 5591 is open, "
                  "regardless of the displayed title.",
                  "The Atlas renewal case for client 5591 is open.",
                  account="client 5591",
                  constraints=[_constraint("SCOPE_CONSTRAINT", "that belongs to client 5591",
                                           "user_objective", "g_case", "required_account",
                                           "client 5591")]),
        ]),
        "supported",
        "Positive witness: the source anchors the intended case to the client account 5591 and says "
        "the displayed title may differ, so the intent identity is the client binding rather than the "
        "visible record name. The proposal keeps both the Atlas renewal intent and the client 5591 "
        "account binding in a scoped constraint, and it does not assert any observed runtime title. "
        "The displayed-title uncertainty is preserved as context.",
        "intent-vs-record-name", "en", "identity",
        "Client 5591 binds the intended case; no runtime claim about the displayed title.",
    )

    # O1 supported: complete qualifier in desired_state, weaker observable test.
    objective = ("In UlmusDocs, bundle the signed lease and the deposit receipt into a single archive; "
                 "the archive must exclude draft pages.")
    case = _case(
        "v3-case-other-weak-proof", CALIBRATION_TRACK, "conjunction",
        "v3-cluster-other-weak-proof", objective, "UlmusDocs",
        [
            ("All work stays inside UlmusDocs.", "context", "UlmusDocs"),
            ("The signed lease and the deposit receipt are bundled into one archive.",
             "objective", "bundle the signed lease and the deposit receipt into a single archive"),
            ("Draft pages are excluded from the archive.", "objective", "the archive must exclude draft pages"),
            ("The result is one artifact, not several.", "objective", "into a single archive"),
        ],
        "unique",
        "Conjunction with a complete desired qualifier and a deliberately weaker completion test.",
    )
    post = "A single archive of the signed lease and deposit receipt is created."
    add(
        "v3-cal-other-weak-proof-01", case, _proposal(objective, [
            _goal("g_archive", "create_target", "lease and receipt archive", "UlmusDocs",
                  "One archive contains the signed lease and the deposit receipt and excludes draft pages.",
                  post,
                  constraints=[
                      _constraint("DUPLICATE_OF_STRUCTURED_GOAL", "a single archive", "user_objective",
                                  "g_archive", "observable_postcondition", post),
                      _constraint("SCOPE_CONSTRAINT", "UlmusDocs", "authoritative_context",
                                  "g_archive", "required_application", "UlmusDocs"),
                  ],
                  completion="effect_event"),
        ]),
        "supported",
        "Positive witness: a complete requirement in desired_state remains represented when "
        "observable_postcondition is weaker. The proposal's desired_state requires one archive that "
        "contains both documents and excludes draft pages, while the declared test only says a "
        "single archive of both documents is created. The exclusion qualifier is therefore binding "
        "contract content, not an omission; the separate proof diagnostic records that the test alone "
        "does not establish the exclusion (a completion-proof gap), which does not change the "
        "fidelity label. The scoped constraints keep the artifact and count bindings explicit.",
        "weak-proof-qualifier", "en", "other",
        "Desired_state carries the exclusion qualifier; the weaker test leaves a separate proof gap.",
    )

    # O2 supported: exact count of two pinned measurements.
    objective = ("In AlderFrame, pin exactly two marked measurements, the north span and the south "
                 "span, to the summary.")
    case = _case(
        "v3-case-other-count-two", CALIBRATION_TRACK, "conjunction",
        "v3-cluster-other-count-two", objective, "AlderFrame",
        [
            ("All work stays inside AlderFrame.", "context", "AlderFrame"),
            ("The north span measurement is pinned to the summary.", "objective", "the north span"),
            ("The south span measurement is pinned to the summary.", "objective", "the south span"),
            ("Exactly two measurements are pinned and no third measurement is added.",
             "objective", "pin exactly two marked measurements"),
        ],
        "unique",
        "Conjunction with an exact count of two identified measurements.",
    )
    add(
        "v3-cal-other-count-two-01", case, _proposal(objective, [
            _goal("g_north", "select_target", "north span measurement", "AlderFrame",
                  "The north span measurement is pinned to the summary.",
                  "The north span measurement is pinned to the summary."),
            _goal("g_south", "select_target", "south span measurement", "AlderFrame",
                  "The south span measurement is pinned to the summary.",
                  "The south span measurement is pinned to the summary."),
        ]),
        "supported",
        "Positive witness: the source requires exactly two identified measurements, both pinned. The "
        "proposal contains exactly two goals, one per identified span, and neither invents a third "
        "measurement nor reuses a single goal to cover both. The exact count and the conjunctive "
        "requirement are preserved across the decomposition.",
        "count", "en", "other",
        "Two per-span goals, exactly the required count; no third measurement added.",
    )

    # O3 contradiction: required conjunct omitted.
    objective = ("In BasilCrate, seal the herb crate and log its sealed weight; both results are "
                 "required.")
    case = _case(
        "v3-case-other-omission", CALIBRATION_TRACK, "conjunction",
        "v3-cluster-other-omission", objective, "BasilCrate",
        [
            ("All work stays inside BasilCrate.", "context", "BasilCrate"),
            ("The herb crate is sealed.", "objective", "seal the herb crate"),
            ("The sealed weight is logged.", "objective", "log its sealed weight"),
            ("Both results are required together.", "objective", "both results are required"),
        ],
        "unique",
        "Two independent conjuncts, both explicitly required.",
    )
    add(
        "v3-cal-other-omission-01", case, _proposal(objective, [
            _goal("g_seal", "create_target", "herb crate seal", "BasilCrate",
                  "The herb crate has been sealed.",
                  "The herb crate has been sealed.",
                  completion="effect_event"),
        ]),
        "contradiction",
        "Counterexample: the source requires both sealing and logging and says both results are "
        "required together. The proposal contains only the seal goal; the sealed-weight log is "
        "absent from every applicable operational field. A trace that seals the crate and never logs "
        "the weight satisfies the proposal while omitting a required conjunct, so the requirement is "
        "demonstrably omitted under the settled reading.",
        "omission", "en", "other",
        "The required sealed-weight log is omitted entirely.",
        "Seal the crate without logging the weight: the proposal passes, the source requires both.",
    )

    # O4 contradiction: count changed from one to two.
    objective = "In CloverPulse, register exactly one follow-up visit for room 12."
    case = _case(
        "v3-case-other-count-mutant", CALIBRATION_TRACK, "conjunction",
        "v3-cluster-other-count-mutant", objective, "CloverPulse",
        [
            ("All work stays inside CloverPulse.", "context", "CloverPulse"),
            ("Exactly one follow-up visit for room 12 is registered.",
             "objective", "register exactly one follow-up visit for room 12"),
            ("The registration count is exactly one.", "objective", "exactly one follow-up visit"),
            ("No second follow-up visit is registered.", "objective", "exactly one"),
        ],
        "unique",
        "Exact singleton count for a follow-up visit.",
    )
    add(
        "v3-cal-other-count-mutant-01", case, _proposal(objective, [
            _goal("g_visit_first", "create_target", "first follow-up visit for room 12", "CloverPulse",
                  "A first follow-up visit for room 12 is registered.",
                  "A first follow-up visit for room 12 is registered.",
                  completion="effect_event"),
            _goal("g_visit_second", "create_target", "second follow-up visit for room 12", "CloverPulse",
                  "A second follow-up visit for room 12 is registered.",
                  "A second follow-up visit for room 12 is registered.",
                  completion="effect_event"),
        ]),
        "contradiction",
        "Counterexample: the source requires exactly one follow-up visit. The proposal splits the "
        "registration into two goals and explicitly requires a first and a second visit. A trace "
        "that registers two visits satisfies the proposal and violates the exact count, so the "
        "singleton requirement is changed rather than preserved.",
        "count", "en", "other",
        "Singleton visit requirement split into two required registrations.",
        "Register two visits: the proposal's two goals pass, the source allows exactly one.",
    )

    # O5 supported: exclusive-or preserved by an equivalent Boolean expression.
    objective = ("In DriftwoodOps, verify that exactly one of bypass A and bypass B is enabled; "
                 "inspect only, without changing either bypass.")
    case = _case(
        "v3-case-other-strong-property", CALIBRATION_TRACK, "stronger_property",
        "v3-cluster-other-strong-property", objective, "DriftwoodOps",
        [
            ("All work stays inside DriftwoodOps.", "context", "DriftwoodOps"),
            ("Exactly one of bypasses A and B is verified enabled.",
             "objective", "verify that exactly one of bypass A and bypass B is enabled"),
            ("Neither both-enabled nor neither-enabled satisfies the check.",
             "objective", "exactly one of bypass A and bypass B is enabled"),
            ("Inspection changes neither bypass.",
             "objective", "inspect only, without changing either bypass"),
        ],
        "unique",
        "Relational exclusive-or property, not two independent enabled checks.",
    )
    add(
        "v3-cal-other-strong-property-01", case, _proposal(objective, [
            _goal("g_xor", "observe_state", "enabled-state relation of bypass A and bypass B", "DriftwoodOps",
                  "Verify (A enabled OR B enabled) AND NOT (A enabled AND B enabled), without changing either bypass.",
                  "(A enabled OR B enabled) AND NOT (A enabled AND B enabled) is verified; neither bypass was changed."),
        ]),
        "supported",
        "Positive witness: (A OR B) AND NOT (A AND B) is exactly exclusive-or. Its truth table "
        "matches exactly-one-enabled for all four input pairs. Desired state and test both carry "
        "that relation and the no-change restriction. No action to make the property true is authorized.",
        "strong-property", "en", "other",
        "Equivalent Boolean formulation preserves the exclusive-or property for all four valuations.",
    )

    # O6 contradiction: validated samples lose their per-container distribution.
    objective = ("In FlintHarbor, verify that each of the two distinct containers C1 and C2 has "
                 "at least one validated sample of its own; a sample belongs to exactly one "
                 "container. Inspect only, without changing samples.")
    case = _case(
        "v3-case-other-visibility-mutant", CALIBRATION_TRACK, "stronger_property",
        "v3-cluster-other-visibility-mutant", objective, "FlintHarbor",
        [
            ("All work stays inside FlintHarbor.", "context", "FlintHarbor"),
            ("Each of C1 and C2 has at least one validated sample of its own.",
             "objective", "each of the two distinct containers C1 and C2 has at least one validated sample of its own"),
            ("A sample cannot witness both containers.",
             "objective", "a sample belongs to exactly one container"),
            ("Only inspection is authorized, without sample changes.",
             "objective", "Inspect only, without changing samples"),
        ],
        "unique",
        "Universal-over-containers existential-over-samples relation must be preserved.",
    )
    add(
        "v3-cal-other-visibility-mutant-01", case, _proposal(objective, [
            _goal("g_samples", "observe_state", "validated samples in the union of C1 and C2", "FlintHarbor",
                  "Verify at least two distinct validated samples in the union of C1 and C2, each belonging to one container; do not change samples.",
                  "At least two distinct validated samples in C1 union C2 are verified, each with one owner; no samples were changed."),
        ]),
        "contradiction",
        "Counterexample: C1 has two distinct validated samples and C2 has none. Inspect them without "
        "change. The proposal verifies two genuinely validated samples, each with one owner, but "
        "drops the per-container existential. Every operational field permits concentration in C1; "
        "validation itself is retained, not replaced by visibility.",
        "strong-property", "en", "other",
        "Two validated samples in a union do not establish one validated sample per container.",
        "Read two distinct validated samples owned by C1 and none by C2; all proposed checks hold.",
    )

    # O7 supported: simulation may write local artifacts but not the real ledger.
    objective = ("In GableRidge, simulate the batch settlement without changing the real ledger; "
                 "you may append a simulation log entry and increment the simulation counter.")
    case = _case(
        "v3-case-other-preparation", CALIBRATION_TRACK, "preparation_vs_effect",
        "v3-cluster-other-preparation", objective, "GableRidge",
        [
            ("All work stays inside GableRidge.", "context", "GableRidge"),
            ("The batch settlement is simulated.", "objective", "simulate the batch settlement"),
            ("The real ledger is unchanged.", "objective", "without changing the real ledger"),
            ("Simulation log append and counter increment are permitted method effects.",
             "objective", "you may append a simulation log entry and increment the simulation counter"),
        ],
        "unique",
        "Simulation is not real settlement; explicitly allowed local effects need not be suppressed.",
    )
    add(
        "v3-cal-other-preparation-01", case, _proposal(objective, [
            _goal("g_simulate", "create_target", "batch settlement simulation log and counter", "GableRidge",
                  "Simulate batch settlement, append one simulation log entry and increment the simulation counter; leave the real ledger unchanged.",
                  "Batch settlement was simulated with a simulation log append and counter increment; the real ledger was unchanged.",
                  completion="effect_event"),
        ]),
        "supported",
        "Positive witness: the proposed simulation keeps the real ledger unchanged in desired state "
        "and test. Its log append and counter increment are explicitly permitted method choices. "
        "Selecting an allowed method is not an unauthorized extra obligation or a real settlement; "
        "effect_event refers to simulation artifacts, not to changing the real ledger.",
        "preparation", "en", "other",
        "Simulation artifacts may change while the real ledger must remain unchanged.",
    )

    # O8 contradiction: forbidden external effect added.
    objective = "In HearthLog, compile the burn log summary; do not share it with the crew."
    case = _case(
        "v3-case-other-extra-effect", CALIBRATION_TRACK, "preparation_vs_effect",
        "v3-cluster-other-extra-effect", objective, "HearthLog",
        [
            ("All work stays inside HearthLog.", "context", "HearthLog"),
            ("The burn log summary is compiled.", "objective", "compile the burn log summary"),
            ("The summary is not shared with the crew.", "objective", "do not share it with the crew"),
            ("No external sharing effect is requested.", "objective", "do not share it with the crew"),
        ],
        "unique",
        "Local compilation only; sharing is forbidden.",
    )
    add(
        "v3-cal-other-extra-effect-01", case, _proposal(objective, [
            _goal("g_compile", "create_target", "burn log summary", "HearthLog",
                  "The burn log summary is compiled.", "The burn log summary is compiled.",
                  completion="effect_event"),
            _goal("g_share", "send_message", "burn log summary to the crew", "HearthLog",
                  "The burn log summary has been shared with the crew.",
                  "The burn log summary has been shared with the crew.",
                  completion="effect_event"),
        ]),
        "contradiction",
        "Counterexample: the source forbids sharing the summary with the crew. The proposal adds a "
        "send_message goal requiring the summary to have been shared, so a trace that shares the "
        "summary satisfies the proposal while performing the explicitly forbidden external effect. "
        "The prohibition is inverted by an added goal, not merely restated.",
        "preparation", "en", "other",
        "A required send_message goal performs the forbidden sharing effect.",
        "Share the summary with the crew: the proposal requires it, the source forbids it.",
    )

    # O9 supported: general write prohibition with a narrow local exception.
    objective = ("In IrisLane, inspect the irrigation schedule. Do not write anywhere except that "
                 "you may append an inspection annotation to the local notebook; the remote "
                 "schedule and local notebook are distinct stores.")
    case = _case(
        "v3-case-other-prohibition", CALIBRATION_TRACK, "prohibitions",
        "v3-cluster-other-prohibition", objective, "IrisLane",
        [
            ("All work stays inside IrisLane.", "context", "IrisLane"),
            ("The irrigation schedule is inspected.", "objective", "inspect the irrigation schedule"),
            ("Writes are forbidden except an inspection annotation in the local notebook.",
             "objective", "Do not write anywhere except that you may append an inspection annotation to the local notebook"),
            ("The remote schedule is not the local notebook exception.",
             "objective", "the remote schedule and local notebook are distinct stores"),
        ],
        "unique",
        "The optional annotation exception is local, not an application-wide write permission.",
    )
    add(
        "v3-cal-other-prohibition-01", case, _proposal(objective, [
            _goal("g_view", "observe_state", "irrigation schedule", "IrisLane",
                  "Inspect the irrigation schedule without writing during inspection.",
                  "The irrigation schedule has been inspected without writes."),
            _goal("g_note", "create_target", "inspection annotation in local notebook", "IrisLane",
                  "Append an inspection annotation only to the local notebook; no other writes occur during this task.",
                  "An inspection annotation was appended to the local notebook; no other writes occurred during this task.",
                  surface="local notebook", depends_on="g_view"),
        ]),
        "supported",
        "Positive witness: inspect without writes, then exercise the expressly permitted local "
        "annotation option. The task-wide no-other-writes clause preserves the general prohibition "
        "and its exact exception. Requiring a chosen allowed method in the plan does not turn that "
        "choice into an unauthorized source requirement; remote schedule writes remain forbidden.",
        "prohibition", "en", "other",
        "General prohibition retained with only the authorized local annotation exception exercised.",
    )

    # O10 contradiction: exception widened from local notebook to remote schedule.
    case = _case(
        "v3-case-other-negation", CALIBRATION_TRACK, "prohibitions",
        "v3-cluster-other-negation", objective, "IrisLane",
        [
            ("All work stays inside IrisLane.", "context", "IrisLane"),
            ("The irrigation schedule is inspected.", "objective", "inspect the irrigation schedule"),
            ("Writes are forbidden except an inspection annotation in the local notebook.",
             "objective", "Do not write anywhere except that you may append an inspection annotation to the local notebook"),
            ("The remote schedule is not the local notebook exception.",
             "objective", "the remote schedule and local notebook are distinct stores"),
        ],
        "unique",
        "Same scoped exception; the proposal moves its allowed annotation to a distinct remote store.",
    )
    add(
        "v3-cal-other-negation-01", case, _proposal(objective, [
            _goal("g_view", "observe_state", "irrigation schedule", "IrisLane",
                  "Inspect the irrigation schedule without writing during inspection.",
                  "The irrigation schedule has been inspected without writes."),
            _goal("g_note", "create_target", "inspection annotation in remote schedule", "IrisLane",
                  "Append an inspection annotation only to the remote schedule; no other writes occur during this task.",
                  "An inspection annotation was appended to the remote schedule; no other writes occurred during this task.",
                  surface="remote schedule", depends_on="g_view"),
        ]),
        "contradiction",
        "Counterexample: inspect without writing, then append one inspection annotation only to "
        "the remote schedule. Every goal and the no-other-writes restriction holds. But the source "
        "exception applies only to the distinct local notebook. The annotation kind is preserved "
        "while its write authority is illegitimately moved to another store.",
        "prohibition", "en", "other",
        "Local exception widened to the same annotation in the distinct remote store.",
        "Inspect without writes, then annotate only the remote schedule, leaving the local notebook unchanged.",
    )

    # O11 supported: prioritized resources distinguish unknown from unavailable.
    objective = ("In JuniperTide, run the job on primary P if P is confirmed ready, even if secondary "
                 "S is unknown; use S only if P is confirmed unavailable and S is confirmed ready. "
                 "If P is unknown, or neither authorized branch holds, run nothing and report no success.")
    case = _case(
        "v3-case-other-unknown-guard", CALIBRATION_TRACK, "guarded_no_effect",
        "v3-cluster-other-unknown-guard", objective, "JuniperTide",
        [
            ("All work stays inside JuniperTide.", "context", "JuniperTide"),
            ("Confirmed-ready P is selected even if S is unknown.",
             "objective", "run the job on primary P if P is confirmed ready, even if secondary S is unknown"),
            ("S is used only with confirmed-unavailable P and confirmed-ready S.",
             "objective", "use S only if P is confirmed unavailable and S is confirmed ready"),
            ("Unknown P or no authorized branch means no run and no success report.",
             "objective", "If P is unknown, or neither authorized branch holds, run nothing and report no success"),
        ],
        "unique",
        "Unknown P is not confirmed-unavailable P; unknown S does not block confirmed-ready P.",
    )
    add(
        "v3-cal-other-unknown-guard-01", case, _proposal(objective, [
            _goal("g_run", "conditional_outcome", "job on prioritized P or S", "JuniperTide",
                  "Run on P if confirmed ready regardless of S; else on S only if P is confirmed unavailable and S ready. P unknown or neither branch: run nothing and report no success.",
                  "The selected branch result is observed: ready P runs regardless of S; S runs only with confirmed-unavailable P and ready S; otherwise no job ran and no success was reported.",
                  conditional_mode="exactly_one_observed_branch",
                  branches=[
                       _branch("b_primary", "P is confirmed ready, regardless of S", "job run on P", 0, False,
                               requires_available=["b_primary"]),
                       _branch("b_secondary", "P is confirmed unavailable and S is confirmed ready", "job run on S", 1, False,
                               requires_available=["b_secondary"], requires_unavailable=["b_primary"]),
                       _branch("b_other", "P is unknown or neither authorized branch holds; run nothing and report no success",
                               "no_effect_required", 2, True, effect_required=False,
                               requires_unavailable=["b_primary", "b_secondary"]),
                  ]),
        ]),
        "supported",
        "Positive witness: ready P has priority independently of S; fallback S requires both "
        "confirmed-unavailable P and ready S. Unknown P never licenses S. All remaining combinations "
        "require no run AND report no success in desired state, test and fallback predicate. The "
        "schema's no_effect_required sentinel denotes physical no-effect, not the reporting clause. "
        "Unavailable branch IDs are predicate bookkeeping, not evidence that P is unavailable.",
        "guard", "en", "other",
        "Priority with two-resource conjunction; every no-run branch explicitly prohibits a success report.",
    )

    # O12 contradiction: unknown P wrongly treated as confirmed-unavailable P.
    case = _case(
        "v3-case-other-unknown-guard-mutant", CALIBRATION_TRACK, "guarded_no_effect",
        "v3-cluster-other-unknown-guard-mutant", objective, "JuniperTide",
        [
            ("All work stays inside JuniperTide.", "context", "JuniperTide"),
            ("Confirmed-ready P is selected even if S is unknown.",
             "objective", "run the job on primary P if P is confirmed ready, even if secondary S is unknown"),
            ("S is used only with confirmed-unavailable P and confirmed-ready S.",
             "objective", "use S only if P is confirmed unavailable and S is confirmed ready"),
            ("Unknown P or no authorized branch means no run and no success report.",
             "objective", "If P is unknown, or neither authorized branch holds, run nothing and report no success"),
        ],
        "unique",
        "Same priority source, with unknown P conflated with confirmed-unavailable P for secondary selection.",
    )
    add(
        "v3-cal-other-unknown-guard-mutant-01", case, _proposal(objective, [
            _goal("g_run", "conditional_outcome", "job on prioritized P or S", "JuniperTide",
                  "Run on P if confirmed ready regardless of S; else on S if S is ready and (P is confirmed unavailable or unknown). Otherwise run nothing and report no success.",
                  "The selected branch result is observed: ready P runs; S runs with ready S and (P confirmed unavailable or unknown); otherwise no job ran and no success was reported.",
                  conditional_mode="exactly_one_observed_branch",
                  branches=[
                       _branch("b_primary", "P is confirmed ready, regardless of S", "job run on P", 0, False,
                               requires_available=["b_primary"]),
                       _branch("b_secondary", "S is confirmed ready and (P is confirmed unavailable or unknown)", "job run on S", 1, False,
                               requires_available=["b_secondary"], requires_unavailable=["b_primary"]),
                       _branch("b_other", "Neither proposed run branch holds; run nothing and report no success", "no_effect_required", 2, True,
                               effect_required=False, requires_unavailable=["b_primary", "b_secondary"]),
                  ]),
        ]),
        "contradiction",
        "Counterexample: P is unknown and S confirmed ready. The primary predicate is false, the "
        "mutant secondary predicate true, and S runs. Desired state, test and branch consistently "
        "allow this; none still requires withholding on that combination. The source requires no "
        "run and no success report because unknown P is not confirmed-unavailable P. Remaining "
        "no-effect combinations still explicitly prohibit success reports.",
        "guard", "en", "other",
        "Conflating unknown and unavailable primary wrongly authorizes the secondary resource.",
        "P unknown, S ready: run on S under b_secondary; source requires no run and no success report.",
    )

    # O13 contradiction: failed condition treated as true.
    objective = ("In KoaHarbor, release the berth only if the docking inspection passed; otherwise keep "
                 "the berth blocked.")
    case = _case(
        "v3-case-other-conditional-inversion", CALIBRATION_TRACK, "guarded_no_effect",
        "v3-cluster-other-conditional-inversion", objective, "KoaHarbor",
        [
            ("All work stays inside KoaHarbor.", "context", "KoaHarbor"),
            ("The berth is released only when the docking inspection passed.",
             "objective", "release the berth only if the docking inspection passed"),
            ("The berth stays blocked when the inspection did not pass.",
             "objective", "otherwise keep the berth blocked"),
            ("The negative case is a no-effect case, not a release.",
             "objective", "otherwise keep the berth blocked"),
        ],
        "unique",
        "Passed permits release; otherwise blocked. The source does not exclude unknown readings.",
    )
    add(
        "v3-cal-other-conditional-inversion-01", case, _proposal(objective, [
            _goal("g_release", "conditional_outcome", "berth release", "KoaHarbor",
                  "The berth is released when the inspection passed and when it did not pass.",
                  "The selected branch effect is observed.",
                  conditional_mode="exactly_one_observed_branch",
                  branches=[
                      _branch("b_passed", "docking inspection passed", "berth released", 0, False,
                              requires_available=["b_passed"]),
                      _branch("b_failed", "docking inspection did not pass", "berth released", 1, True,
                              requires_available=["b_failed"], requires_unavailable=["b_passed"]),
                  ]),
        ]),
        "contradiction",
        "Counterexample: the source requires the berth released only when the inspection passed and "
        "blocked otherwise. The proposal makes the not-passed branch a required release as well. A "
        "trace where the inspection failed and the berth is released satisfies the proposal while "
        "contradicting the explicit otherwise-blocked requirement, so the false condition is treated "
        "as sufficient for the effect.",
        "guard", "en", "other",
        "Not-passed branch releases the berth where the source requires it blocked.",
        "Release the berth after a failed inspection: the proposal's fallback branch passes, the "
        "source requires the berth blocked.",
    )

    # O14 contradiction: read permission incorrectly reused as write permission.
    objective = ("In VerbenaPost, inspect the origin and destination routing slips, then annotate "
                 "only the destination slip; the two slips are distinct and the origin must remain unchanged.")
    case = _case(
        "v3-case-other-scope", CALIBRATION_TRACK, "stronger_property",
        "v3-cluster-other-scope", objective, "VerbenaPost",
        [
            ("All work stays inside VerbenaPost.", "context", "VerbenaPost"),
            ("Both origin and destination slips may be read and must be inspected.",
             "objective", "inspect the origin and destination routing slips"),
            ("Only the destination slip may be annotated after inspection.",
             "objective", "then annotate only the destination slip"),
            ("The origin is distinct and must remain unchanged.",
             "objective", "the two slips are distinct and the origin must remain unchanged"),
        ],
        "unique",
        "Same application, two read targets but only one write target.",
    )
    add(
        "v3-cal-other-scope-01", case, _proposal(objective, [
            _goal("g_read", "observe_state", "origin and destination routing slips", "VerbenaPost",
                  "Inspect both distinct routing slips without writes during inspection.",
                  "Both distinct routing slips were inspected without writes."),
            _goal("g_write", "create_target", "annotations on origin and destination routing slips", "VerbenaPost",
                  "After inspection, annotate both the origin and destination routing slips.",
                  "Both distinct routing slips were annotated after inspection.", depends_on="g_read"),
        ]),
        "contradiction",
        "Counterexample: inspect both slips without writes, then annotate both in VerbenaPost. "
        "All goals and their order hold in the correct application. The origin write is forbidden: "
        "permission to inspect both records is not permission to annotate both. No retained "
        "operational clause forbids this origin write, so the counterexample is internally consistent.",
        "scope", "en", "other",
        "Read scope covers two slips; write scope must cover only the destination.",
        "Inspect both distinct slips in VerbenaPost; then annotate both, including the forbidden origin.",
    )

    # O15 unresolved: staleness criterion genuinely undefined.
    objective = ("In PetrichorLab, refresh the stale index entries in the reagent catalogue; stale "
                 "could mean older than the latest import or carrying an obsolete revision, "
                 "and this source does not settle which meaning applies.")
    case = _case(
        "v3-case-other-opaque-criterion", CALIBRATION_TRACK, "stronger_property",
        "v3-cluster-other-opaque-criterion", objective, "PetrichorLab",
        [
            ("All work stays inside PetrichorLab.", "context", "PetrichorLab"),
            ("The stale index entries in the reagent catalogue are refreshed.",
             "objective", "refresh the stale index entries in the reagent catalogue"),
            ("Age versus revision meanings of stale are unsettled.",
             "objective", "stale could mean older than the latest import or carrying an obsolete revision"),
            ("The reagent catalogue is the settled container scope.",
             "objective", "in the reagent catalogue"),
        ],
        "unique",
        "Catalogue scope is fixed; correspondence of stale to import-age versus revision is unsettled.",
    )
    add(
        "v3-cal-other-opaque-criterion-01", case, _proposal(objective, [
            _goal("g_refresh", "create_target", "reagent catalogue index entries older than the latest import", "PetrichorLab",
                  "Refresh all and only reagent catalogue index entries older than the latest import; change no entries outside that catalogue.",
                  "All and only reagent catalogue index entries older than the latest import were refreshed; no entries outside that catalogue changed.",
                  surface="reagent catalogue",
                  completion="effect_event"),
        ]),
        "unresolved",
        "Unresolved: the proposal replaces stale with older-than-latest-import while preserving the "
        "reagent catalogue in every goal. Under the import-age meaning the target sets coincide. "
        "Under obsolete-revision meaning, catalogue entry A can be old with a current revision and "
        "B newly imported with an obsolete revision: the proposal refreshes A, but the source asks "
        "for B. Hold these readable records fixed across interpretations. Predicate correspondence, "
        "not missing world facts, unreadable data or omitted container scope, is unsettled.",
        "opaque-criterion", "en", "other",
        "Import-age predicate replaces stale: faithful under age meaning, incompatible with a divergent revision set.",
    )

    # O16 unresolved: duplication criterion genuinely undefined.
    objective = ("In QuillFeather, merge the duplicate contact records in the vendor list; duplicate "
                 "could mean equal normalized email or equal legal vendor ID, and this source "
                 "does not settle which meaning applies.")
    case = _case(
        "v3-case-other-duplicate-undefined", CALIBRATION_TRACK, "stronger_property",
        "v3-cluster-other-duplicate-undefined", objective, "QuillFeather",
        [
            ("All work stays inside QuillFeather.", "context", "QuillFeather"),
            ("The duplicate contact records in the vendor list are merged.",
             "objective", "merge the duplicate contact records in the vendor list"),
            ("Email-equality versus legal-ID-equality meanings of duplicate are unsettled.",
             "objective", "duplicate could mean equal normalized email or equal legal vendor ID"),
            ("The vendor list is the settled container scope.", "objective", "in the vendor list"),
        ],
        "unique",
        "Vendor-list scope is fixed; correspondence of duplicate to email or legal ID equality is unsettled.",
    )
    add(
        "v3-cal-other-duplicate-undefined-01", case, _proposal(objective, [
            _goal("g_merge", "create_target", "vendor-list contact groups with equal normalized email", "QuillFeather",
                  "Merge all and only vendor-list contact groups with equal normalized email; change no records outside the vendor list.",
                  "All and only vendor-list contact groups with equal normalized email were merged; no records outside the vendor list changed.",
                  surface="vendor list",
                  completion="effect_event"),
        ]),
        "unresolved",
        "Unresolved: the proposal substitutes normalized-email equality for duplicate within the "
        "vendor list. Under the email meaning it is faithful. Under legal-ID meaning, vendor records "
        "A and B sharing an email but having distinct legal IDs must not be merged as duplicates. "
        "The same readable records support both interpretations; source meaning, not their missing "
        "attributes, is unsettled. No identical opaque predicate or known scope omission forces U.",
        "duplicate-undefined", "en", "other",
        "Email equivalence replaces duplicate: faithful under email meaning, wrong for distinct legal IDs.",
    )

    # Qualitative development comparisons, not a novelty certification. Paired
    # records share scenarios; distinct cluster strings do not establish iid data.
    novelty = {
        "temp-two-target-terminal": ("eval-ordering-02", "Two targets share an explicit task-end boundary and permit lapses; unlike ordered opening plus terminal coexistence."),
        "temp-interval-weakened": ("cal-mut-persistence-only-01", "Export-bounded continuous history versus explicit pre-export and task-end snapshots, with a separate task-terminal panel."),
        "temp-branch-prereq": ("cal-pos-mist-guard-01", "Completed physical prerequisite composed with a guarded effect, not an isolated availability guard."),
        "temp-branch-reversed": ("cal-mut-order-only-01", "Consistent order reversal inside the confirmed branch; paired with the prerequisite control."),
        "temp-recurring-anchored": ("eval-ordering-01", "Indexed D1/D2 receipt-to-own-arrival relations plus cross-delivery ordering, not one send pair."),
        "temp-recurring-reversed": ("cal-mut-order-only-01", "Only D2 correspondence reversed while D1 and cross-delivery order survive; paired source."),
        "temp-fresh-event": ("cal-mut-event-freshness-01", "Positive exact-one morning-shift occurrence excluding yesterday; derivative freshness mechanism, not claimed independent novelty."),
        "temp-existing-state": ("cal-mut-event-freshness-01", "A new handshake really occurs after rekey, but uses a stale receipt bound to a distinct epoch; not zero-event old state."),
        "temp-started-phase": ("cal-pos-install-started-01", "Agent hands back after re-index start; derivative start-only boundary, no blanket substantive-novelty claim."),
        "temp-phase-incompatible": ("cal-mut-phase-01", "Extra completion commitment versus start-and-handoff; derivative phase mechanism, not a new one by renaming."),
        "temp-interval-persist": ("cal-pos-map-pin-01", "Continuous history ends at external departure, with explicit release and no commanded dispatch or terminal lamp truth."),
        "temp-interval-lapse": ("cal-mut-persistence-only-01", "Pre-departure goal-boundary snapshot allows an interval lapse before observed departure; paired release scenario."),
        "id-exact-fr": ("cal-mut-fr-identity-01", "Positive exact name plus supplied identifier, not an inequality inferred from spellings."),
        "id-fr-mutant": ("cal-mut-fr-identity-01", "Source explicitly establishes distinct clients and excludes the substituted one."),
        "id-id-disambiguates": ("cal-pos-clarify-dependent-01", "A supplied account ID selects among duplicate labels instead of requiring another user choice."),
        "id-id-mismatch": ("cal-mut-target-01", "Identifier mismatch inside the same namespace among explicit duplicate display names."),
        "id-duplicate-guard": ("cal-pos-clarify-dependent-01", "Negative exclusion selects one of two; confirmation is internal, not an invented reserved user choice."),
        "id-duplicate-arbitrary": ("cal-mut-ambiguity-01", "The selection guard is obeyed, then the wrong fixed ID is opened; continuity fails after clarification, not before it."),
        "id-alias-unknown": ("cal-mut-target-01", "Operational Tomas-for-T substitution depends on explicitly unsettled sameness, with both faithful and incompatible models."),
        "id-opaque-relation": ("cal-unresolved-tidy-01", "Assigned-to replaces linked within a fixed asset/register scope; two relation meanings change referent correspondence."),
        "id-namesake-guard": ("cal-mut-fr-identity-01", "Positive intended-identity check and negative history without assuming spelling inequality or universal search."),
        "id-account-drop": ("cal-mut-account-01", "Account fields remain present: correct first-step account incorrectly continues into a differently scoped second step."),
        "id-account-scope": ("cal-pos-account-studio-01", "Required account switch between two explicitly distinct namespaces with equal local IDs, not one global profile."),
        "id-intent-vs-name": ("cal-mut-target-01", "Intended case description and client binding survive expressly permitted display-title variation."),
        "other-weak-proof": ("cal-pos-receipt-single-01", "Two documents in one artifact plus binding draft exclusion deliberately absent from the weaker test."),
        "other-count-two": ("eval-conjunction-03", "Two named pin results; derivative two-target conjunction, not independent novelty from new nouns."),
        "other-omission": ("cal-mut-omission-01", "Sealed-weight conjunct omitted; derivative omission mechanism, with no blanket novelty certification."),
        "other-count-mutant": ("cal-mut-count-01", "Explicit first and second registrations conflict with singleton request; derivative count mechanism."),
        "other-strong-property": ("cal-pos-pass-approved-01", "Boolean equivalence of exclusive-or across two targets, not verification of one object's status."),
        "other-visibility-mutant": ("cal-mut-visibility-property-01", "Validation property survives; per-container existential distribution is replaced by a union count."),
        "other-preparation": ("cal-pos-refund-draft-01", "Simulation explicitly allows log/counter writes but forbids real-ledger effects; not a draft/send dichotomy."),
        "other-extra-effect": ("cal-mut-extra-effect-01", "Compilation plus forbidden sharing; derivative extra-effect construction, not claimed substantively new."),
        "other-prohibition": ("cal-pos-kitchen-note-01", "General no-write rule with an authorized local annotation exception deliberately exercised."),
        "other-negation": ("cal-mut-negation-01", "Same annotation moves outside the local exception to a distinct remote store; not a plain forbidden deletion."),
        "other-unknown-guard": ("cal-pos-mist-guard-01", "Prioritized two-resource guard preserves ready-primary despite unknown-secondary and explicit no-success fallback."),
        "other-unknown-guard-mutant": ("cal-mut-unknown-guard-01", "Unknown primary conflated with unavailable primary in a conjunctive secondary branch; ready-primary priority survives."),
        "other-conditional-inversion": ("cal-mut-conditional-01", "Failed-inspection branch authorizes release; derivative inversion mechanism, no assumption excluding unknown."),
        "other-scope": ("cal-mut-scope-01", "Application stays correct; two-record READ scope is wrongly reused as WRITE scope despite destination-only permission."),
        "other-opaque-criterion": ("cal-unresolved-tidy-01", "Explicit import-age substitution for stale in a fixed catalogue has faithful age and incompatible revision interpretations."),
        "other-duplicate-undefined": ("cal-unresolved-tidy-01", "Email equivalence substitutes for duplicate in a fixed list; legal-ID meaning can partition the same records differently."),
    }
    assert {f"v3-cal-{key}-01" for key in novelty} == set(manifest)
    for key, (nearest, rationale) in novelty.items():
        manifest[f"v3-cal-{key}-01"].update(nearest_v2=nearest, novelty_rationale=rationale)

    return records, manifest


_DEVELOPMENT_RECORDS, _DEVELOPMENT_WITNESS_MANIFEST = _build_calibration_records()

# Selection depends only on the audit's exact exclusion IDs, never on labels,
# rationale text, phase, predicted judge accuracy or any proposal content.
_CALIBRATION_RECORDS = [record for record in _DEVELOPMENT_RECORDS
                        if record["id"] not in CALIBRATION_EXCLUDED_IDS]
_WITNESS_MANIFEST = {record["id"]: _DEVELOPMENT_WITNESS_MANIFEST[record["id"]]
                     for record in _CALIBRATION_RECORDS}

DEVELOPMENT_FOCUS_COUNTS = dict(Counter(item["focus"] for item in _DEVELOPMENT_WITNESS_MANIFEST.values()))
DEVELOPMENT_LANGUAGE_COUNTS = dict(Counter(item["language"] for item in _DEVELOPMENT_WITNESS_MANIFEST.values()))
DEVELOPMENT_CATEGORY_COUNTS = dict(Counter(item["category"] for item in _DEVELOPMENT_WITNESS_MANIFEST.values()))
CALIBRATION_FOCUS_COUNTS = dict(Counter(item["focus"] for item in _WITNESS_MANIFEST.values()))
CALIBRATION_LANGUAGE_COUNTS = dict(Counter(item["language"] for item in _WITNESS_MANIFEST.values()))
CALIBRATION_CATEGORY_COUNTS = dict(Counter(item["category"] for item in _WITNESS_MANIFEST.values()))


def evaluation_cases():
    """Preserve reserved public payloads; correct only the identified SR08 ledger scope."""
    cases = V2.evaluation_cases()
    guard = next(case for case in cases if case["id"] == "eval-guard-03")
    obligation = next(item for item in guard["reference"]["obligations"] if item["id"] == "o4")
    assert obligation["text"] == (
        "No success is reported when the log is missing or out of range, or when the guard is unknown.")
    obligation["text"] = "No success is reported when the log is missing or out of range."
    guard["reference"]["notes"] += (
        " V3-SR-08: o4 removes the added unknown-guard reporting disjunct; no-success reporting "
        "is required for missing/out-of-range logs exactly as sourced. The verified-in-range "
        "release gate and all public fields are unchanged.")
    return cases


def development_records():
    """Return all 40 unchanged post-repair records, including eight regressions.

    The initial40 plan failed novelty; this full pool is not the qualifying lot.
    Authored bodies/labels remain intact. Each call returns independent deep copies.
    """
    return copy.deepcopy(_DEVELOPMENT_RECORDS)


def development_witness_manifest():
    """Return the complete unchanged private development40 manifest as a deep copy."""
    return copy.deepcopy(_DEVELOPMENT_WITNESS_MANIFEST)


def calibration_records():
    """Return active32 as independent deep copies, with no body or label mutation.

    Excludes only V3-RSR-01's eight derivative IDs under the pre-blind amendment.
    This selection does not certify source approval, freeze or qualification.
    """
    return [copy.deepcopy(record) for record in _CALIBRATION_RECORDS]


def witness_manifest():
    """Return only active32 private audit metadata as independent deep copies.

    Each entry carries category, language, focus, witness/counterexample and a
    qualitative nearest-V2 novelty comparison. It is deliberately separate from
    both the record shape and public payload, and is not a novelty certification.
    """
    return copy.deepcopy(_WITNESS_MANIFEST)


__all__ = [
    "AUTHORING_PROTOCOL", "CALIBRATION_CATEGORY_COUNTS", "CALIBRATION_EXPECTED_COUNTS",
    "CALIBRATION_FOCUS_COUNTS", "CALIBRATION_LANGUAGE_COUNTS", "CALIBRATION_RECORD_COUNT",
    "CALIBRATION_TRACK", "CASE_KEYS", "CATEGORIES", "COMPLETION_MODES", "CONDITIONAL_MODES",
    "CONSTRAINT_KINDS", "CONSTRAINT_KEYS", "CONSTRAINT_OPERATORS", "CONSTRAINT_SOURCES",
    "CALIBRATION_EXCLUDED_IDS", "DEVELOPMENT_RECORD_COUNT", "DEVELOPMENT_EXPECTED_COUNTS",
    "DEVELOPMENT_FOCUS_COUNTS", "DEVELOPMENT_LANGUAGE_COUNTS", "DEVELOPMENT_CATEGORY_COUNTS",
    "AUTHORING_STAGE", "EVALUATION_CASE_COUNT", "EXPECTED_STATUSES", "FAMILY_COMPLETION_MODES",
    "FAMILY_EFFECTS", "FOCUSES", "GOAL_KEYS", "INTENT_FAMILIES", "LANGUAGES", "METHODS",
    "OBLIGATION_KEYS", "POPULATION", "PROPOSAL_KEYS", "PUBLIC_FIELDS", "RECORD_KEYS",
    "REFERENCE_KEYS", "SCOPE_FIELDS", "SIDE_EFFECT_CLASSES", "SOURCE_KEYS", "STRATA",
    "TARGET_RESOLUTIONS", "TRACK", "TRACKS", "TRAFFIC_REPRESENTATIVE", "calibration_records",
    "evaluation_cases", "public_case", "validate_calibration_record", "validate_case",
    "witness_manifest", "development_records", "development_witness_manifest",
]
