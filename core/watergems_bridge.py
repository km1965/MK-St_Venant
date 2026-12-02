"""
Pont d'import depuis les tableaux de résultats WaterGems / WaterGEMS (.xlsx)
vers MK-St_Venant.

Contrairement aux exports HydraRegime (une seule conduite), les classeurs
WaterGems peuvent représenter un réseau à plusieurs branches en parallèle.
Le format rencontré sur l'AEP de M'rirt contient :

  - une feuille de conduites :
        Label, Start Node, Stop Node, Length (m), Diameter (mm), Material,
        Flow (L/s), Hydraulic Grade (Start/Stop) (m), Pressure (Start/Stop)
        (bars), Darcy-Weisbach e (mm), ...
  - une feuille de nœuds :
        ID, Label, X (m), Y (m), Elevation (m), Hydraulic Grade (m),
        Pressure (bars)

Le module reconstruit le graphe hydraulique, détecte la bifurcation, sépare
les branches, reconstitue les cotes et les abscisses, puis déduit les points
hauts / points bas par extrema locaux. Chaque branche devient un
HydraulicProject autonome, prêt à être calculé par le moteur MK-St_Venant.

Les nœuds de pompage et le tronc commun en amont de la bifurcation
(R-3 → PMP → J-5) sont volontairement exclus : ils ne font pas partie des
branches à équiper.
"""

from __future__ import annotations

import unicodedata
from collections import Counter, defaultdict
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
from core.regime_permanent_bridge import (
    _PointGeometry,
    _link_neighbours,
    os_basename,
)


# 0,10 m reproduit la détection HydraRegime sur le tronçon PVC du modèle
# M'rirt (15 points hauts / 15 points bas). Une valeur plus élevée ne garde
# que les extréma très marqués et sous-estime les équipements.
DEFAULT_MIN_PROMINENCE_M = 0.10
DEFAULT_MIN_SPACING_M = 20.0

# Matériaux WaterGems → clés du catalogue MK-St_Venant.
# Ks retenus selon l'état de la conduite :
#   - neuve / paroi lisse (ε ≈ 0,025 mm) : Ks = 90 à 115 m^(1/3)/s ;
#   - en service, légère rugosité ou dépôts : Ks = 75 à 85 m^(1/3)/s.
# La branche PVC projetée est neuve (Ks = 100) ; la branche AC existante est
# traitée comme une conduite en service (Ks = 80).
MATERIAL_MAP: Dict[str, Tuple[str, float]] = {
    "pvc": ("PVC (Polychlorure de Vinyle)", 100.0),
    "polyethylene": ("PEHD (Polyéthylène Haute Densité)", 110.0),
    "pehd": ("PEHD (Polyéthylène Haute Densité)", 110.0),
    "prv": ("PRV (Polyester Renforcé Verre)", 104.0),
    "steel": ("Acier", 95.0),
    "acier": ("Acier", 95.0),
    "ac": ("Béton armé", 80.0),
    "asbestos cement": ("Béton armé", 80.0),
    "amiante ciment": ("Béton armé", 80.0),
    "ductile iron": ("Fonte ductile", 100.0),
    "fonte": ("Fonte ductile", 100.0),
    "concrete": ("Béton armé", 80.0),
}

PIPE_ALIASES: Dict[str, Tuple[str, ...]] = {
    "label": ("label", "pipe", "conduite", "id"),
    "start": ("start node", "noeud debut", "debut"),
    "stop": ("stop node", "noeud fin", "fin"),
    "length_m": ("length m", "longueur m", "longueur"),
    "dn_mm": ("diameter mm", "diametre mm", "dn mm", "diameter"),
    "material": ("material", "materiau", "nature"),
    "flow_ls": ("flow l s", "debit l s", "flow"),
    "hg_start": ("hydraulic grade start m", "cote piezometrique debut m"),
    "hg_stop": ("hydraulic grade stop m", "cote piezometrique fin m"),
    "p_start": ("pressure start bars", "pression debut bars"),
    "p_stop": ("pressure stop bars", "pression fin bars"),
    "rough_mm": ("darcy weisbach e mm", "rugosite mm"),
}

POINT_ALIASES: Dict[str, Tuple[str, ...]] = {
    "id": ("id",),
    "label": ("label", "noeud", "node"),
    "x": ("x m",),
    "y": ("y m",),
    "elevation": ("elevation m", "cote m", "altitude m"),
    "hg": ("hydraulic grade m", "cote piezometrique m"),
    "pressure": ("pressure bars", "pression bars"),
}


