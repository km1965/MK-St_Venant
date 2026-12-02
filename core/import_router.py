"""Routage automatique des imports XLSX selon la nature réelle du classeur.

Cinq formats sont reconnus :

* ``mkst`` : classeur généré par MK-St_Venant (feuilles « Points Hauts - Ventouses »,
  « Points Bas - Vidanges », ...) ;
* ``regime_permanent`` : export HydraRegime / Régime Permanent V01, avec la
  feuille ``Calculs Hydrauliques`` ;
* ``watergems`` : export de résultats WaterGems, avec ``Start Node`` /
  ``Stop Node`` / ``Length (m)`` / ``Diameter (mm)`` et un débit ou une cote
  hydraulique ;
* ``watergems_geometry`` / ``geometry_only`` : exports de géométrie seule
  (sans débit ni cote hydraulique), qui doivent d'abord être calculés dans
  HydraRegime.

Les imports spécialisés ne sont chargés qu'à la demande afin d'éviter les
importations circulaires avec ``core.excel_manager``.
"""

from __future__ import annotations

import unicodedata
from typing import Any, List

import openpyxl

from core.project_data import HydraulicProject


def _normalize(value: Any) -> str:
    text = unicodedata.normalize("NFKD", str(value or "")).encode("ascii", "ignore").decode()
    text = text.replace("(", " ").replace(")", " ").replace("[", " ").replace("]", " ")
    text = text.replace("/", " ").replace("_", " ").replace("-", " ").replace(".", " ")
    while "  " in text:
        text = text.replace("  ", " ")
    return text.strip().lower()


def _has_header(headers: List[str], aliases: tuple[str, ...]) -> bool:
    """Vrai si l'un des alias est présent, exactement ou comme sous-chaîne."""
    return any(
        alias in headers or any(alias in header for header in headers)
        for alias in aliases
    )


KIND_LABELS = {
    "mkst": "classeur MK-St_Venant",
    "regime_permanent": "résultats Régime Permanent V01",
    "watergems": "résultats WaterGems",
    "watergems_geometry": "géométrie WaterGems seule",
    "geometry_only": "géométrie seule",
}


def _geometry_error() -> ValueError:
    return ValueError(
        "Ce classeur contient uniquement la géométrie (conduites et points) "
        "sans débit ni cote hydraulique. Importez le classeur de résultats "
        "WaterGems avec les colonnes « Flow (L/s) » / « Hydraulic Grade (m) » "
        "ou le classeur de résultats Régime Permanent V01 produit par "
        "HydraRegime."
    )


def require_xlsx_kind(filepath: str, expected: str) -> str:
    """Vérifie qu'un classeur correspond au bouton d'import utilisé.

    Les exports de géométrie seule sont refusés explicitement : les importer
    avec un débit par défaut produirait des résultats hydrauliques faux.
    """
    kind = detect_xlsx_kind(filepath)
    if kind == expected:
        return kind
    if kind in ("watergems_geometry", "geometry_only"):
        raise _geometry_error()
    detected = KIND_LABELS.get(kind, kind)
    expected_label = KIND_LABELS.get(expected, expected)
    raise ValueError(
        f"Ce classeur est détecté comme « {detected} ». "
        f"Ce bouton attend un « {expected_label} ». "
        "Utilisez le bouton correspondant ou l'import générique."
    )


def detect_xlsx_kind(filepath: str) -> str:
    """Retourne ``mkst``, ``regime_permanent``, ``watergems``, ``watergems_geometry`` ou ``geometry_only``."""
    workbook = openpyxl.load_workbook(filepath, data_only=True, read_only=True)
    try:
        sheet_names = [_normalize(name) for name in workbook.sheetnames]

        if any("points hauts" in name or "points bas" in name for name in sheet_names):
            return "mkst"

        pipe_start = ("start node", "noeud debut", "debut", "depart")
        pipe_stop = ("stop node", "noeud fin", "fin", "arrivee")
        pipe_length = ("length m", "longueur m", "longueur")
        pipe_dn = ("diameter mm", "diametre mm", "dn mm", "dn", "diametre")
        result_markers = (
            "flow l s",
            "debit l s",
            "hydraulic grade",
            "cote piezometrique",
        )

        for sheet in workbook.worksheets:
            title = _normalize(sheet.title)
            for row in sheet.iter_rows(min_row=1, max_row=8, values_only=True):
                headers = [_normalize(cell) for cell in row]

                is_rp_sheet = "calculs hydrauliques" in title or (
                    _has_header(headers, ("piquet", "pk"))
                    and _has_header(headers, ("singularite",))
                )
                if is_rp_sheet and (
                    _has_header(headers, ("cote gii", "z gii", "z projet"))
                    or _has_header(headers, pipe_dn)
                ):
                    return "regime_permanent"

                is_pipe_sheet = (
                    _has_header(headers, pipe_start)
                    and _has_header(headers, pipe_stop)
                    and _has_header(headers, pipe_length)
                    and _has_header(headers, pipe_dn)
                )
                if is_pipe_sheet:
                    return (
                        "watergems"
                        if _has_header(headers, result_markers)
                        else "watergems_geometry"
                    )

                is_geometry_sheet = (
                    _has_header(headers, ("abscisse", "pm"))
                    and _has_header(headers, ("z gii", "z projet", "z tn"))
                    and _has_header(headers, ("equipement", "conduite", "cond"))
                )
                if is_geometry_sheet:
                    return "geometry_only"
        return "mkst"
    finally:
        workbook.close()


def import_xlsx_auto(filepath: str) -> List[HydraulicProject]:
    """Importe un classeur quel que soit son producteur et renvoie ses projets.

    Un classeur WaterGems peut contenir plusieurs branches : tous les projets
    sont alors retournés. Les autres formats renvoient un seul projet.
    """
    kind = detect_xlsx_kind(filepath)

    if kind == "regime_permanent":
        from core.regime_permanent_bridge import import_regime_permanent_xlsx
        return [import_regime_permanent_xlsx(filepath)]

    if kind == "watergems":
        from core.watergems_bridge import import_watergems_xlsx
        return import_watergems_xlsx(filepath)

    if kind in ("watergems_geometry", "geometry_only"):
        raise _geometry_error()

    from core.excel_manager import import_project_from_xlsx
    return [import_project_from_xlsx(filepath)]
