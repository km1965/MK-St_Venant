# Changelog — MK-St_Venant

Toutes les versions notables de l'application sont documentées ici.

## v1.2.4 — 2026-12-02

### Profils de pression avant / après implantation
- Le modèle `HydraulicProject` conserve désormais le profil importé (`ProfilePoint` : PM, cote terrain, cote fil d'eau, DN, matériau, cote piézométrique) au lieu de le jeter à l'import.
- Les ponts HydraRegime et WaterGems remplissent ce profil depuis respectivement la colonne `c_piezo` et les hauteurs piézométriques `hg` des nœuds ; le profil est sérialisé dans le JSON projet et copié lors d'un changement de branche.
- Nouveau module `core/profile_analysis.py` : pression permanente déduite de `HGL − fil d'eau`, enveloppe avant implantation par l'onde d'Allievi `ΔH = a·V/g`, enveloppe après implantation bornée à `P_permanente ± ΔP_admissible`.
- Nouveau graphique `plot_pressure_profiles()` : terrain, fil d'eau et ligne piézométrique en haut ; pressions min/max avant/après, bande admissible et repères ventouses/vidanges en bas.
- Rapport Word, section 6.1 : figure dédiée + tableau de synthèse des pressions aux points clés + alerte explicite lorsque la ligne piézométrique importée passe sous le fil d'eau (dépression permanente que les ventouses ne peuvent pas corriger).
- Vue Profil : nouvelle option « Profil + pressions avant/après ». Pack graphique : 5e export `05_Profil_pressions_avant_apres.png`.
- Export XLSX : nouvelle feuille « Profil & Pressions » avec mise en évidence des points hors bande admissible.
- Le rapport précise que l'enveloppe après implantation est une estimation d'avant-projet fondée sur Allievi et le seuil d'admission des ventouses, et non une simulation transitoire complète.

### Livrable
- Exécutable Windows PyInstaller régénéré en v1.2.4 (`Mk_Stvenant_Allievi_Strickler-Bernoulli.exe`, archive `Mk_Stvenant_Allievi_Strickler-Bernoulli_v1.2.4-win64.zip`).

## v1.2.3 — 2026-12-02

### Sécurisation des boutons d'import dédiés
- Les boutons **Régime Permanent V01** et **WaterGems** vérifient désormais le format réel du classeur avant de lancer leur importateur.
- Un classeur de géométrie seule (`export WG.xlsx`, `Tabulation.xlsx`) est refusé par les trois chemins d'import (générique, Régime Permanent, WaterGems) avec un message explicite : aucun projet n'est chargé et aucun débit par défaut n'est utilisé.
- Un classeur WaterGems sélectionné dans le bouton Régime Permanent (ou inversement) est refusé avec indication du format détecté et du bouton à utiliser.
- Ajout de `require_xlsx_kind()` dans `core/import_router.py` pour centraliser cette validation.

### Livrable
- Exécutable Windows PyInstaller régénéré en v1.2.3 (`Mk_Stvenant_Allievi_Strickler-Bernoulli.exe`, archive `Mk_Stvenant_Allievi_Strickler-Bernoulli_v1.2.3-win64.zip`).

## v1.2.2 — 2026-12-01

### Correction des imports
- Le bouton générique « Sélectionner et Importer un Fichier XLSX » (onglet Imports / Exports et menu Fichier) reconnaît désormais automatiquement le producteur du classeur au lieu d'appliquer systématiquement le gabarit MK‑St_Venant. Un export HydraRegime ou WaterGems importé par ce bouton charge donc bien ses points hauts/bas et déclenche le recalcul.
- Nouveau module `core/import_router.py` : détection des formats `mkst`, `regime_permanent`, `watergems` et des exports de géométrie seule. Ces derniers affichent un message explicite au lieu de charger un projet vide.
- La détection couvre aussi les en-têtes français (`DEPART`, `ARRIVEE`, `LONGUEUR`, `DN`) et les variantes WaterGems sans feuille « Canalisations ».

### Interface
- Ajout de deux boutons directement visibles dans la barre latérale de la fenêtre principale : « 🔗 Régime Permanent V01 » et « 🌐 WaterGems (branches) », en plus du bouton d'import générique déjà présent.
- Les trois accès (barre latérale, menu Fichier et onglet Imports / Exports) utilisent les mêmes importateurs spécialisés.

### Livrable
- Exécutable Windows PyInstaller régénéré en v1.2.2 (`Mk_Stvenant_Allievi_Strickler-Bernoulli.exe`, archive `Mk_Stvenant_Allievi_Strickler-Bernoulli_v1.2.2-win64.zip`).
- Alignement de la version affichée dans l'À propos et dans le rapport Word sur `1.2.2`.

## v1.2.1 — 2026-12-01

### Pont Régime Permanent → MK-St_Venant
- Nouveau module `core/regime_permanent_bridge.py` : import direct d'un `Note_Calcul_Hydraulique.xlsx` généré par `MK-REGIME_PERMANENT_V1` (formats 18 et 16 colonnes), lecture par en-têtes exacts sans dépendre des formules Excel non calculées.
- Détection des `VENTOUSE` / `VIDANGE` depuis la colonne « Singularité », avec repli sur les extrema locaux de la cote GII ; conversions DN mm → m, débit l/s → m³/s et matériau → Ks.
- Nouveau bouton « Importer résultats Régime Permanent (.xlsx) » et nouvelle entrée dans le menu Fichier ; identité projet (marché, lot, tronçon, MO, entreprise) reprise dans le projet importé.
- Les débits d'air et le débit moyen de vidange équivalent sont recalculés par le moteur MK‑St_Venant ; nouveau champ `DrainPoint.q_moyen_m3s` affiché dans la vue Vidanges, l'export XLSX et le rapport Word.

### Import WaterGems multi-branches
- Nouveau module `core/watergems_bridge.py` : lecture des classeurs de résultats WaterGems, reconstruction du graphe conduites/nœuds, détection de la bifurcation réseau (en excluant les têtes de pompage `PMP-1`, `PMP-2`), conversions DN/DI, débit et matériau → Ks.
- Reconstruction des abscisses et des cotes depuis les nœuds, avec prise en compte des conduites de longueur nulle (traversées) pour préserver la continuité du réseau.
- Détection des points hauts/bas par extrema locaux (précision 0,10 m) ; chaque branche est convertie en `HydraulicProject` indépendant et recalculée.
- Nouveaux bouton « Importer résultats WaterGems » et entrée dans le menu Fichier ; sélecteur « Branche active » dans la barre latérale pour basculer entre branches sans perdre les modifications.
- Ks alignés sur l'état de service : 90–115 m^(1/3)/s pour une conduite neuve/lisse (PVC projeté : 100, acier : 95) et 75–85 m^(1/3)/s pour une conduite en service (AC existant : 80), conformément à la formule de Manning-Strickler avec `Rh = D/4`.
- Validation sur `RP_DN exist 226,67.xlsx` : branche PVC projetée (41,33 l/s, DI 176,20 mm, 7 467 m) et branche AC existante (68,67 l/s, DI 226,67 mm, 7 410 m), aller-retour XLSX et rapport DOCX OK. Les courts raccords acier de pompage sont exclus des linéaires.

### Livrable
- Exécutable Windows PyInstaller régénéré en v1.2.1 (`Mk_Stvenant_Allievi_Strickler-Bernoulli.exe`).
- Documentation des prérequis de production des classeurs sources : application **HydraRegime / Régime Permanent V01** pour l'import HydraRegime et **WaterGems** pour l'import multi-branches.

## v1.2.0 — 2026-11-26

### Catalogue des organes d'air
- **Nouvelle base catalogue MCP** issue de `Tableau_Recapitulatif_Debits_Ventouses_MCP.xlsx` : 11 DN, courbes grand/petit orifice, dimensions, poids, débits critiques et montages en chandelier (DN conduite > 900 mm).
- La base MCP est sélectionnable dans le Tableau de bord, le Simulateur de casse franche et la vue Catalogue, aux côtés de CEAI/SNH et PAM/SNH.
- Dimensionnement MCP à 0,3 bar en admission (≈ 3 mCE) et 0,1 bar en évacuation (≈ 1 mCE) ; les valeurs critiques −0,5 bar / +0,9 bar sont affichées à titre d'information.
- Nouvel onglet « Ventouses MCP (Excel) » et catalogue MCP ajouté à l'export Excel.

### Données du projet & rapports
- Nouvel onglet **« Données du Projet »** : MO, maîtrise d'œuvre, BET, lieu/commune/province/pays, marché, responsable, date, référence, introduction et préambule.
- Ces informations alimentent la section 1 du rapport Word et la feuille « Données Projet » de l'export Excel ; un texte standard est généré si les champs sont vides.
- Persistance `.mkst.json` et import Excel prennent en charge l'identité du projet.

### Matériaux
- Ajout du **PVC (Polychlorure de Vinyle)** : `E = 3 GPa`, `Ks = 100`, disponible dans le dashboard, le simulateur et le catalogue.

### Vidanges — temps cible et DN retenu
- **Suppression de toute valeur figée à 2 h** : le coefficient de la formule de diamètre est recalculé pour le temps cible saisi (6,693 à 2 h, 9,465 à 1 h, 13,386 à 30 min).
- **Le DN recommandé est imposé comme DN retenu en mode auto** : il suit automatiquement le temps cible. Un mode manuel reste disponible (case dans la boîte de dialogue d'un point bas, bouton « Tester DN 400 Uniformisé ») ; les anciens projets avec DN manuel sont préservés.
- Libellés dynamiques dans le tableau de bord, la vue Vidanges, le rapport Word et l'export Excel.
- L'import Excel restaure désormais les paramètres généraux, dont le temps objectif (auparavant réinitialisé à 2 h).

### Livrable
- Exécutable Windows PyInstaller régénéré en v1.2.0, avec catalogue MCP embarqué pour traçabilité.
