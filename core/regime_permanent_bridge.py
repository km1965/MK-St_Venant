"""
Pont d'import depuis les classeurs générés par MK-REGIME_PERMANENT_V1
(HydraRegime Pro) vers MK-St_Venant.

Le classeur exporté contient un tableau « Calculs Hydrauliques » avec, pour
chaque piquet, l'abscisse, les cotes, le DN, le matériau et la colonne
« Singularité » où figurent déjà les mots-clés VENTOUSE / VIDANGE.

Ce module ne réutilise pas l'importeur de l'autre application : celui-ci
mappe notamment « Ksing » sur la colonne « j (m/km) » et « PFA Adoptée » sur
« PFA Calculée » (formule sans valeur en cache). La lecture est donc faite
par noms d'en-têtes normalisés, en valeurs littérales uniquement.

Deux formats sont pris en charge :
  - format actuel (18 colonnes, avec DN et Matériau) ;
  - ancien format (16 colonnes, sans DN/Matériau, ex. Guercif 630 piquets).

Les grandeurs calculées par MK-St_Venant (Qair, diamètres, temps de vidange)
sont ensuite obtenues par le moteur habituel via HydraulicProject.calculate_all().
"""

from __future__ import annotations

import math
import re
import unicodedata
from collections import Counter
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

import openpyxl

from core.catalog import PIPE_MATERIALS
from core.excel_manager import parse_float_safe
from core.project_data import (
    AirValvePoint,
    DrainPoint,
    HydraulicProject,
    ProfilePoint,
    ProjectIdentity,
)
from core.profile_analysis import ensure_pressure_envelopes


TITRE_PREFIX = "NOTE DE CALCUL HYDRAULIQUE EN RÉGIME PERMANENT - "

# Mots-clés détectés dans la colonne « Singularité » / « Equipement ».
HIGH_KEYWORDS = (
    "ventouse",
    "purgeur air",
    "purgeur sonique",
    "clapet entree air",
    "air valve",
)
LOW_KEYWORDS = (
    "vidange",
    "decharge de fond",
    "decharge fond",
    "drain",
    "purge bas",
)

# Seuils de détection des points hauts/bas quand la colonne Singularité
# ne contient aucun équipement explicite.
DEFAULT_MIN_PROMINENCE_M = 0.50
DEFAULT_MIN_SPACING_M = 20.0


COLUMN_ALIASES: Dict[str, Tuple[str, ...]] = {
    "piquet": ("piquet", "num", "profil", "borne"),
    "dist_partielle": ("distance partielle", "dist partielle", "dist part", "dx"),
    "dist_cumulee": (
        "distance cumulee",
        "distance cumulee m",
        "pm",
        "abscisse",
        "abscisse pk",
        "pk",
    ),
    "cote_tn": ("cote tn", "cote tn mngm", "cote tn m", "z tn", "terrain naturel"),
    "cote_gii": (
        "cote gii",
        "cote gii mngm",
        "cote gii m",
        "z gii",
        "z projet",
        "cote projet",
        "radier",
    ),
    "diametre_mm": ("dn mm", "dn", "diametre mm", "diametre", "diametre nominal"),
    "nature": ("materiau nature", "materiau", "nature", "conduite", "cond"),
    "singularite": ("singularite", "equipement", "accessoire", "ouvrage"),
    "c_piezo": ("c piezo", "c piezo mngm", "cpiezo", "cote piezometrique"),
    "vitesse": ("vitesse m s", "vitesse"),
    "pfa_adoptee": ("pfa adoptee bar", "pfa adoptee"),
}


@dataclass
class PiquetImport:
    """Ligne brute extraite de la feuille des calculs hydrauliques."""

    piquet: str
    pm: float
    cote_gii: float
    cote_tn: Optional[float] = None
    dn_mm: Optional[float] = None
    nature: str = ""
    singularite: str = ""
    c_piezo: Optional[float] = None


@dataclass
class _PointGeometry:
    pm: float
    z: float
    dn_m: float
    nature: str
    singularite: str = ""


