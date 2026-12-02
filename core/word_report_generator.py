"""
Générateur de rapport technique et d'expertise au format Word (.docx).
Génère un document d'ingénierie complet et professionnel avec justifications,
tableaux récapitulatifs, diagnostics détaillés et graphiques insérés.
Toujours robuste : génère le rapport même en présence d'anomalies de calcul avec trace d'audit.
"""

import os
from typing import Optional, Dict, Any
import docx
from docx.shared import Inches, Pt, RGBColor
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.enum.table import WD_TABLE_ALIGNMENT, WD_ALIGN_VERTICAL
from docx.oxml import OxmlElement, parse_xml
from docx.oxml.ns import nsdecls, qn

from core.project_data import HydraulicProject
from core.catalogues_ceai_snh import CATALOG_CONFIG_LABELS, DEFAULT_AIR_CATALOG_CONFIG


# Couleurs corporate
COLOR_NAVY = RGBColor(0x1F, 0x49, 0x7D)
COLOR_TEAL = RGBColor(0x00, 0x80, 0x80)
COLOR_DARK = RGBColor(0x2F, 0x35, 0x42)
COLOR_RED = RGBColor(0xC0, 0x00, 0x00)
COLOR_GREEN = RGBColor(0x00, 0x80, 0x00)


def set_cell_background(cell, hex_color: str):
    """Applique une couleur d'arrière-plan hexadécimale à une cellule de tableau Word."""
    shading_xml = f'<w:shd {nsdecls("w")} w:fill="{hex_color}"/>'
    cell._tc.get_or_add_tcPr().append(parse_xml(shading_xml))


def set_cell_margins(cell, top=100, bottom=100, left=150, right=150):
    """Définit les marges internes d'une cellule."""
    tcPr = cell._tc.get_or_add_tcPr()
    tcMar = OxmlElement('w:tcMar')
    for m, val in [('w:top', top), ('w:bottom', bottom), ('w:left', left), ('w:right', right)]:
        node = OxmlElement(m)
        node.set(qn('w:w'), str(val))
        node.set(qn('w:type'), 'dxa')
        tcMar.append(node)
    tcPr.append(tcMar)


def _add_key_value_table(doc, rows, headers=("Information", "Valeur")):
    """Ajoute un tableau à deux colonnes (libellé / valeur) stylé."""
    table = doc.add_table(rows=len(rows) + 1, cols=2)
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    table.autofit = False

    for c_idx, title in enumerate(headers):
        cell = table.rows[0].cells[c_idx]
        cell.text = str(title)
        set_cell_background(cell, "1F497D")
        set_cell_margins(cell, 80, 80, 100, 100)
        run = cell.paragraphs[0].runs[0]
        run.font.name = "Segoe UI"
        run.font.bold = True
        run.font.size = Pt(9.5)
        run.font.color.rgb = RGBColor(255, 255, 255)

    for r_idx, (key, value) in enumerate(rows, 1):
        c_key, c_val = table.rows[r_idx].cells
        for c_idx, (cell, text) in enumerate(((c_key, key), (c_val, value))):
            cell.text = str(text)
            set_cell_margins(cell, 70, 70, 100, 100)
            set_cell_background(cell, "F2F5F8" if r_idx % 2 == 1 else "FFFFFF")
            run = cell.paragraphs[0].runs[0]
            run.font.name = "Segoe UI"
            run.font.size = Pt(9)
            if c_idx == 0:
                run.font.bold = True
                run.font.color.rgb = COLOR_NAVY
    return table


def _localisation(identity) -> str:
    """Recompose le lieu du projet à partir des champs renseignés."""
    return ", ".join(
        part for part in (
            getattr(identity, "lieu", ""), getattr(identity, "commune", ""),
            getattr(identity, "province", ""), getattr(identity, "pays", ""),
        ) if str(part or "").strip()
    )


def _default_preamble(project) -> str:
    identity = project.identity
    mo = identity.maitre_ouvrage or "le Maître d'Ouvrage"
    bet = identity.bureau_etudes or "le Bureau d'Études Techniques (BET)"
    lieu = _localisation(identity) or "du site du projet"
    return (
        f"Le présent rapport d'expertise technique et hydraulique est établi à la demande de {mo}, "
        f"avec l'assistance de {bet}, dans le cadre du projet « {project.name} » sis à {lieu}. "
        "Il a pour objet la vérification, le dimensionnement et l'audit des organes de sécurité "
        "de l'adduction (ventouses aux points hauts et ouvrages de vidange aux points bas), "
        "sur la base des règles de l'art, des lois de la mécanique des fluides compressibles "
        "et des hypothèses explicitées dans le présent document."
    )