@dataclass
class PipeEdge:
    label: str
    start: str
    stop: str
    length_m: float
    dn_mm: float
    material: str
    flow_ls: float
    hg_start: Optional[float] = None
    hg_stop: Optional[float] = None
    p_start: Optional[float] = None
    p_stop: Optional[float] = None
    rough_mm: Optional[float] = None


@dataclass
class NodeInfo:
    label: str
    elevation: Optional[float] = None
    hg: Optional[float] = None
    pressure: Optional[float] = None


@dataclass
class Branch:
    name: str
    edges: List[PipeEdge]
    flow_ls: float
    dn_mm: float
    material: str
    material_key: str
    ks: float


# ---------------------------------------------------------------------------
# Utilitaires
# ---------------------------------------------------------------------------


def _normalize(text: Any) -> str:
    value = unicodedata.normalize("NFKD", str(text or "")).encode("ascii", "ignore").decode()
    value = value.replace("\r", " ").replace("\n", " ").replace("/", " ")
    value = value.replace("_", " ").replace("-", " ").replace(".", " ")
    # WaterGems écrit les unités entre parenthèses : "Length (m)",
    # "Flow (L/s)", "Elevation (m)", etc. On les transforme en texte
    # continu pour les alias "length m", "flow l s", "elevation m".
    value = value.replace("(", " ").replace(")", " ").replace("[", " ").replace("]", " ")
    value = value.replace("'", " ").replace("’", " ").replace("`", " ")
    while "  " in value:
        value = value.replace("  ", " ")
    return value.strip().strip(":").strip().lower()


def _header_map(row: Tuple[Any, ...], aliases: Dict[str, Tuple[str, ...]]) -> Dict[str, int]:
    normalized = [_normalize(cell) for cell in row]
    used: set = set()
    mapping: Dict[str, int] = {}
    for key, names in aliases.items():
        for alias in names:
            if alias in normalized and normalized.index(alias) not in used:
                idx = normalized.index(alias)
                mapping[key] = idx
                used.add(idx)
                break
        if key in mapping:
            continue
        for alias in names:
            for idx, header in enumerate(normalized):
                if header and alias in header and idx not in used:
                    mapping[key] = idx
                    used.add(idx)
                    break
            if key in mapping:
                break
    return mapping


def _sheet_rows(sheet: Any, max_row: Optional[int] = None) -> List[Tuple[Any, ...]]:
    kwargs = {"values_only": True}
    if max_row is not None:
        kwargs["max_row"] = max_row
    return list(sheet.iter_rows(**kwargs))


def _get(row: Tuple[Any, ...], mapping: Dict[str, int], key: str) -> Any:
    idx = mapping.get(key)
    return row[idx] if idx is not None and idx < len(row) else None


def _material_info(material: str) -> Tuple[str, float]:
    text = _normalize(material)
    for alias, (key, ks) in MATERIAL_MAP.items():
        if alias in text:
            return key, ks
    return "PRV (Polyester Renforcé Verre)", 104.0


def _flow_mode(edges: List[PipeEdge]) -> float:
    weighted: Counter = Counter()
    for edge in edges:
        if edge.flow_ls > 0:
            weighted[round(edge.flow_ls, 2)] += max(edge.length_m, 1.0)
    return weighted.most_common(1)[0][0] if weighted else 0.0


def _dominant(edges: List[PipeEdge], attribute: str) -> Any:
    weighted: Counter = Counter()
    for edge in edges:
        value = getattr(edge, attribute)
        if value not in (None, "", 0.0):
            weighted[value] += max(edge.length_m, 1.0)
    return weighted.most_common(1)[0][0] if weighted else None


# ---------------------------------------------------------------------------
# Lecture du classeur
# ---------------------------------------------------------------------------


def _find_pipe_sheet(workbook: openpyxl.Workbook) -> Tuple[Optional[Any], int, Dict[str, int]]:
    best = (None, 1, {}, 0)
    for sheet in workbook.worksheets:
        for row_idx, row in enumerate(_sheet_rows(sheet, max_row=8), 1):
            mapping = _header_map(row, PIPE_ALIASES)
            score = len(mapping)
            if all(k in mapping for k in ("start", "stop", "length_m", "dn_mm")):
                score += 10
            if score > best[3]:
                best = (sheet, row_idx, mapping, score)
    return best[0], best[1], best[2]