# ---------------------------------------------------------------------------
# Utilitaires de lecture
# ---------------------------------------------------------------------------


def _normalize(text: Any) -> str:
    """Normalise un libellé d'en-tête (accents, apostrophes, ponctuation)."""
    value = unicodedata.normalize("NFKD", str(text or "")).encode("ascii", "ignore").decode()
    value = value.replace("\r", " ").replace("\n", " ").replace("/", " ")
    value = value.replace("_", " ").replace("-", " ").replace(".", " ")
    value = value.replace("'", " ").replace("’", " ").replace("`", " ")
    while "  " in value:
        value = value.replace("  ", " ")
    return value.strip().strip(":").strip().lower()


def _build_header_map(row_values: Tuple[Any, ...]) -> Dict[str, int]:
    """Associe chaque clé standard à l'index de colonne correspondant."""
    normalized = [_normalize(cell) for cell in row_values]
    mapping: Dict[str, int] = {}

    for key, aliases in COLUMN_ALIASES.items():
        # Correspondance exacte prioritaire (évite p.ex. « PFA Calculée »
        # capturée par l'alias « pfa »).
        for alias in aliases:
            if alias in normalized:
                mapping[key] = normalized.index(alias)
                break
        if key in mapping:
            continue
        # Repli par sous-chaîne, uniquement sur une colonne non déjà attribuée.
        for alias in aliases:
            for idx, header in enumerate(normalized):
                if header and alias in header and idx not in mapping.values():
                    mapping[key] = idx
                    break
            if key in mapping:
                break
    return mapping


def _sheet_rows(sheet: Any, max_row: Optional[int] = None) -> List[Tuple[Any, ...]]:
    """Matérialise les lignes d'une feuille en lecture seule (une seule passe)."""
    kwargs = {"values_only": True}
    if max_row is not None:
        kwargs["max_row"] = max_row
    return list(sheet.iter_rows(**kwargs))


def _find_data_sheet(workbook: openpyxl.Workbook) -> Tuple[Any, int, Dict[str, int]]:
    """Repère la feuille et la ligne d'en-tête contenant le tableau des piquets."""
    best: Tuple[Optional[Any], int, Dict[str, int], int] = (None, 1, {}, -1)

    for sheet in workbook.worksheets:
        for row_idx, row_values in enumerate(_sheet_rows(sheet, max_row=12), 1):
            mapping = _build_header_map(row_values)
            score = len(mapping)
            if all(key in mapping for key in ("dist_cumulee", "cote_gii")):
                score += 10
            if score > best[3]:
                best = (sheet, row_idx, mapping, score)

    if best[0] is None or best[3] < 3:
        raise ValueError(
            "Aucun tableau de piquets exploitable trouvé dans le classeur "
            "(feuille « Calculs Hydrauliques » attendue)."
        )
    return best[0], best[1], best[2]


def _read_piquets(sheet: Any, header_row: int, mapping: Dict[str, int]) -> List[PiquetImport]:
    """Lit les piquets en valeurs littérales (les colonnes de formules sont ignorées)."""

    def value(row_values: Tuple[Any, ...], key: str) -> Any:
        idx = mapping.get(key)
        return row_values[idx] if idx is not None and idx < len(row_values) else None

    rows: List[PiquetImport] = []
    for row_values in _sheet_rows(sheet)[header_row:]:
        pm = parse_float_safe(value(row_values, "dist_cumulee"))
        z_gii = parse_float_safe(value(row_values, "cote_gii"))
        if pm is None or z_gii is None:
            continue
        rows.append(
            PiquetImport(
                piquet=str(value(row_values, "piquet") or ""),
                pm=pm,
                cote_gii=z_gii,
                cote_tn=parse_float_safe(value(row_values, "cote_tn")),
                dn_mm=parse_float_safe(value(row_values, "diametre_mm")),
                nature=str(value(row_values, "nature") or ""),
                singularite=str(value(row_values, "singularite") or ""),
                c_piezo=parse_float_safe(value(row_values, "c_piezo")),
            )
        )

    if not rows:
        raise ValueError("Le tableau des piquets ne contient aucune ligne exploitable.")
    rows.sort(key=lambda item: item.pm)
    return rows