def _default_introduction(project) -> str:
    identity = project.identity
    lieu = _localisation(identity)
    complement = f" Il est implanté à {lieu}." if lieu else ""
    return (
        "La présente étude hydraulique a pour objet le contrôle, la vérification et le dimensionnement optimal "
        "des ouvrages de vidange des points bas et des ventouses d'aération/purge des points hauts pour l'adduction "
        f"« {project.name} ».{complement} "
        f"Le tracé est équipé d'une conduite principale en {project.pipe_material} de diamètre nominal "
        f"DN {int(project.dn_main_conduite_m * 1000)} mm (épaisseur {project.pipe_thickness_m * 1000:.1f} mm), "
        f"transitant un débit d'eau nominal de {project.q_nominal_water_m3s} m³/s. "
        "L'analyse distingue trois fonctions : le dégazage continu sous pression de service, "
        "l'évacuation de l'air lors du remplissage et l'admission d'air en cas de casse franche."
    )


def _add_pressure_table(doc, project) -> None:
    """Tableau de synthèse des pressions aux points clés du profil."""
    from core.profile_analysis import key_profile_points

    points = key_profile_points(project, max_points=28)
    if not points:
        return

    def equipment_at(point) -> str:
        for valve in project.air_valves:
            if abs(valve.pm - point.pm) <= 1.0:
                return f"Ventouse PM {valve.pm:.0f}"
        for drain in project.drains:
            if abs(drain.pm - point.pm) <= 1.0:
                return f"Vidange DN {drain.dn_retained_mm} mm"
        return "—"

    headers = [
        "PM (m)", "Cote fil d'eau (m)", "Cote piézo (m)",
        "P min avant (mCE)", "P max avant (mCE)",
        "P min après (mCE)", "P max après (mCE)", "Organe",
    ]
    table = doc.add_table(rows=len(points) + 1, cols=len(headers))
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    table.autofit = False

    for c_idx, title in enumerate(headers):
        cell = table.rows[0].cells[c_idx]
        cell.text = title
        set_cell_background(cell, "1F497D")
        set_cell_margins(cell, 60, 60, 60, 60)
        run = cell.paragraphs[0].runs[0]
        run.font.name = "Segoe UI"
        run.font.bold = True
        run.font.size = Pt(7.5)
        run.font.color.rgb = RGBColor(255, 255, 255)

    def fmt(value) -> str:
        return f"{float(value):.1f}" if value is not None else "—"

    admissible = abs(float(project.delta_p_admiss_mce or 3.0))

    for r_idx, point in enumerate(points, 1):
        row = table.rows[r_idx]
        values = [
            f"{point.pm:.0f}",
            fmt(point.z_pipe if point.z_pipe is not None else point.z_terrain),
            fmt(point.piezo_m),
            fmt(point.pressure_min_before_mce),
            fmt(point.pressure_max_before_mce),
            fmt(point.pressure_min_after_mce),
            fmt(point.pressure_max_after_mce),
            equipment_at(point),
        ]
        for c_idx, value in enumerate(values):
            cell = row.cells[c_idx]
            cell.text = str(value)
            set_cell_margins(cell, 40, 40, 50, 50)
            set_cell_background(cell, "F2F5F8" if r_idx % 2 == 1 else "FFFFFF")
            paragraph = cell.paragraphs[0]
            run = paragraph.runs[0]
            run.font.name = "Segoe UI"
            run.font.size = Pt(7.5)
            if c_idx < 7:
                paragraph.alignment = WD_ALIGN_PARAGRAPH.RIGHT
            z_pipe = point.z_pipe if point.z_pipe is not None else point.z_terrain
            p_steady = (
                float(point.piezo_m) - float(z_pipe)
                if point.piezo_m is not None and z_pipe is not None
                else None
            )
            if p_steady is not None:
                if (
                    c_idx == 3
                    and point.pressure_min_before_mce is not None
                    and point.pressure_min_before_mce < p_steady - admissible - 0.05
                ):
                    run.font.color.rgb = COLOR_RED
                    run.font.bold = True
                if (
                    c_idx == 4
                    and point.pressure_max_before_mce is not None
                    and point.pressure_max_before_mce > p_steady + admissible + 0.05
                ):
                    run.font.color.rgb = COLOR_RED
                    run.font.bold = True
            if c_idx in (5, 6):
                run.font.color.rgb = COLOR_GREEN

    doc.add_paragraph().paragraph_format.space_after = Pt(8)

    alerts = []
    for point in points:
        z_pipe = point.z_pipe if point.z_pipe is not None else point.z_terrain
        if point.piezo_m is not None and z_pipe is not None:
            p_steady = float(point.piezo_m) - float(z_pipe)
            if p_steady < -admissible:
                alerts.append((point.pm, p_steady))
    if alerts:
        worst_pm, worst_pressure = min(alerts, key=lambda item: item[1])
        p_alert = doc.add_paragraph(
            f"⚠ Alerte : la ligne piézométrique importée passe sous le fil d'eau en "
            f"{len(alerts)} point(s), avec un minimum de {worst_pressure:.1f} mCE au PM "
            f"{worst_pm:.0f}. Les ventouses ne peuvent pas corriger une dépression "
            "permanente : il faut vérifier la charge amont, le tracé ou les pertes de "
            "charge du modèle HydraRegime/WaterGems."
        )
        p_alert.style.font.name = "Segoe UI"
        p_alert.style.font.size = Pt(9)
        p_alert.runs[0].font.color.rgb = COLOR_RED
        p_alert.runs[0].font.bold = True