def _read_pipes(sheet: Any, header_row: int, mapping: Dict[str, int]) -> List[PipeEdge]:
    edges: List[PipeEdge] = []
    for row in _sheet_rows(sheet)[header_row:]:
        start = str(_get(row, mapping, "start") or "").strip()
        stop = str(_get(row, mapping, "stop") or "").strip()
        length = parse_float_safe(_get(row, mapping, "length_m"))
        # Les traversées / singularités peuvent être modélisées par des
        # conduites de longueur nulle (ex. C_87 dans le modèle M'rirt).
        # Elles ne comptent pas dans le linéaire mais assurent la continuité
        # du graphe : on ne rejette donc que les longueurs négatives.
        if not start or not stop or length is None or length < 0:
            continue
        dn = parse_float_safe(_get(row, mapping, "dn_mm")) or 0.0
        edges.append(
            PipeEdge(
                label=str(_get(row, mapping, "label") or ""),
                start=start,
                stop=stop,
                length_m=length,
                dn_mm=dn,
                material=str(_get(row, mapping, "material") or ""),
                flow_ls=parse_float_safe(_get(row, mapping, "flow_ls")) or 0.0,
                hg_start=parse_float_safe(_get(row, mapping, "hg_start")),
                hg_stop=parse_float_safe(_get(row, mapping, "hg_stop")),
                p_start=parse_float_safe(_get(row, mapping, "p_start")),
                p_stop=parse_float_safe(_get(row, mapping, "p_stop")),
                rough_mm=parse_float_safe(_get(row, mapping, "rough_mm")),
            )
        )
    if not edges:
        raise ValueError("Aucune conduite exploitable trouvée dans le classeur WaterGems.")
    return edges


def _read_nodes(workbook: openpyxl.Workbook) -> Dict[str, NodeInfo]:
    nodes: Dict[str, NodeInfo] = {}
    for sheet in workbook.worksheets:
        for row_idx, row in enumerate(_sheet_rows(sheet, max_row=10), 1):
            mapping = _header_map(row, POINT_ALIASES)
            if "label" not in mapping or "elevation" not in mapping:
                continue
            for data in _sheet_rows(sheet)[row_idx:]:
                label = str(_get(data, mapping, "label") or "").strip()
                if not label:
                    continue
                nodes[label] = NodeInfo(
                    label=label,
                    elevation=parse_float_safe(_get(data, mapping, "elevation")),
                    hg=parse_float_safe(_get(data, mapping, "hg")),
                    pressure=parse_float_safe(_get(data, mapping, "pressure")),
                )
            return nodes
    return nodes


# ---------------------------------------------------------------------------
# Reconstruction des branches
# ---------------------------------------------------------------------------


def _is_pump_node(label: str) -> bool:
    text = _normalize(label)
    return any(token in text for token in ("pmp", "pump", "pompe"))


def _split_nodes(edges: List[PipeEdge]) -> List[str]:
    """:return: nœuds de bifurcation, hors têtes de pompage (PMP-1, PMP-2...)."""
    out_degree: Counter = Counter(edge.start for edge in edges)
    candidates = [node for node, count in out_degree.items() if count > 1]
    network_splits = [
        node for node in candidates
        if not any(_is_pump_node(edge.stop) for edge in edges if edge.start == node)
    ]
    return network_splits or candidates


def _walk_branch(root: str, edges: List[PipeEdge], used: set) -> List[PipeEdge]:
    chain: List[PipeEdge] = []
    current = root
    while True:
        candidates = [
            edge for edge in edges
            if edge.start == current and id(edge) not in used
        ]
        if not candidates:
            break
        # En cas de sous-bifurcation, on suit le débit dominant.
        edge = max(candidates, key=lambda item: item.flow_ls)
        chain.append(edge)
        used.add(id(edge))
        current = edge.stop
    return chain