def _extract_number(text: str, unit: str) -> Optional[float]:
    """Extrait « 0,103 » d'un libellé du type « 103,0 l/s (0,103 m³/s) »."""
    pattern = rf"([0-9]+(?:[.,][0-9]+)?)\s*{re.escape(unit)}"
    match = re.search(pattern, text, flags=re.IGNORECASE)
    return parse_float_safe(match.group(1)) if match else None


def _read_global_params(workbook: openpyxl.Workbook) -> Dict[str, Optional[float]]:
    """Récupère Q, DN de référence et cote statique depuis « Formulaire »."""
    params: Dict[str, Optional[float]] = {
        "q_m3s": None,
        "q_ls": None,
        "dn_mm": None,
        "z_phe": None,
        "marge_pfa_bar": None,
    }

    sheet = None
    for name in workbook.sheetnames:
        if _normalize(name) == "formulaire":
            sheet = workbook[name]
            break

    if sheet is not None:
        for row_values in _sheet_rows(sheet, max_row=40):
            label = _normalize(row_values[0] if len(row_values) > 0 else None)
            unit = _normalize(row_values[3] if len(row_values) > 3 else None)
            val = parse_float_safe(row_values[2] if len(row_values) > 2 else None)
            if val is None:
                continue
            if "debit" in label and "dimensionnement" in label:
                if "m3 s" in unit:
                    params["q_m3s"] = val
                elif "l s" in unit:
                    params["q_ls"] = val
            elif "diametre nominal" in label:
                params["dn_mm"] = val
            elif "cote statique amont" in label or "phe" in label:
                params["z_phe"] = val
            elif "marge" in label and "pfa" in label:
                params["marge_pfa_bar"] = val

    # Repli sur la feuille Synthèse : « 103,0 l/s (0,103 m³/s) ».
    if params["q_m3s"] is None and params["q_ls"] is None:
        for name in workbook.sheetnames:
            if "synthese" not in _normalize(name):
                continue
            for row_values in _sheet_rows(workbook[name], max_row=40):
                label = _normalize(row_values[0] if row_values else None)
                if "debit" not in label or "dimensionnement" not in label:
                    continue
                text = str(row_values[1] if len(row_values) > 1 else "")
                params["q_m3s"] = _extract_number(text, "m")
                params["q_ls"] = _extract_number(text, "l")
                break
            break

    if params["q_m3s"] is None and params["q_ls"] is not None:
        params["q_m3s"] = params["q_ls"] / 1000.0
    return params


def _cell(row_values: Tuple[Any, ...], index: int) -> Any:
    return row_values[index] if index < len(row_values) else None


def _read_identity(
    workbook: openpyxl.Workbook, filepath: str = ""
) -> Tuple[str, str, ProjectIdentity]:
    """Reprend le titre et le cartouche de la feuille « Synthèse & Paramètres »."""
    identity = ProjectIdentity()
    name = "Projet Régime Permanent importé"
    description = ""

    sheet = None
    for ws in workbook.worksheets:
        if "synthese" in _normalize(ws.title):
            sheet = ws
            break
    if sheet is None:
        return name, description, identity

    rows = _sheet_rows(sheet, max_row=15)
    titre = str(_cell(rows[0], 0) or "") if rows else ""

    # Certains exports ne conservent qu'un « T » en A1 (cellule fusionnée
    # dégradée). On tente alors les autres cellules du cartouche, puis le nom
    # du classeur, plutôt que de garder un titre inexploitable.
    if len(titre) < 10:
        candidat = ""
        for row_values in rows[:3]:
            for val in row_values[:7]:
                text = str(val or "").strip()
                if len(text) > len(candidat) and (
                    "note de calcul" in text.lower() or len(text) > 20
                ):
                    candidat = text
        titre = candidat or os_basename(filepath).rsplit(".", 1)[0]

    if titre:
        name = titre.replace(TITRE_PREFIX, "").strip() or name

    label_fields = {
        "marche": "numero_marche",
        "maitre d ouvrage": "maitre_ouvrage",
        "auteur": "responsable_projet",
        "verifie par": "bureau_etudes",
        "date": "date_etude",
    }
    for row_values in rows:
        for key_col, val_col in ((0, 1), (3, 4)):
            key = _normalize(_cell(row_values, key_col))
            val = _cell(row_values, val_col)
            if not key or val is None:
                continue
            text = str(val).strip()
            if key == "marche":
                text = re.sub(r"^MARCHE\s*N°?\s*", "", text, flags=re.IGNORECASE)
                text = re.sub(r"[\.\s]+$", "", text).strip()
            if key in label_fields:
                setattr(identity, label_fields[key], text)
            elif key == "lot":
                identity.reference_dossier = text
            elif key == "troncon":
                description = text
            elif key == "entreprise" and text:
                # Champ sans équivalent direct dans ProjectIdentity : conservé
                # dans le préambule du rapport plutôt que perdu.
                identity.preamble = (
                    (identity.preamble + "\n" if identity.preamble else "")
                    + f"Entreprise : {text}"
                )

    return name, description, identity