def generate_word_report(
    project: HydraulicProject,
    output_docx_path: str,
    include_charts: bool = True,
    chart_dir: Optional[str] = None
) -> str:
    """
    Génère un rapport Word officiel (.docx) complet et justifié.
    Garantit la génération de rapports même en cas d'erreur ou données incomplètes.
    """
    project.calculate_all()
    stats = project.get_summary_stats()

    doc = docx.Document()

    # Configuration des marges
    for section in doc.sections:
        section.top_margin = Inches(0.8)
        section.bottom_margin = Inches(0.8)
        section.left_margin = Inches(0.8)
        section.right_margin = Inches(0.8)

    # 1. TITRE PRINCIPAL ET EN-TÊTE
    p_title = doc.add_paragraph()
    p_title.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run_title = p_title.add_run("RAPPORT D'EXPERTISE TECHNIQUE ET HYDRAULIQUE")
    run_title.font.name = "Segoe UI"
    run_title.font.size = Pt(20)
    run_title.font.bold = True
    run_title.font.color.rgb = COLOR_NAVY

    p_sub = doc.add_paragraph()
    p_sub.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run_sub = p_sub.add_run(f"DIMENSIONNEMENT ET AUDIT DES ORGANES DE SÉCURITÉ : VENTOUSES ET VIDANGES\n{project.name.upper()}")
    run_sub.font.name = "Segoe UI"
    run_sub.font.size = Pt(13)
    run_sub.font.bold = True
    run_sub.font.color.rgb = COLOR_TEAL

    p_meta = doc.add_paragraph()
    p_meta.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run_meta = p_meta.add_run(f"Document conforme aux lois d'écoulement compressible (Saint-Venant), d'Allievi et de Strickler-Bernoulli\nApplication MK-St_Venant v1.2.4")
    run_meta.font.name = "Segoe UI"
    run_meta.font.size = Pt(9.5)
    run_meta.font.italic = True
    run_meta.font.color.rgb = RGBColor(120, 120, 120)

    doc.add_paragraph().paragraph_format.space_after = Pt(10)

    # 1. IDENTITÉ DU PROJET, PRÉAMBULE ET INTRODUCTION
    h_identity = doc.add_heading("1. Identification du Projet, Préambule et Introduction", level=1)
    h_identity.style.font.color.rgb = COLOR_NAVY

    identity = getattr(project, "identity", None)
    if identity is None:
        from core.project_data import ProjectIdentity
        identity = ProjectIdentity()

    id_rows = [
        ("Intitulé du projet", project.name),
        ("Objet / Description", project.description),
        ("Maître d'Ouvrage (MO)", identity.maitre_ouvrage or "—"),
        ("Maître d'Œuvre", identity.maitre_oeuvre or "—"),
        ("Bureau d'Études Techniques (BET)", identity.bureau_etudes or "—"),
        ("Lieu", _localisation(identity) or "—"),
        ("N° de marché / lot", identity.numero_marche or "—"),
        ("Année", identity.annee or "—"),
        ("Responsable du projet", identity.responsable_projet or "—"),
        ("Date de l'étude", identity.date_etude or "—"),
        ("Référence dossier", identity.reference_dossier or "—"),
    ]
    _add_key_value_table(doc, id_rows, headers=("Identification", "Renseignement"))
    doc.add_paragraph().paragraph_format.space_after = Pt(6)

    h_pre = doc.add_heading("1.1 Préambule", level=2)
    h_pre.style.font.color.rgb = COLOR_TEAL
    p_pre = doc.add_paragraph(identity.preamble.strip() if identity.preamble.strip() else _default_preamble(project))
    p_pre.style.font.name = "Segoe UI"
    p_pre.style.font.size = Pt(10)
    p_pre.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY

    h_intro = doc.add_heading("1.2 Introduction", level=2)
    h_intro.style.font.color.rgb = COLOR_TEAL
    p_intro = doc.add_paragraph(
        identity.introduction.strip() if identity.introduction.strip() else _default_introduction(project)
    )
    p_intro.style.font.name = "Segoe UI"
    p_intro.style.font.size = Pt(10)
    p_intro.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY

    # 2. SYNTHÈSE DES PARAMÈTRES ET DU PROJET
    h1 = doc.add_heading("2. Synthèse du Projet et Hypothèses Générales", level=1)
    h1.style.font.color.rgb = COLOR_NAVY

    doc.add_paragraph(
        "Les hypothèses et paramètres retenus pour les calculs sont synthétisés dans le tableau ci-dessous."
    ).style.font.name = "Segoe UI"

    # Tableau des hypothèses
    catalog_label = CATALOG_CONFIG_LABELS.get(
        getattr(project, "air_catalog_config", DEFAULT_AIR_CATALOG_CONFIG),
        str(getattr(project, "air_catalog_config", DEFAULT_AIR_CATALOG_CONFIG)),
    )

    params_rows = [
        ("Paramètre Hydraulique", "Valeur Retenue", "Justification & Référence Normative"),
        ("Base catalogue organes d'air", catalog_label, "Catalogue sélectionné pour le dimensionnement (CEAI/SNH, PAM/SNH ou MCP — tableau Excel)"),
        ("Diamètre Conduite Principale", f"DN {int(project.dn_main_conduite_m*1000)} mm", "Profil en long de l'adduction"),
        ("Matériau & Coefficient Strickler", f"{project.pipe_material} (Ks = {project.ks_strickler})", "Pertes de charge linéaires régulières"),
        ("Célérité d'Allievi calculée", f"a = {stats['wave_speed_allievi_ms']} m/s", "Formule exacte avec compressibilité de l'eau (2.07 GPa)"),
        ("Vitesse de remplissage limite", f"V = {project.v_filling_ms} m/s", "Règle de l'art pour éviter coups de bélier d'air"),
        ("Dépression admissible maximale", f"ΔP = {project.delta_p_admiss_mce} mCE", "Seuil de non-écrasement des tuyaux PRV"),
        ("Temps objectif de vidange des points bas", f"t = {project.target_drain_time_hours} heures", "Délai contractuel de maintenance d'exploitation")
    ]

    tbl_params = doc.add_table(rows=len(params_rows), cols=3)
    tbl_params.alignment = WD_TABLE_ALIGNMENT.CENTER
    tbl_params.autofit = False

    for r_idx, row_data in enumerate(params_rows):
        row = tbl_params.rows[r_idx]
        for c_idx, val in enumerate(row_data):
            cell = row.cells[c_idx]
            cell.text = str(val)
            set_cell_margins(cell, 80, 80, 100, 100)
            p = cell.paragraphs[0]
            p.runs[0].font.name = "Segoe UI"
            if r_idx == 0:
                set_cell_background(cell, "1F497D")
                p.runs[0].font.bold = True
                p.runs[0].font.color.rgb = RGBColor(255, 255, 255)
                p.runs[0].font.size = Pt(9.5)
            else:
                set_cell_background(cell, "F2F5F8" if r_idx % 2 == 1 else "FFFFFF")
                p.runs[0].font.size = Pt(9)
                if c_idx == 0:
                    p.runs[0].font.bold = True

    doc.add_paragraph().paragraph_format.space_after = Pt(12)

    # 3. PRINCIPES ET FORMULES HYDRAULIQUES APPLIQUÉES
    h2 = doc.add_heading("3. Principes et Formules Hydrauliques Appliquées", level=1)
    h2.style.font.color.rgb = COLOR_NAVY

    doc.add_paragraph(
        "Les calculs sont réalisés selon les formulations hydrauliques et thermodynamiques "
        "suivantes, appliquées aux paramètres du projet en cours :"
    ).style.font.name = "Segoe UI"

    dn_mm = int(project.dn_main_conduite_m * 1000)
    import math
    q_fill_m3h = (
        project.v_filling_ms * (math.pi * (project.dn_main_conduite_m ** 2) / 4.0) * 3600.0
        if project.dn_main_conduite_m > 0
        else 0.0
    )

    audit_points = [
        ("Vidange des points bas :",
         f"Temps objectif t = {project.target_drain_time_hours:g} h. Le diamètre théorique est obtenu par "
         "continuité et écoulement par orifice : d = √(4·V / (π·K·√(2·g·hmoy)·t))·1000. "
         "La hauteur motrice est la hauteur moyenne pondérée des deux branches "
         "hmoy = [Lam·(Ham/2) + Lav·(Hav/2)] / (Lam + Lav). Le temps réel est recalculé selon le DN retenu."),

        ("Célérité des ondes d'Allievi :",
         f"Célérité calculée : a = {stats['wave_speed_allievi_ms']} m/s "
         f"(DN {dn_mm} mm, {project.pipe_material}, e = {project.pipe_thickness_m*1000:.1f} mm). "
         "Formule : a = 1 / √[ ρ · (1/Keau + D/(E·e)) ] avec Keau = 2,07 GPa."),

        ("Échappement d'air (Saint-Venant) :",
         "Écoulement compressible subsonique / sonique à travers orifice, transition à "
         "P_critique = 19,55 mCE abs. "
         "Subsonique : Q = 499·Cd·s·(P1/P2)^0,714·√(1 - (P1/P2)^0,286) ; "
         "Sonique : Q = 129·Cd·s."),

        ("Admission d'air en casse franche (Strickler-Bernoulli) :",
         f"Dépression admissible ΔP = {project.delta_p_admiss_mce:g} mCE. "
         "Hauteur motrice H = max(0 ; Z_ventouse - ΔP - Z_vidange). "
         "Le débit gravitationnel (débit d'air requis) est calculé avec pertes de charge de Strickler "
         "et pertes singulières sur chaque branche amont/aval ; le Qair requis est le maximum des deux branches."),

        ("Remplissage de la conduite :",
         f"À V = {project.v_filling_ms:g} m/s sur DN {dn_mm} mm, le débit d'air refoulé est d'environ "
         f"{q_fill_m3h:,.0f} m³/h. ".replace(",", " ") +
         "Les équipements sont dimensionnés selon la base catalogue sélectionnée "
         f"({catalog_label}) pour couvrir les besoins d'admission en casse franche (et les critères associés).")
    ]

    for title_run, text_run in audit_points:
        p = doc.add_paragraph()
        p.paragraph_format.left_indent = Inches(0.2)
        r1 = p.add_run(f"• {title_run} ")
        r1.font.name = "Segoe UI"
        r1.font.bold = True
        r1.font.size = Pt(9.5)
        r1.font.color.rgb = COLOR_DARK

        r2 = p.add_run(text_run)
        r2.font.name = "Segoe UI"
        r2.font.size = Pt(9)

    doc.add_paragraph().paragraph_format.space_after = Pt(12)

    # 4. TABLEAU DES VENTOUSES (POINTS HAUTS)
    h3 = doc.add_heading("4. Dimensionnement et Vérification des Points Hauts (Ventouses)", level=1)
    h3.style.font.color.rgb = COLOR_NAVY

    doc.add_paragraph(
        f"L'analyse porte sur les {stats['total_air_valves']} points hauts de l'adduction. "
        f"Chaque équipement est dimensionné pour satisfaire simultanément aux 3 fonctions : "
        f"(1) Purge des micro-bulles sous pression de service, (2) Évacuation d'air grand débit au remplissage, "
        f"et (3) Admission d'air d'urgence lors d'une casse franche."
    ).style.font.name = "Segoe UI"

    tbl_valves = doc.add_table(rows=len(project.air_valves) + 1, cols=7)
    tbl_valves.alignment = WD_TABLE_ALIGNMENT.CENTER
    tbl_valves.autofit = False

    valves_headers = [
        "PM (m)", "DN (m)", "Qair Amont (m³/s)", "Qair Aval (m³/s)",
        "Qair Max Requis (m³/s)", "Équipement Recommandé", "Q Admis (m³/s)"
    ]

    for c_idx, h in enumerate(valves_headers):
        cell = tbl_valves.rows[0].cells[c_idx]
        cell.text = h
        set_cell_background(cell, "1F497D")
        set_cell_margins(cell, 80, 80, 80, 80)
        p = cell.paragraphs[0]
        p.runs[0].font.name = "Segoe UI"
        p.runs[0].font.bold = True
        p.runs[0].font.color.rgb = RGBColor(255, 255, 255)
        p.runs[0].font.size = Pt(8.5)

    for r_idx, v in enumerate(project.air_valves, 1):
        row = tbl_valves.rows[r_idx]
        vals = [
            f"{v.pm:,.2f}", f"{v.dn_conduite_m:.1f}",
            f"{v.q_air_amont_m3s:.2f}", f"{v.q_air_aval_m3s:.2f}",
            f"{v.q_air_max_m3s:.2f}", v.recommended_equipment, f"{v.q_admis_m3s:.2f}"
        ]
        for c_idx, val in enumerate(vals):
            cell = row.cells[c_idx]
            cell.text = str(val)
            set_cell_margins(cell, 60, 60, 80, 80)
            set_cell_background(cell, "F2F5F8" if r_idx % 2 == 1 else "FFFFFF")
            p = cell.paragraphs[0]
            p.runs[0].font.name = "Segoe UI"
            p.runs[0].font.size = Pt(8.5)
            if c_idx in [0, 1, 2, 3, 4, 6]:
                p.alignment = WD_ALIGN_PARAGRAPH.RIGHT
            if c_idx == 4:
                p.runs[0].font.bold = True

    doc.add_paragraph().paragraph_format.space_after = Pt(12)

    # 5. TABLEAU DES VIDANGES (POINTS BAS)
    h4 = doc.add_heading("5. Dimensionnement et Vérification des Points Bas (Vidanges)", level=1)
    h4.style.font.color.rgb = COLOR_NAVY

    doc.add_paragraph(
        f"L'analyse porte sur les {stats['total_drains']} points bas de l'adduction. "
        f"Le tableau ci-dessous indique les diamètres théoriques pour vidanger en "
        f"{project.target_drain_time_hours:g} heure(s), les DN normalisés recommandés, "
        f"le DN retenu et le temps réel de vidange correspondant :"
    ).style.font.name = "Segoe UI"

    tbl_drains = doc.add_table(rows=len(project.drains) + 1, cols=8)
    tbl_drains.alignment = WD_TABLE_ALIGNMENT.CENTER
    tbl_drains.autofit = False

    drains_headers = [
        "PM (m)", "DN Conduite (m)", "L Totale (m)", "hmoy (m)",
        "Q moyen (m³/s)",
        f"d exact t={project.target_drain_time_hours:g}h (mm)",
        "DN Recommandé (mm)", "Temps avec DN retenu"
    ]

    for c_idx, h in enumerate(drains_headers):
        cell = tbl_drains.rows[0].cells[c_idx]
        cell.text = h
        set_cell_background(cell, "008080")
        set_cell_margins(cell, 80, 80, 80, 80)
        p = cell.paragraphs[0]
        p.runs[0].font.name = "Segoe UI"
        p.runs[0].font.bold = True
        p.runs[0].font.color.rgb = RGBColor(255, 255, 255)
        p.runs[0].font.size = Pt(8.5)

    for r_idx, d in enumerate(project.drains, 1):
        row = tbl_drains.rows[r_idx]
        vals = [
            f"{d.pm:,.2f}", f"{d.dn_conduite_m:.1f}", f"{d.l_total_m:,.2f}",
            f"{d.h_moy_m:.2f}", f"{d.q_moyen_m3s:.4f}", f"{d.d_exact_mm:.1f}",
            f"DN {d.dn_recommended_mm}",
            f"{d.t_real_str} ({'Conforme' if d.is_compliant else f'Alerte > {project.target_drain_time_hours:g}h'})"
        ]
        for c_idx, val in enumerate(vals):
            cell = row.cells[c_idx]
            cell.text = str(val)
            set_cell_margins(cell, 60, 60, 80, 80)
            set_cell_background(cell, "F2F5F8" if r_idx % 2 == 1 else "FFFFFF")
            p = cell.paragraphs[0]
            p.runs[0].font.name = "Segoe UI"
            p.runs[0].font.size = Pt(8.5)
            if c_idx in [0, 1, 2, 3, 4]:
                p.alignment = WD_ALIGN_PARAGRAPH.RIGHT
            if c_idx == 6:
                if not d.is_compliant:
                    set_cell_background(cell, "FCE4D6")
                    p.runs[0].font.color.rgb = COLOR_RED
                    p.runs[0].font.bold = True
                else:
                    p.runs[0].font.color.rgb = COLOR_GREEN

    doc.add_paragraph().paragraph_format.space_after = Pt(15)

    # 6. INSERTION DES GRAPHIQUES SI DISPONIBLES
    if include_charts:
        h5 = doc.add_heading("6. Profils et Analyses Graphiques", level=1)
        h5.style.font.color.rgb = COLOR_NAVY

        # Génération temporaire des graphiques si nécessaire
        import tempfile
        from core.chart_generator import (
            plot_longitudinal_profile,
            plot_pressure_profiles,
            plot_air_valves_comparison,
            plot_drain_times_comparison,
        )
        from core.profile_analysis import pressure_summary

        target_dir = chart_dir if chart_dir and os.path.exists(chart_dir) else tempfile.gettempdir()

        # 6.1 Profil en long, ligne piézométrique et pressions avant/après
        h61 = doc.add_heading(
            "6.1 Profil en long, ligne piézométrique et pressions avant/après implantation",
            level=2,
        )
        h61.style.font.color.rgb = COLOR_TEAL
        p61 = doc.add_paragraph(
            "Le profil ci-dessous superpose le terrain naturel, le fil d'eau de la conduite et la ligne "
            "piézométrique issue du calcul en régime permanent. Le panneau inférieur compare les "
            "enveloppes de pression minimale et maximale avant et après implantation des ventouses et "
            "vidanges. L'enveloppe avant implantation est estimée par la formule d'Allievi "
            "ΔH = a·V/g à partir de la célérité calculée et de la vitesse de remplissage retenue. "
            "Après implantation, la dépression est bornée par la dépression admissible des ventouses "
            f"(ΔP = {project.delta_p_admiss_mce:g} mCE) ; à défaut de simulation transitoire complète, "
            "la surpression résiduelle est plafonnée par hypothèse au même seuil autour de la pression "
            "permanente. L'enveloppe « après » traduit donc l'effet attendu des organes de protection, "
            "et non un résultat de calcul transitoire. Les deux enveloppes constituent une estimation "
            "d'avant-projet."
        )
        p61.style.font.name = "Segoe UI"
        p61.style.font.size = Pt(10)
        p61.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY

        if project.profile_points:
            p_prof_press = os.path.join(target_dir, "profil_pressions_avant_apres.png")
            try:
                plot_pressure_profiles(project, p_prof_press)
                doc.add_paragraph(
                    "Figure 1 : Profil en long, ligne piézométrique et enveloppes de pression "
                    "avant / après implantation"
                ).style.font.name = "Segoe UI"
                doc.add_picture(p_prof_press, width=Inches(6.8))
                _add_pressure_table(doc, project)
                summary = pressure_summary(project)
                if summary:
                    alert_txt = ""
                    if summary.get("points_below_admissible"):
                        alert_txt = (
                            f" {summary['points_below_admissible']} point(s) présentent une "
                            f"pression permanente inférieure à −{summary['admissible_mce']:.1f} mCE : "
                            "les organes ne peuvent pas compenser cette dépression structurelle."
                        )
                    p_synth = doc.add_paragraph(
                        f"Synthèse des pressions (mCE) : pression permanente de "
                        f"{summary['steady_min_mce']:.1f} à {summary['steady_max_mce']:.1f} mCE ; "
                        f"avant implantation, de {summary['min_before_mce']:.1f} à "
                        f"{summary['max_before_mce']:.1f} mCE ; après implantation, de "
                        f"{summary['min_after_mce']:.1f} à {summary['max_after_mce']:.1f} mCE. "
                        f"Onde d'Allievi estimée : ΔH ≈ {summary['surge_mce']:.1f} mCE "
                        f"(a = {summary['wave_speed_ms']:.1f} m/s, "
                        f"V = {project.v_filling_ms:g} m/s).{alert_txt}"
                    )
                    p_synth.style.font.name = "Segoe UI"
                    p_synth.style.font.size = Pt(9.5)
                    p_synth.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
            except Exception as e:
                doc.add_paragraph(f"[Profil de pressions non inséré : {e}]")
        else:
            doc.add_paragraph(
                "Aucun profil piézométrique n'est disponible pour ce projet. Importez un classeur "
                "HydraRegime ou WaterGems contenant les cotes piézométriques pour activer cette figure."
            ).style.font.name = "Segoe UI"

        p_prof = os.path.join(target_dir, "profil_long.png")
        p_valves = os.path.join(target_dir, "debits_air.png")
        p_drains = os.path.join(target_dir, "temps_vidange.png")

        try:
            plot_longitudinal_profile(project, p_prof)
            doc.add_paragraph("Figure 2 : Profil en long hydraulique et localisation des organes").style.font.name = "Segoe UI"
            doc.add_picture(p_prof, width=Inches(6.8))
        except Exception as e:
            doc.add_paragraph(f"[Graphique profil non inséré : {e}]")

        try:
            plot_air_valves_comparison(project, p_valves)
            doc.add_paragraph("Figure 3 : Comparaison Débits d'air requis vs Débits équipés admis").style.font.name = "Segoe UI"
            doc.add_picture(p_valves, width=Inches(6.5))
        except Exception as e:
            doc.add_paragraph(f"[Graphique ventouses non inséré : {e}]")

        try:
            plot_drain_times_comparison(project, p_drains)
            doc.add_paragraph("Figure 4 : Temps réels de vidange des points bas vs objectif").style.font.name = "Segoe UI"
            doc.add_picture(p_drains, width=Inches(6.5))
        except Exception as e:
            doc.add_paragraph(f"[Graphique vidanges non inséré : {e}]")

    # 7. CONCLUSIONS ET RECOMMANDATIONS D'EXPLOITATION
    h6 = doc.add_heading("7. Recommandations et Prescriptions Techniques", level=1)
    h6.style.font.color.rgb = COLOR_NAVY

    recomms: list[str] = []

    # Vidanges non conformes -> recommandations dynamiques
    drains_nc = [d for d in project.drains if not d.is_compliant]
    if drains_nc:
        details = ", ".join(
            f"PM {d.pm:,.2f} (DN retenu {d.dn_retained_mm} mm → DN recommandé {d.dn_recommended_mm} mm, t réel {d.t_real_str})"
            for d in drains_nc
        )
        recomms.append(
            f"Vidanges à adapter pour respecter l'objectif de {project.target_drain_time_hours:g} h : {details}."
        )
    else:
        recomms.append(
            f"Vidanges : l'ensemble des points bas vérifiés respecte l'objectif de vidange de {project.target_drain_time_hours:g} h "
            "avec les DN retenus."
        )

    # Ventouses non conformes -> recommandations dynamiques
    valves_nc = [v for v in project.air_valves if not v.is_compliant]
    if valves_nc:
        details_v = ", ".join(
            f"PM {v.pm:,.2f} (Qmax {v.q_air_max_m3s:.2f} m³/s, équipé/recommandé : {v.recommended_equipment}, admis {v.q_admis_m3s:.2f} m³/s)"
            for v in valves_nc
        )
        recomms.append(
            f"Points hauts à compléter ou à ajuster : {details_v}. Vérifier la couverture admission (casse franche) "
            "et, selon la base catalogue, la capacité d'évacuation au remplissage."
        )
    else:
        recomms.append(
            "Points hauts : les équipements recommandés couvrent les débits d'air requis selon la base catalogue sélectionnée "
            "(admission en casse franche et critères associés)."
        )

    # Recommandations générales
    recomms.extend([
        "Appliquer la base catalogue d'organes d'air sélectionnée dans le projet et conserver la traçabilité "
        f"des capacités ({catalog_label}) dans les notes de calcul et bordereaux.",
        "Prévoir, selon les équipements retenus, les dispositifs de limitation des chocs de refermeture (anti-bélier / amortissement) "
        "et vérifier les conditions d'exploitation (vitesse de remplissage, isolement, accès maintenance).",
        "Valider les cotes, longueurs de tronçons et raccordements topologiques (amont/aval) avant exécution, "
        "car ils conditionnent directement les débits d'air et les temps de vidange."
    ])

    for rec in recomms:
        p = doc.add_paragraph()
        p.paragraph_format.left_indent = Inches(0.2)
        r = p.add_run(f"✔ {rec}")
        r.font.name = "Segoe UI"
        r.font.size = Pt(9.5)

    doc.save(output_docx_path)
    return output_docx_path
