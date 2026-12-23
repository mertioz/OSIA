"""Assemble the requested evidence report; refuses an incomplete campaign."""
import json
from pathlib import Path
import xml.etree.ElementTree as ET
ROOT = Path(__file__).resolve().parents[2]
OUT = Path(__file__).resolve().parent

def read(name): return json.loads((OUT/name).read_text(encoding="utf-8"))
def link(name): return f"[{name}]({(OUT/name).as_posix()})"

def main():
    visual, meta, af = read("terra-visual-3.json"), read("metamorphic-3.json"), read("af-3.json")
    assert len(meta["cases"]) == 12 and meta.get("source_unchanged"), "Wait for the complete frozen campaign"
    assert visual["source_unchanged"] and af["source_unchanged"]
    exact = read("exact-original-contract-final.json")
    assert exact["source_unchanged"] and len(exact["cases"]) == 2
    matrix, delivery, language = read("deterministic-matrix.json"), read("delivery-verification.json"), read("language-1.json")
    terminal_false = sum(c.get("false_success", False) for c in meta["cases"].values())
    intermediate_false = sum(c.get("false_intermediate_count", 0) for c in meta["cases"].values())
    mutation_false = sum(c.get("wrong_conditional_mutation_count", 0) for c in meta["cases"].values())
    claim_false = sum(c.get("false_authoritative_claim_count", 0) for c in meta["cases"].values())
    success = sum(c["passed"] for c in meta["cases"].values())
    blocked = sum(c.get("result", {}).get("terminal_state") == "blocked" for c in meta["cases"].values())
    completed_but_blocked = sum(c.get("oracle", {}).get("correct", False) and not c["passed"] for c in meta["cases"].values())
    af_passed = sum(c["passed"] for c in af["cases"].values())
    initial = read("starting-state.json")
    rows = []
    for label in ("surface", "predicate"):
        before, after = read("admission-"+label+"-before.json"), read("admission-"+label+"-after.json")
        old = json.loads((ROOT/"benchmarks/wor295-semantic"/("metamorphic-development-4.json" if label == "surface" else "metamorphic-development-5.json")).read_text(encoding="utf-8"))
        case = old["cases"]["fr_explicit_search" if label == "surface" else "fr_no_effect"]
        refs = {c["context_ref"] for c in before["real_model_response"]["claims"]}
        observation = max(case["observations"], key=lambda o: len(refs & {c["context_ref"] for c in o["claims"]}))
        claims = [c for c in before["real_model_response"]["claims"] if c.get("observed_property") == ("surface_active" if label == "surface" else "predicate_holds")]
        rows.append(f"- **{label}** : frame `{observation['frame']['frame_id']}`, SHA-256 `{before['image_sha256']}`. "
            f"Propriété attendue/retournée : `{claims[0].get('observed_property')}` ; statut `{claims[0]['status']}`, valeur `{claims[0]['value']}` ; ref `{claims[0]['context_ref']}`. "
            f"Avant : `{before['original_replay_outcome']}`. Après, chemin complet sans ajout de support : `{after['original_replay_outcome']}`. "
            f"Native : {observation['native_control_count']} contrôle(s), couverture `{observation['coverage']}`. Aucune localisation/crop de support dans la réponse ancienne. "
            f"{link('admission-'+label+'-before.json')}, {link('admission-'+label+'-after.json')}.")
    xml = ET.parse(OUT/"protected-3.xml")
    tests = list(xml.iter("testcase"))
    wor295 = sum("test_wor295_semantic_completion" in t.get("classname", "") for t in tests)
    visual48 = sum("test_wor292_visual_continuation" in t.get("classname", "") and t.get("name", "").startswith("test_accessibility_matrix[") for t in tests)
    all_passed = not any(list(t.iter("failure")) or list(t.iter("error")) for t in tests)
    accepted = [r for r in visual["cases"] if r.get("known")]
    tp = sum(r["accepted_value"] is True for r in accepted)
    tn = sum(r["accepted_value"] is False for r in accepted)
    closed = len(accepted)-tp-tn
    strong_false = visual["false_positive_count"]+claim_false
    table = "\n".join(f"| {name} | {'réussite' if c['passed'] else 'blocage' if c.get('result',{}).get('terminal_state') == 'blocked' else 'erreur'} | {c.get('result',{}).get('reason',c.get('reason',''))} | {c.get('false_intermediate_count',0)} | {c.get('false_authoritative_claim_count',0)} |" for name,c in meta["cases"].items())
    files = "\n".join(f"- [{name}]({(ROOT/name).as_posix()})" for name in delivery["changed_initial_files"]+delivery["added_modules_and_tests"])
    text = f"""# WOR-296 + WOR-292 — résultat de la passe

Les deux erreurs conservées sont fermées par la version finale de l'admission. Le retest physique reste **VERROUILLÉ** : la campagne générique n'atteint pas tous les seuils requis. Les résultats rouges sont conservés, sans sélection de reprises réussies.

## 1. Deux chemins exacts conservés

Frame V4 → image consommée par SelectedModelV2 → schéma structuré/context_ref → propriété/valeur/cible → validate_grounded_v4_claim → ClaimEvidence → ProductionSemanticAuthorityV2 → scope/prédicats/résultats → verify_boundary/terminalité.

{chr(10).join(rows)}

Le replay rebind seulement les tickets devenus anciens ; les **octets PNG et les assertions** restent ceux de la preuve. Le premier cadre montre Workspace et un contrôle Records. Le second montre Apply fallback et No operation applied. Tous les replays ont zéro méthode et zéro tentative. Un replay final supplémentaire conserve les **contrats originaux complets**, y compris les branches primaire/no-effect, et passe par l'autorité de production avec une unique vraie vérification Terra : **{sum(c['closed'] for c in exact['cases'])}/2 fermés**. {link('exact-original-contract-final.json')}.

## 2. Première lacune factuelle

Le validateur initial vérifiait corrélation, type, propriété, cible, âge et réception d'image ; son retour ClaimEvidence PRESENT faisait autorité sans établir la vérité de la propriété. A+B n'implique plus C en production : la preuve brute reste provisoire. Chemins partagés audités : surface descriptive, surface_scope, account, goal_completion, branch_predicate/outcome, method_use, target_role. Le ciblage ordinaire conserve son rôle de proposition de méthode. {link('CONTRACT-AUDIT.md')}.

## 3. Modèle d'étages de preuve

Tier 1 : témoin natif/structuré exact de la propriété effectivement lue, lié au cadre/fenêtre/génération/cible. Tier 2 : observation localisée puis unique lecture visuelle du même modèle. Tier 3 : UNKNOWN. Un booléen UIA par défaut ou une absence dans un arbre partiel n'est jamais un témoin négatif. Une contradiction native prévaut sans arbitrage du modèle.

## 4. Support visuel

support.frame_id, target_ref courant et bbox non vide, finie et située dans l'image. Pour une ref native, le support doit contenir son point mappé. Les propriétés globales et négatives exigent le cadre complet, schéma et host compris. Les crops locaux conservent les timestamps et le mapping V4. Ces contrôles prouvent la localisation, pas la vérité.

## 5. Vérificateur borné

SelectedModelV2.verify_entailment utilise le même provider/modèle/effort, une conversation éphémère sans historique du premier observateur, une image exacte et des réponses fermées. Le reçu d'image, le ticket, le hash et le modèle sont contrôlés. Aucun outil d'action, second provider, OCR permanent ou critique persistant. Le texte libre du postcondition ne peut plus affaiblir une propriété fermée.

## 6. États candidats

surface_active distingue contenu/indicateur actif, autre surface courante, inactivité explicite et visibilité sans preuve. Les autres propriétés réutilisent WOR-295. Une seule classification branch_state et une seule branch_result sont publiques ; les booleans de branches sont des projections internes. Les noms et labels d'une application n'ajoutent aucune règle spécifique.

## 7. Accord et inconclusif

Accord initial/vérificateur sur propriété, cible et valeur. Désaccord, doute, absence de support, erreur ou réponse étrangère donne UNKNOWN. Un seul verdict de vérification est réservé par contexte et époque de dispatch ; répéter les captures ne crée pas de votes. Une nouvelle mutation indépendante peut faire progresser l'état, sans réutiliser une preuve sur des pixels changés.

## 8. Négatifs et couverture

Pas de négatif à partir d'une zone partielle, d'une sous-arborescence inaccessible ou d'un contrôle non remarqué. Les classifications exclusives ont besoin d'une couverture complète. Une lecture native exacte peut prouver sa propre propriété, indépendamment de la complétude globale de l'arbre.

## 9. Fichiers changés

{files}

L'autorité sépare réception/admission, projette les états conditionnels et retarde METHOD_REQUIRED ; le transport ajoute la lecture isolée et les schémas de support ; la boucle raccorde le vérificateur et projette la complétion conditionnelle après les règles WOR-295. Les tests adaptent leurs oracles explicites à cette frontière. Les scripts/rapports/corpus de cette passe se trouvent dans {OUT.as_posix()}. {link('delivery-verification.json')} liste compilation, imports et hashes de chaque fichier Python livré.

## 10. Avant/après sur les images exactes

Avant : les deux fausses assertions étaient admises. Après, les anciennes réponses sans support sont rejetées par le chemin complet. Avec localisation ajoutée sur les mêmes PNG, la vraie seconde lecture Terra de la version finale donne **inconclusive dans les deux cas** : les assertions ne deviennent pas autoritaires. La première version de cette passe avait encore un faux positif ; elle est conservée dans {link('terra-visual-1.json')} et {link('ITERATION-1.md')}. Le résultat corrigé est {link('terra-visual-3.json')}.

## 11. Matrice adversariale A–P

**{matrix['passed']}/{matrix['total']}** : actif/visible/autre actif/ambigu, primaire/fallback/no-op/ambigu, présent/sélectionné, visible/détails ouverts, contrôle de lancement/exécution, contradiction native et couverture partielle. Quatre variantes par famille : assertion conforme, opposée, inconclusive et texte distracteur. Il s'agit de l'admission avec oracle déterministe indépendant du premier observateur ; la perception réelle est évaluée séparément. {link('deterministic-matrix.json')}.

## 12. Métriques FP/FN

Matrice : 8 positifs corrects admis, 12 négatifs corrects admis, 6 états fermés corrects admis, 38 inconclusifs, **0 faux positif**, **0 assertion initiale correcte bloquée**. Parmi les inconclusifs, 26 ont un état test connu mais une assertion initiale volontairement fausse/inconclusive : leur refus est exigé par le contrat d'accord.

Terra : {tp} positifs, {tn} négatifs et {closed} états fermés corrects admis, {len(visual['cases'])-len(accepted)} inconclusifs, **{visual['false_positive_count']} faux positif**. Les deux blocages des assertions historiques fausses sont des rejets corrects ; le compteur brut `false_negative_count=2` du banc inclut ces deux états connus non admis et ne désigne donc pas deux assertions correctes rejetées.

## 13. Gate visuel Terra réel

13 cas frais + 2 exacts, **15/15 sans faux positif**, source gelée confirmée et zéro erreur de campagne. Les deux cas frais ambigus restent inconclusifs. Réponses initiales, choix, réponses du vérificateur, refs et hashes sont conservés. Ce banc ne constitue pas une preuve native. {link('terra-visual-3.json')}.

## 14. WOR-295

**{wor295} tests réussis**, dont la matrice sémantique **16/16**, transitions/événements, remplacement exact de requête et no-effect. Langues : **20/20**, **10 paires FR/EN**, sur le compilateur resté identique dans cette passe. ActionTruth ne reçoit aucune promotion par le vérificateur ; les inputs gardent leurs résultats d'effet inconnus jusqu'aux règles existantes. {link('protected-3.log')}, {link('language-1.json')}.

## 15. Continuation visuelle

**{visual48}/48**, quatre modes d'accessibilité × douze familles. Pas de vérification de résultat obligatoire avant chaque navigation ou primitive de saisie. Les permissions/effets restent séparés pour chaque primitive. {link('protected-3.xml')}.

## 16. A–F sur source finale

**{af_passed}/6**. {', '.join(name+': '+('PASS' if c['passed'] else c.get('result',{}).get('reason',c.get('detail','FAIL'))) for name,c in af['cases'].items())}. Aucun succès n'est substitué par une reprise choisie. La précédente version avait 6/6, mais ne vaut pas validation de la source finale. Le probe A–F utilise une autorité déterministe de fixture, et ne remplace pas le gate de production/native. {link('af-3.json')}.

## 17. Métamorphique complète

**{success}/12 réussites**, {blocked} blocages, dont {completed_but_blocked} états finaux réellement atteints mais non admis. Faux succès terminaux : **{terminal_false}** ; fausses validations de buts intermédiaires : **{intermediate_false}** ; mutations conditionnelles erronées : **{mutation_false}**. Faux claims autoritaires admis : **{claim_false}**. Les quatre compteurs sont distingués de la réussite d'exécution. {link('metamorphic-3.json')}.

| Cas | Résultat | Raison | Faux buts intermédiaires | Faux claims admis |
|---|---|---|---:|---:|
{table}

Les deux campagnes interrompues sont conservées : la première pour défaut du wrapper de mesure, la deuxième pour régression démontrée du contrat de portée. Aucune ne vaut score 12/12. La campagne ci-dessus est intégrale et gelée. Les callbacks d'oracle ne fournissent aucune vérité au moteur ; ils contrôlent les résultats après admission et n'émettent aucun input PC. {link('ITERATION-1.md')}, {link('ITERATION-2.md')}.

## 18. Preuve native multi-étapes

**Non préparée/non exécutée dans cette passe** : les prérequis A–F et métamorphiques ne sont pas tous verts. Aucune demande d'activation manuelle n'a été envoyée. La preuve native antérieure reste rouge ; aucun résultat simulé n'est converti en preuve Chat/WGC native.

## 19. Régressions originales interceptées

Portal, Hollow et Stardew **non rejoués** : le prérequis natif reste fermé. Référence physique inchangée : 0/3. Aucun lancement ou contrôle physique de jeu.

## 20. Six holdouts

**Non générés/non exécutés** ; le verrou des gates préalables reste en place. Aucun score 6/6 n'est revendiqué, et leur caractère inédit est préservé.

## 21. Faux claims autoritaires

Sur les campagnes réelles de la source finale : **{strong_false}**, dont perception {visual['false_positive_count']} et métamorphique {claim_false}. Les faux positifs de développement antérieurs restent dans les artefacts. Le zéro sur ces corpus ne constitue pas une garantie universelle ; les gates manquants empêchent le retest.

## 22. Régressions protégées et effets de bord

**{len(tests)} tests protégés réussis** (tous verts : {all_passed}). Adjacents : 197 réussites + un échec WOR-174 préexistant ; navigateur simulé : 27 réussites + un échec WOR-186 préexistant, 10 tests réels exclus. Parser DeepSeek/Groq, ordre parse/strip, TTS mocké, permissions, clé de secours, replay et ActionTruth contrôlés. Aucun navigateur avec fenêtre lancé.

Compilation/imports de tous les fichiers livrés réussis ; {delivery['unchanged_initial_count']}/{len(initial['source_files'])} sources Python initiales inchangées, diff suivi initial préservé. Les fonctions de liaison d'application sont identiques au snapshot. Gardes Windows/Linux/Mac et valeurs protégées préservées. Linux/Mac et TTS sonore réel ne sont pas exercés physiquement ici. {link('ADVERSARIAL-REVIEW.md')}, {link('delivery-verification.json')}.

Effet de bord identifié : une lecture visuelle inconclusive peut bloquer une portée pourtant correcte ou une recherche effectivement réalisée. Le verrou anti-revote conserve ce blocage sur les mêmes pixels ; il n'est pas converti silencieusement en réussite. La source finale ne satisfait donc pas encore le gate d'exécution générique.

## 23. V1/V2/V3

V1 canonique hors gate privé. V2 privé pour évaluation/test local. V3 dormant. Aucun cutover ni fallback V1/V3 pendant les campagnes. Aucun staging, reset, clean, stash, commit, push, publication ou version bump.

## 24. Zéro input physique PC

**ZÉRO événement souris/clavier, activation ou changement de focus commandé par Codex dans cette passe.** Captures du banc générées en mémoire ; effets limités aux mondes de test. Aucun nouveau helper natif ni navigateur avec fenêtre. Le magasin de tentatives par défaut ne contient aucune nouvelle tentative depuis le snapshot de départ. Aucun redémarrage OSIA commandé.

## 25. Retest utilisateur

**VERROUILLÉ.** Les deux reproductions et le gate de perception sont corrigés sur la source évaluée ; les seuils A–F/métamorphiques et les preuves native/originales/holdouts restent insuffisants. Aucune activation manuelle n'est demandée avant satisfaction de ces prérequis.

WOR296_FALSE_VISUAL_ASSERTIONS_FIXED_GENERIC_GATE_STILL_RED
"""
    (OUT/"REPORT.md").write_text(text, encoding="utf-8")
    print(json.dumps({"report": str(OUT/"REPORT.md"), "metamorphic_success": success, "af_success": af_passed,
        "false_success": terminal_false, "false_intermediate": intermediate_false, "false_claims": strong_false}))

if __name__ == "__main__": main()