# ---------------------------------------------------------------------------
# Matériaux / équipements
# ---------------------------------------------------------------------------


def _material_key(nature: str) -> Tuple[str, float]:
    """Convertit un matériau HydraRegime en clé PIPE_MATERIALS et coefficient Ks."""
    text = _normalize(nature)
    if not text:
        key = "PRV (Polyester Renforcé Verre)"
        return key, float(PIPE_MATERIALS[key]["Ks"])
    if "prv" in text or "polyester" in text or "verre" in text:
        key = "PRV (Polyester Renforcé Verre)"
    elif "pvc" in text:
        key = "PVC (Polychlorure de Vinyle)"
    elif "acier" in text or text.endswith(" ar"):
        key = "Acier"
    elif "fonte" in text:
        key = "Fonte ductile"
    elif "pehd" in text or "polyethylene" in text:
        key = "PEHD (Polyéthylène Haute Densité)"
    elif "beton" in text:
        key = "Béton armé"
    else:
        key = "PRV (Polyester Renforcé Verre)"
    return key, float(PIPE_MATERIALS[key]["Ks"])


def _equipment_kind(singularite: str) -> Optional[str]:
    """Retourne 'high' pour une ventouse, 'low' pour une vidange, sinon None."""
    text = _normalize(singularite)
    if not text:
        return None
    if any(keyword in text for keyword in LOW_KEYWORDS):
        return "low"
    if any(keyword in text for keyword in HIGH_KEYWORDS):
        return "high"
    return None


def _detect_extrema(
    rows: List[PiquetImport],
    prominence: float,
    spacing: float,
) -> Tuple[List[_PointGeometry], List[_PointGeometry]]:
    """Détection de repli : points hauts/bas locaux de la cote GII."""
    highs: List[_PointGeometry] = []
    lows: List[_PointGeometry] = []

    for idx in range(1, len(rows) - 1):
        prev_row, row, next_row = rows[idx - 1], rows[idx], rows[idx + 1]
        if row.cote_gii >= prev_row.cote_gii and row.cote_gii >= next_row.cote_gii:
            if row.cote_gii - min(prev_row.cote_gii, next_row.cote_gii) >= prominence:
                highs.append(_PointGeometry(row.pm, row.cote_gii, 0.0, row.nature, row.singularite))
        elif row.cote_gii <= prev_row.cote_gii and row.cote_gii <= next_row.cote_gii:
            if max(prev_row.cote_gii, next_row.cote_gii) - row.cote_gii >= prominence:
                lows.append(_PointGeometry(row.pm, row.cote_gii, 0.0, row.nature, row.singularite))

    def filter_spaced(points: List[_PointGeometry]) -> List[_PointGeometry]:
        kept: List[_PointGeometry] = []
        for point in sorted(points, key=lambda p: p.pm):
            if not kept or point.pm - kept[-1].pm >= spacing:
                kept.append(point)
        return kept

    return filter_spaced(highs), filter_spaced(lows)