def _build_branches(edges: List[PipeEdge]) -> List[Branch]:
    splits = _split_nodes(edges)
    chains: List[List[PipeEdge]] = []

    if splits:
        # On retient la bifurcation la plus aval / la plus connectée : J-5.
        root = max(splits, key=lambda node: sum(
            1 for edge in edges if edge.start == node
        ))
        used: set = set()
        # Le tronc commun amont est ignoré : on ne marche que depuis la bifurcation.
        for edge in [e for e in edges if e.start == root]:
            if id(edge) in used:
                continue
            used.add(id(edge))
            chain = [edge]
            current = edge.stop
            while True:
                nxt = [e for e in edges if e.start == current and id(e) not in used]
                if not nxt:
                    break
                next_edge = max(nxt, key=lambda item: item.flow_ls)
                chain.append(next_edge)
                used.add(id(next_edge))
                current = next_edge.stop
            # P-12 / P-13 sont de courts raccords acier entre la bifurcation
            # et le début réel de chaque branche. Ils ne font pas partie du
            # linéaire à équiper et décaleraient les PM de 22 / 32 m.
            first_material = _normalize(chain[0].material)
            is_short_steel_connector = (
                "acier" in first_material or "steel" in first_material
            )
            if len(chain) > 1 and chain[0].length_m <= 100.0 and is_short_steel_connector:
                chain = chain[1:]
            chains.append(chain)
    else:
        # Repli : regroupement par matériau dominant.
        materials = Counter(edge.material for edge in edges if edge.material).most_common(2)
        for material, _ in materials:
            chains.append([e for e in edges if e.material == material])

    branches: List[Branch] = []
    for chain in chains:
        if not chain:
            continue
        flow = _flow_mode(chain)
        dn = _dominant(chain, "dn_mm") or 0.0
        material = str(_dominant(chain, "material") or "")
        material_key, ks = _material_info(material)
        label = _material_label(material)
        branches.append(
            Branch(
                name=f"Branche {label} — DN {dn:.2f} mm — {flow:.2f} l/s",
                edges=chain,
                flow_ls=flow,
                dn_mm=dn,
                material=material,
                material_key=material_key,
                ks=ks,
            )
        )
    return branches


def _material_label(material: str) -> str:
    text = _normalize(material)
    if "asbestos" in text or text.strip() == "ac" or "amiante" in text:
        return "AC existante"
    if "pvc" in text:
        return "PVC projetée"
    if "steel" in text or "acier" in text:
        return "Acier"
    return material or "inconnue"


def _node_chain(branch: Branch, nodes: Dict[str, NodeInfo], edges: List[PipeEdge]) -> List[Tuple[str, float, float, PipeEdge]]:
    """Retourne [(noeud, PM, cote, conduite associée), ...] dans le sens du flux."""
    node_edge: Dict[str, PipeEdge] = {}
    for edge in branch.edges:
        node_edge.setdefault(edge.start, edge)
        node_edge[edge.stop] = edge

    pm: Dict[str, float] = {}
    chain: List[Tuple[str, float, float, PipeEdge]] = []
    first = branch.edges[0]
    current = first.start
    pm[current] = 0.0

    for edge in branch.edges:
        if edge.start != current:
            continue
        pm[edge.stop] = pm[current] + edge.length_m
        info = nodes.get(edge.start, NodeInfo(edge.start))
        elevation = info.elevation
        if elevation is None and edge.hg_start is not None:
            elevation = edge.hg_start - (edge.p_start or 0.0) * 10.0
        if elevation is not None:
            chain.append((edge.start, pm[current], elevation, edge))
        current = edge.stop

    last_info = nodes.get(current, NodeInfo(current))
    last_elev = last_info.elevation
    if last_elev is None and branch.edges[-1].hg_stop is not None:
        last_elev = branch.edges[-1].hg_stop - (branch.edges[-1].p_stop or 0.0) * 10.0
    if last_elev is not None:
        chain.append((current, pm.get(current, 0.0), last_elev, branch.edges[-1]))

    # Déduplication (un nœud peut apparaître comme fin puis début).
    dedup: Dict[str, Tuple[str, float, float, PipeEdge]] = {}
    for item in chain:
        dedup.setdefault(item[0], item)
    ordered = sorted(dedup.values(), key=lambda item: item[1])

    # Les conduites de longueur nulle représentent le même point physique.
    # On conserve le premier nœud rencontré à chaque PM pour éviter des
    # extrema artificiels sur une traversée.
    collapsed: List[Tuple[str, float, float, PipeEdge]] = []
    for item in ordered:
        if collapsed and abs(item[1] - collapsed[-1][1]) < 1e-6:
            continue
        collapsed.append(item)
    return collapsed


def _extrema(
    chain: List[Tuple[str, float, float, PipeEdge]],
    prominence: float,
    spacing: float,
) -> Tuple[List[_PointGeometry], List[_PointGeometry]]:
    highs: List[_PointGeometry] = []
    lows: List[_PointGeometry] = []
    for idx in range(1, len(chain) - 1):
        prev_pm, _, z_prev, _ = chain[idx - 1]
        _, pm, z, edge = chain[idx]
        next_pm, _, z_next, _ = chain[idx + 1]
        if z >= z_prev and z >= z_next and z - min(z_prev, z_next) >= prominence:
            highs.append(_PointGeometry(pm, z, edge.dn_mm / 1000.0, edge.material, "point haut WaterGems"))
        elif z <= z_prev and z <= z_next and max(z_prev, z_next) - z >= prominence:
            lows.append(_PointGeometry(pm, z, edge.dn_mm / 1000.0, edge.material, "point bas WaterGems"))

    def spaced(points: List[_PointGeometry]) -> List[_PointGeometry]:
        kept: List[_PointGeometry] = []
        for point in sorted(points, key=lambda p: p.pm):
            if not kept or point.pm - kept[-1].pm >= spacing:
                kept.append(point)
        return kept

    return spaced(highs), spaced(lows)


