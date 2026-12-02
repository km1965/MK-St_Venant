"""Analyse du profil en long : ligne piézométrique et pressions avant/après.

Les imports HydraRegime et WaterGems fournissent une ligne piézométrique de
régime permanent. Pour un rapport d'expertise, on complète cette ligne par deux
enveloppes de pression :

* **avant implantation** : pression permanente ± onde d'Allievi estimée à
  partir de la vitesse de remplissage ``V`` et de la célérité ``a``
  (``ΔH = a·V/g``) ;
* **après implantation** : enveloppe bornée par la dépression admissible des
  ventouses (``ΔP_admissible``) et, par hypothèse, par le même seuil en
  surpression autour de la pression permanente. Cela représente l'effet attendu
  des organes de protection, faute de simulation transitoire complète.

Il s'agit d'une enveloppe d'avant-projet, pas d'une simulation transitoire
fine : les hypothèses sont explicitées dans le rapport Word.
"""

from __future__ import annotations

from typing import Dict, List, Optional

from core.catalog import PIPE_MATERIALS
from core.hydraulic_models import G, calculate_allievi_wave_speed
from core.project_data import HydraulicProject, ProfilePoint


def _wave_speed(project: HydraulicProject) -> float:
    """Célérité d'Allievi du projet, ou 0 si les dimensions sont invalides."""
    material = PIPE_MATERIALS.get(
        project.pipe_material, PIPE_MATERIALS["PRV (Polyester Renforcé Verre)"]
    )
    try:
        return float(
            calculate_allievi_wave_speed(
                d_inner_m=project.dn_main_conduite_m,
                thickness_m=project.pipe_thickness_m,
                e_young_pa=material["E_Pa"],
            )
        )
    except (ValueError, KeyError, TypeError):
        return 0.0


def steady_pressure_mce(point: ProfilePoint) -> Optional[float]:
    """Pression permanente au point (mCE), déduite de la cote piézométrique."""
    z_pipe = point.z_pipe if point.z_pipe is not None else point.z_terrain
    if point.piezo_m is None or z_pipe is None:
        return None
    return float(point.piezo_m) - float(z_pipe)


def ensure_pressure_envelopes(
    project: HydraulicProject,
    delta_v_ms: Optional[float] = None,
    max_surge_mce: float = 60.0,
) -> HydraulicProject:
    """Complète les enveloppes min/max avant et après implantation.

    Les champs déjà renseignés (par un import futur ou une saisie manuelle) ne
    sont pas écrasés. Les pressions sont en mCE.
    """
    if not project.profile_points:
        return project

    wave_speed = _wave_speed(project)
    velocity = float(delta_v_ms if delta_v_ms is not None else project.v_filling_ms)
    delta_h = wave_speed * max(0.0, velocity) / G if wave_speed > 0 else 0.0
    delta_h = max(0.0, min(delta_h, max_surge_mce))

    admissible = abs(float(project.delta_p_admiss_mce or 3.0))

    for point in project.profile_points:
        p_steady = steady_pressure_mce(point)
        if p_steady is None:
            # Repli : si un importeur a déjà fourni une enveloppe, on garde son
            # milieu comme pression permanente.
            if (
                point.pressure_min_before_mce is not None
                and point.pressure_max_before_mce is not None
            ):
                p_steady = (
                    float(point.pressure_min_before_mce)
                    + float(point.pressure_max_before_mce)
                ) / 2.0
            else:
                continue

        if point.pressure_min_before_mce is None:
            point.pressure_min_before_mce = p_steady - delta_h
        if point.pressure_max_before_mce is None:
            point.pressure_max_before_mce = p_steady + delta_h

        # Les organes ne créent pas de pression : ils limitent l'écart
        # transitoire autour de la pression permanente. On borne donc
        # l'enveloppe à [P_steady - ΔP ; P_steady + ΔP], sans jamais
        # inverser le minimum et le maximum.
        point.pressure_min_after_mce = max(
            p_steady - admissible, float(point.pressure_min_before_mce)
        )
        point.pressure_max_after_mce = min(
            p_steady + admissible, float(point.pressure_max_before_mce)
        )

    return project


def pressure_summary(project: HydraulicProject) -> Dict[str, float]:
    """Indicateurs globaux des enveloppes de pression (mCE)."""
    ensure_pressure_envelopes(project)
    valid = [
        p
        for p in project.profile_points
        if p.pressure_min_before_mce is not None
        and p.pressure_max_before_mce is not None
        and p.pressure_min_after_mce is not None
        and p.pressure_max_after_mce is not None
    ]
    if not valid:
        return {}

    wave_speed = _wave_speed(project)
    delta_h = wave_speed * max(0.0, project.v_filling_ms) / G if wave_speed > 0 else 0.0
    steady_values = [steady_pressure_mce(p) for p in valid]
    steady_values = [v for v in steady_values if v is not None]
    admissible = abs(float(project.delta_p_admiss_mce or 3.0))
    return {
        "wave_speed_ms": round(wave_speed, 1),
        "surge_mce": round(delta_h, 2),
        "steady_min_mce": round(min(steady_values), 2) if steady_values else 0.0,
        "steady_max_mce": round(max(steady_values), 2) if steady_values else 0.0,
        "min_before_mce": round(min(p.pressure_min_before_mce for p in valid), 2),
        "max_before_mce": round(max(p.pressure_max_before_mce for p in valid), 2),
        "min_after_mce": round(min(p.pressure_min_after_mce for p in valid), 2),
        "max_after_mce": round(max(p.pressure_max_after_mce for p in valid), 2),
        "points_below_admissible": sum(
            1 for value in steady_values if value < -admissible
        ),
        "admissible_mce": round(admissible, 2),
    }


def key_profile_points(
    project: HydraulicProject, max_points: int = 30
) -> List[ProfilePoint]:
    """Sélectionne les points à publier dans le tableau du rapport.

    On privilégie les ventouses, les vidanges et les extrêmes de pression, puis
    on échantillonne le profil si nécessaire pour garder un tableau lisible.
    """
    points = sorted(project.profile_points, key=lambda p: p.pm)
    if not points:
        return []

    ensure_pressure_envelopes(project)
    selected: Dict[float, ProfilePoint] = {}

    def add(point: ProfilePoint) -> None:
        selected[round(point.pm, 2)] = point

    for equipment in list(project.air_valves) + list(project.drains):
        nearest = min(points, key=lambda p: abs(p.pm - equipment.pm))
        if abs(nearest.pm - equipment.pm) <= 1.0:
            add(nearest)

    valid = [
        p
        for p in points
        if p.pressure_min_after_mce is not None
        and p.pressure_max_after_mce is not None
    ]
    if valid:
        add(min(valid, key=lambda p: p.pressure_min_after_mce))
        add(max(valid, key=lambda p: p.pressure_max_after_mce))

    if len(selected) < 5:
        step = max(1, len(points) // max_points)
        for point in points[::step]:
            add(point)

    ordered = sorted(selected.values(), key=lambda p: p.pm)
    if len(ordered) > max_points:
        # Échantillonnage régulier en conservant le premier et le dernier point.
        last = len(ordered) - 1
        indices = {
            round(i * last / (max_points - 1)) for i in range(max_points)
        }
        ordered = [ordered[i] for i in sorted(indices)]
    return ordered