def _link_neighbours(
    highs: List[_PointGeometry], lows: List[_PointGeometry]
) -> None:
    """Associe à chaque point le point adverse amont et aval les plus proches."""
    if not highs or not lows:
        return

    for high in highs:
        upstream = [p for p in lows if p.pm < high.pm]
        downstream = [p for p in lows if p.pm > high.pm]
        high_up = max(upstream, key=lambda p: p.pm) if upstream else None
        high_down = min(downstream, key=lambda p: p.pm) if downstream else None
        if high_up is None and high_down is None:
            high_up = min(lows, key=lambda p: abs(p.pm - high.pm))
        high.pm_amont = high_up.pm if high_up else None
        high.z_amont = high_up.z if high_up else None
        high.pm_aval = high_down.pm if high_down else None
        high.z_aval = high_down.z if high_down else None

    for low in lows:
        upstream = [p for p in highs if p.pm < low.pm]
        downstream = [p for p in highs if p.pm > low.pm]
        low_up = max(upstream, key=lambda p: p.pm) if upstream else None
        low_down = min(downstream, key=lambda p: p.pm) if downstream else None
        if low_up is None and low_down is None:
            low_up = min(highs, key=lambda p: abs(p.pm - low.pm))
        low.pm_amont = low_up.pm if low_up else None
        low.z_amont = low_up.z if low_up else None
        low.pm_aval = low_down.pm if low_down else None
        low.z_aval = low_down.z if low_down else None


# ---------------------------------------------------------------------------
# API publique
# ---------------------------------------------------------------------------