def _make_project(
    branch: Branch,
    chain: List[Tuple[str, float, float, PipeEdge]],
    highs: List[_PointGeometry],
    lows: List[_PointGeometry],
    source_name: str,
    nodes: Optional[Dict[str, NodeInfo]] = None,
) -> HydraulicProject:
    material_key, ks = _material_info(branch.material)
    ratio = float(PIPE_MATERIALS[material_key]["default_thickness_ratio"])
    dn_main = branch.dn_mm / 1000.0 if branch.dn_mm > 0 else 0.2
    total_length = sum(edge.length_m for edge in branch.edges)

    _link_neighbours(highs, lows)

    identity = ProjectIdentity(reference_dossier=source_name)
    project = HydraulicProject(
        name=branch.name,
        description=(
            f"Importé depuis {source_name} — Q branche {branch.flow_ls:.2f} l/s, "
            f"linéaire {total_length:,.0f} m, {len(branch.edges)} conduites. "
            "Points hauts/bas déduits des cotes WaterGems."
        ),
        identity=identity,
        dn_main_conduite_m=dn_main,
        pipe_material=material_key,
        pipe_thickness_m=max(0.004, ratio * dn_main),
        ks_strickler=ks,
        v_filling_ms=0.5,
        delta_p_admiss_mce=3.0,
        q_nominal_water_m3s=branch.flow_ls / 1000.0,
        target_drain_time_hours=2.0,
        drain_discharge_k=0.70,
    )
    nodes = nodes or {}
    profile_points: List[ProfilePoint] = []
    for label, pm, elevation, edge in chain:
        info = nodes.get(label)
        piezo = info.hg if info and info.hg is not None else edge.hg_start
        profile_points.append(
            ProfilePoint(
                pm=pm,
                z_terrain=elevation,
                z_pipe=elevation,
                dn_m=(edge.dn_mm or branch.dn_mm) / 1000.0,
                material=edge.material,
                piezo_m=piezo,
                source="watergems",
            )
        )
    project.profile_points = profile_points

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
        for idx, point in enumerate(highs, 1)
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
        for idx, point in enumerate(lows, 1)
    ]
    project.calculate_all()
    ensure_pressure_envelopes(project)
    return project


# ---------------------------------------------------------------------------
# API publique
# ---------------------------------------------------------------------------


def import_watergems_xlsx(
    filepath: str,
    min_prominence_m: float = DEFAULT_MIN_PROMINENCE_M,
    min_spacing_m: float = DEFAULT_MIN_SPACING_M,
) -> List[HydraulicProject]:
    """
    Lit un classeur de résultats WaterGems et renvoie un projet MK-St_Venant
    par branche détectée, chacun déjà recalculé.
    """
    workbook = openpyxl.load_workbook(filepath, data_only=True, read_only=True)
    try:
        sheet, header_row, mapping = _find_pipe_sheet(workbook)
        if sheet is None:
            raise ValueError("Feuille de conduites WaterGems introuvable.")
        edges = _read_pipes(sheet, header_row, mapping)
        nodes = _read_nodes(workbook)
        branches = _build_branches(edges)
        if not branches:
            raise ValueError("Aucune branche n'a pu être reconstituée depuis le réseau WaterGems.")

        projects: List[HydraulicProject] = []
        for branch in branches:
            chain = _node_chain(branch, nodes, edges)
            highs, lows = _extrema(chain, min_prominence_m, min_spacing_m)
            projects.append(
                _make_project(
                    branch, chain, highs, lows, os_basename(filepath), nodes
                )
            )
        return projects
    finally:
        workbook.close()


def watergems_summary(projects: List[HydraulicProject]) -> str:
    """Récapitulatif destiné aux messages de l'interface."""
    lines = []
    for project in projects:
        q_air = sum(v.q_air_max_m3s for v in project.air_valves)
        q_drain = sum(d.q_moyen_m3s for d in project.drains)
        lines.append(
            f"• {project.name}\n"
            f"    Q eau {project.q_nominal_water_m3s * 1000:.2f} l/s | "
            f"{len(project.air_valves)} ventouses (Qair {q_air:.3f} m³/s) | "
            f"{len(project.drains)} vidanges (Qmoy {q_drain:.4f} m³/s)"
        )
    return "\n".join(lines)