def import_regime_permanent_xlsx(
    filepath: str,
    min_prominence_m: float = DEFAULT_MIN_PROMINENCE_M,
    min_spacing_m: float = DEFAULT_MIN_SPACING_M,
) -> HydraulicProject:
    """
    Importe un classeur exporté par HydraRegime Pro et renvoie un projet
    MK-St_Venant prêt à l'emploi (calculs déjà effectués).

    Les points hauts/bas sont lus dans la colonne « Singularité » lorsqu'elle
    contient VENTOUSE / VIDANGE ; à défaut, ils sont déduits des extrema
    locaux de la cote GII.
    """
    workbook = openpyxl.load_workbook(filepath, data_only=True, read_only=True)
    try:
        sheet, header_row, mapping = _find_data_sheet(workbook)
        rows = _read_piquets(sheet, header_row, mapping)
        params = _read_global_params(workbook)
        name, description, identity = _read_identity(workbook, filepath)

        # Diamètre et matériau prédominants (pondérés par le linéaire).
        dn_counter: Counter = Counter()
        nature_counter: Counter = Counter()
        for idx, row in enumerate(rows):
            if idx + 1 < len(rows):
                segment = max(0.0, rows[idx + 1].pm - row.pm)
            elif idx > 0:
                segment = max(0.0, row.pm - rows[idx - 1].pm)
            else:
                segment = 1.0
            if row.dn_mm and row.dn_mm > 0:
                dn_counter[round(row.dn_mm, 1)] += segment
            if row.nature:
                nature_counter[row.nature] += segment

        fallback_dn_mm = params["dn_mm"] or 2000.0
        dn_dominant_mm = dn_counter.most_common(1)[0][0] if dn_counter else fallback_dn_mm
        dn_main_m = dn_dominant_mm / 1000.0

        dominant_nature = nature_counter.most_common(1)[0][0] if nature_counter else "PRV"
        material_key, ks_strickler = _material_key(dominant_nature)
        thickness_ratio = float(PIPE_MATERIALS[material_key]["default_thickness_ratio"])
        thickness_m = max(0.004, thickness_ratio * dn_main_m)

        explicit_highs = [
            _PointGeometry(r.pm, r.cote_gii, 0.0, r.nature, r.singularite)
            for r in rows
            if _equipment_kind(r.singularite) == "high"
        ]
        explicit_lows = [
            _PointGeometry(r.pm, r.cote_gii, 0.0, r.nature, r.singularite)
            for r in rows
            if _equipment_kind(r.singularite) == "low"
        ]

        detection_mode = "singularite"
        if not explicit_highs or not explicit_lows:
            detected_highs, detected_lows = _detect_extrema(rows, min_prominence_m, min_spacing_m)
            if not explicit_highs:
                explicit_highs = detected_highs
            if not explicit_lows:
                explicit_lows = detected_lows
            detection_mode = "mixte"

        if not explicit_highs or not explicit_lows:
            raise ValueError(
                "Aucun point haut ou point bas n'a pu être identifié dans ce classeur."
            )

        for point in explicit_highs + explicit_lows:
            row = next((r for r in rows if math.isclose(r.pm, point.pm, abs_tol=0.01)), None)
            dn_mm = row.dn_mm if row and row.dn_mm and row.dn_mm > 0 else dn_dominant_mm
            point.dn_m = dn_mm / 1000.0
            if not point.nature and row:
                point.nature = row.nature

        _link_neighbours(explicit_highs, explicit_lows)

        project = HydraulicProject(
            name=name,
            description=(
                description
                or f"Importé depuis {os_basename(filepath)} "
                f"({detection_mode}, {len(rows)} piquets)"
            ),
            identity=identity,
            dn_main_conduite_m=dn_main_m,
            pipe_material=material_key,
            pipe_thickness_m=thickness_m,
            ks_strickler=ks_strickler,
            v_filling_ms=0.5,
            delta_p_admiss_mce=3.0,
            q_nominal_water_m3s=params["q_m3s"] if params["q_m3s"] is not None else 5.3,
            target_drain_time_hours=2.0,
            drain_discharge_k=0.70,
        )

        project.profile_points = [
            ProfilePoint(
                pm=row.pm,
                z_terrain=row.cote_tn if row.cote_tn is not None else row.cote_gii,
                z_pipe=row.cote_gii,
                dn_m=(row.dn_mm or dn_dominant_mm) / 1000.0,
                material=row.nature,
                piezo_m=row.c_piezo,
                source="regime_permanent",
            )
            for row in rows
        ]

        project.air_valves = [
            AirValvePoint(
                id=idx,
                pm=point.pm,
                z_terrain=point.z,
                dn_conduite_m=point.dn_m,
                pm_amont=point.pm_amont,
                z_amont=point.z_amont,
                pm_aval=point.pm_aval,
                z_aval=point.z_aval,
                initial_equipment=point.singularite,
            )
            for idx, point in enumerate(explicit_highs, 1)
        ]

        project.drains = [
            DrainPoint(
                id=idx,
                pm=point.pm,
                z_terrain=point.z,
                dn_conduite_m=point.dn_m,
                pm_amont=point.pm_amont,
                z_amont=point.z_amont,
                pm_aval=point.pm_aval,
                z_aval=point.z_aval,
                dn_retained_mm=400,
                auto_dn_retained=True,
            )
            for idx, point in enumerate(explicit_lows, 1)
        ]

        project.calculate_all()
        ensure_pressure_envelopes(project)
        return project
    finally:
        workbook.close()


def os_basename(filepath: str) -> str:
    """Nom de fichier portable (Windows/POSIX)."""
    return str(filepath or "").replace("\\", "/").split("/")[-1]


def import_summary(project: HydraulicProject) -> str:
    """Petit récapitulatif utilisé par les messages de l'interface."""
    stats = project.get_summary_stats()
    q_air_total = sum(v.q_air_max_m3s for v in project.air_valves)
    q_drain_total = sum(d.q_moyen_m3s for d in project.drains)
    return (
        f"• {len(project.air_valves)} points hauts (ventouses), "
        f"{stats['air_valves_compliant']} conformes\n"
        f"• {len(project.drains)} points bas (vidanges), "
        f"{stats['drains_compliant']} conformes\n"
        f"• Débit d'air total requis : {q_air_total:,.2f} m³/s\n"
        f"• Débit moyen de vidange : {q_drain_total:,.3f} m³/s"
    )
