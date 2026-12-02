"""
Fenêtre Principale de l'application MK-St_Venant (CustomTkinter).
Gère la barre latérale de navigation, le menu, l'état global du projet,
la persistance (sauvegarde/ouverture) et les thèmes d'affichage.
"""

import copy
import os
import tkinter as tk
from tkinter import filedialog, messagebox

import customtkinter as ctk

from core.project_data import HydraulicProject
from core.sample_data import load_br3_lot8_project
from core.import_router import detect_xlsx_kind, import_xlsx_auto, require_xlsx_kind
from core.regime_permanent_bridge import import_regime_permanent_xlsx, import_summary
from core.watergems_bridge import import_watergems_xlsx, watergems_summary

from ui.dashboard_view import DashboardView
from ui.air_valves_view import AirValvesView
from ui.drains_view import DrainsView
from ui.simulator_view import SimulatorView
from ui.profile_view import ProfileView
from ui.catalog_view import CatalogView
from ui.project_info_view import ProjectInfoView
from ui.report_view import ReportView
from ui.about_view import AboutView


PROJECT_FILETYPES = [
    ("Projet MK-St_Venant", "*.mkst.json"),
    ("Fichier JSON", "*.json"),
    ("Tous les fichiers", "*.*"),
]

# Champs copiés lors d’un import ou d’un changement de branche.
PROJECT_ATTRIBUTES = (
    "name", "description", "identity", "dn_main_conduite_m", "pipe_material",
    "pipe_thickness_m", "ks_strickler", "v_filling_ms", "delta_p_admiss_mce",
    "q_nominal_water_m3s", "target_drain_time_hours", "drain_discharge_k",
    "air_catalog_config", "air_valves", "drains", "profile_points",
)


class MainApplication(ctk.CTk):
    def __init__(self):
        super().__init__()

        # État projet / persistance
        self.current_project_path: str | None = None
        self.is_dirty: bool = False

        # Style CustomTkinter
        ctk.set_appearance_mode("Dark")  # "Dark" ou "Light"
        ctk.set_default_color_theme("blue")

        # Configuration de la fenêtre principale
        self.geometry("1300x820")
        self.minsize(1050, 680)

        # Initialisation avec les données vérifiées du Lot 8 (non enregistré)
        self.project: HydraulicProject = load_br3_lot8_project()

        # Projets importés depuis un réseau multi-branches (WaterGems).
        # Le sélecteur permet de passer d'une branche à l'autre sans perdre
        # les modifications éventuelles apportées à la branche courante.
        self.branch_projects: list[HydraulicProject] = []
        self.active_branch_index: int = 0

        # Layout principal (Barre latérale à gauche, Contenu dynamique à droite)
        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(0, weight=1)

        self._build_menu()
        self._build_sidebar()
        self._build_views()

        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self._bind_shortcuts()

        # Affichage par défaut : Tableau de bord
        self._select_view("dashboard")
        self._on_project_updated(is_dirty=False)

    def _build_menu(self):
        menubar = tk.Menu(self)

        # Fichier
        file_menu = tk.Menu(menubar, tearoff=0)
        file_menu.add_command(label="Nouveau projet", command=self._new_project, accelerator="Ctrl+N")
        file_menu.add_command(label="Ouvrir un projet...", command=self._open_project, accelerator="Ctrl+O")
        file_menu.add_separator()
        file_menu.add_command(label="Enregistrer", command=self._save_project, accelerator="Ctrl+S")
        file_menu.add_command(label="Enregistrer sous...", command=self._save_project_as, accelerator="Ctrl+Shift+S")
        file_menu.add_separator()
        file_menu.add_command(label="Importer depuis Excel...", command=self._import_excel_from_menu, accelerator="Ctrl+I")
        file_menu.add_command(
            label="Importer résultats Régime Permanent (.xlsx)...",
            command=self._import_regime_permanent_from_menu,
        )
        file_menu.add_command(
            label="Importer résultats WaterGems — branches multiples (.xlsx)...",
            command=self._import_watergems_from_menu,
        )
        file_menu.add_separator()
        file_menu.add_command(label="Quitter", command=self._on_close, accelerator="Ctrl+Q")
        menubar.add_cascade(label="Fichier", menu=file_menu)

        # Affichage
        view_menu = tk.Menu(menubar, tearoff=0)
        view_menu.add_command(label="Tableau de bord", command=lambda: self._select_view("dashboard"))
        view_menu.add_command(label="Points hauts (ventouses)", command=lambda: self._select_view("air_valves"))
        view_menu.add_command(label="Points bas (vidanges)", command=lambda: self._select_view("drains"))
        view_menu.add_command(label="Profil & graphiques", command=lambda: self._select_view("profile"))
        view_menu.add_command(label="Données du projet", command=lambda: self._select_view("project_info"))
        view_menu.add_separator()
        theme_menu = tk.Menu(view_menu, tearoff=0)
        theme_menu.add_command(label="Sombre", command=lambda: self._change_appearance_mode("Dark"))
        theme_menu.add_command(label="Clair", command=lambda: self._change_appearance_mode("Light"))
        theme_menu.add_command(label="Système", command=lambda: self._change_appearance_mode("System"))
        view_menu.add_cascade(label="Thème", menu=theme_menu)
        menubar.add_cascade(label="Affichage", menu=view_menu)

        # Aide
        help_menu = tk.Menu(menubar, tearoff=0)
        help_menu.add_command(label="Guide utilisateur", command=lambda: self._select_view("about"))
        help_menu.add_command(label="À propos de MK-St_Venant", command=self._show_about_dialog)
        menubar.add_cascade(label="Aide", menu=help_menu)

        self.config(menu=menubar)

    def _bind_shortcuts(self):
        self.bind_all("<Control-n>", lambda e: self._new_project())
        self.bind_all("<Control-o>", lambda e: self._open_project())
        self.bind_all("<Control-s>", lambda e: self._save_project())
        self.bind_all("<Control-S>", lambda e: self._save_project_as())
        self.bind_all("<Control-Shift-s>", lambda e: self._save_project_as())
        self.bind_all("<Control-Shift-S>", lambda e: self._save_project_as())
        self.bind_all("<Control-i>", lambda e: self._import_excel_from_menu())
        self.bind_all("<Control-q>", lambda e: self._on_close())

    def _build_sidebar(self):
        self.sidebar_frame = ctk.CTkFrame(self, width=240, corner_radius=0)
        self.sidebar_frame.grid(row=0, column=0, sticky="nsew")
        self.sidebar_frame.grid_rowconfigure(13, weight=1)

        # Logo / Titre
        app_title = ctk.CTkLabel(
            self.sidebar_frame,
            text="💧 MK-St_Venant",
            font=ctk.CTkFont(size=20, weight="bold"),
            text_color="#00A8FF",
        )
        app_title.grid(row=0, column=0, padx=20, pady=(20, 5), sticky="w")

        app_sub = ctk.CTkLabel(
            self.sidebar_frame,
            text="Adductions & Sécurité Hydraulique",
            font=ctk.CTkFont(size=11),
            text_color=("gray60", "gray50"),
        )
        app_sub.grid(row=1, column=0, padx=20, pady=(0, 14), sticky="w")

        # Sélecteur de branche (rempli lors d'un import WaterGems multi-branches)
        branch_box = ctk.CTkFrame(self.sidebar_frame, fg_color=("gray95", "#1E272E"), corner_radius=8)
        branch_box.grid(row=2, column=0, padx=12, pady=(0, 8), sticky="ew")
        ctk.CTkLabel(
            branch_box,
            text="Branche active :",
            font=ctk.CTkFont(size=10),
            text_color=("gray40", "gray70"),
        ).pack(anchor="w", padx=10, pady=(6, 0))
        self.branch_combo = ctk.CTkOptionMenu(
            branch_box,
            values=["Projet courant"],
            command=self._on_branch_selected,
            height=26,
            font=ctk.CTkFont(size=10),
        )
        self.branch_combo.set("Projet courant")
        self.branch_combo.pack(fill="x", padx=8, pady=(2, 8))

        # Accès directs aux deux imports spécialisés, visibles sur la fenêtre
        # principale sans passer par l'onglet Imports / Exports.
        import_box = ctk.CTkFrame(
            self.sidebar_frame, fg_color=("gray90", "#24313F"), corner_radius=8
        )
        import_box.grid(row=3, column=0, padx=12, pady=(0, 8), sticky="ew")
        ctk.CTkLabel(
            import_box,
            text="Imports dédiés :",
            font=ctk.CTkFont(size=10),
            text_color=("gray40", "gray70"),
        ).pack(anchor="w", padx=10, pady=(6, 0))

        btn_rp = ctk.CTkButton(
            import_box,
            text="🔗 Régime Permanent V01",
            height=28,
            fg_color="#00A884",
            hover_color="#008D70",
            font=ctk.CTkFont(size=11, weight="bold"),
            command=self._import_regime_permanent_from_menu,
        )
        btn_rp.pack(fill="x", padx=8, pady=(3, 3))

        btn_wg = ctk.CTkButton(
            import_box,
            text="🌐 WaterGems (branches)",
            height=28,
            fg_color="#6C5CE7",
            hover_color="#5946C4",
            font=ctk.CTkFont(size=11, weight="bold"),
            command=self._import_watergems_from_menu,
        )
        btn_wg.pack(fill="x", padx=8, pady=(0, 8))

        # Boutons de navigation
        self.nav_buttons = {}

        nav_items = [
            ("dashboard", "📊 Tableau de Bord", 4),
            ("air_valves", "🌬️ Points Hauts (Ventouses)", 5),
            ("drains", "💧 Points Bas (Vidanges)", 6),
            ("simulator", "⚡ Simulateur Unitaire", 7),
            ("profile", "📈 Profil & Graphiques", 8),
            ("project_info", "📋 Données du Projet", 9),
            ("catalog", "📚 Catalogue Équipements", 10),
            ("reports", "📥 Imports / 📤 Exports", 11),
            ("about", "ℹ️ À propos & Aide", 12),
        ]

        for key, text, r in nav_items:
            btn = ctk.CTkButton(
                self.sidebar_frame,
                text=text,
                height=38,
                corner_radius=8,
                font=ctk.CTkFont(size=12, weight="bold"),
                anchor="w",
                fg_color="transparent",
                text_color=("gray10", "gray90"),
                hover_color=("gray85", "#2C3E50"),
                command=lambda k=key: self._select_view(k),
            )
            btn.grid(row=r, column=0, padx=12, pady=4, sticky="ew")
            self.nav_buttons[key] = btn

        # Bas de sidebar
        bottom_frame = ctk.CTkFrame(self.sidebar_frame, fg_color="transparent")
        bottom_frame.grid(row=13, column=0, padx=15, pady=(10, 20), sticky="ew")

        btn_save = ctk.CTkButton(
            bottom_frame,
            text="💾 Enregistrer le projet",
            height=32,
            fg_color="#00A8FF",
            hover_color="#0097E6",
            font=ctk.CTkFont(size=11, weight="bold"),
            command=self._save_project,
        )
        btn_save.pack(fill="x", pady=(0, 8))

        btn_reload = ctk.CTkButton(
            bottom_frame,
            text="🔄 Recharger Cas BR3_LOT 8",
            height=32,
            fg_color="#34495E",
            hover_color="#2C3E50",
            font=ctk.CTkFont(size=11),
            command=self._reload_br3_lot8,
        )
        btn_reload.pack(fill="x", pady=(0, 15))

        # Sélecteur de mode d'apparence
        theme_lbl = ctk.CTkLabel(
            bottom_frame, text="Thème d'affichage :", font=ctk.CTkFont(size=11), text_color="gray60"
        )
        theme_lbl.pack(anchor="w", pady=(0, 2))

        self.theme_menu = ctk.CTkOptionMenu(
            bottom_frame,
            values=["Dark", "Light", "System"],
            command=self._change_appearance_mode,
            height=28,
        )
        self.theme_menu.pack(fill="x")
        self.theme_menu.set("Dark")

    def _build_views(self):
        """Instancie toutes les vues dans le conteneur principal."""
        self.container = ctk.CTkFrame(self, fg_color=("gray95", "#12181F"), corner_radius=0)
        self.container.grid(row=0, column=1, sticky="nsew")
        self.container.grid_rowconfigure(0, weight=1)
        self.container.grid_columnconfigure(0, weight=1)

        self.views = {
            "dashboard": DashboardView(self.container, self.project, self._on_project_updated),
            "air_valves": AirValvesView(self.container, self.project, self._on_project_updated),
            "drains": DrainsView(self.container, self.project, self._on_project_updated),
            "simulator": SimulatorView(self.container),
            "profile": ProfileView(self.container, self.project),
            "project_info": ProjectInfoView(self.container, self.project, self._on_project_updated),
            "catalog": CatalogView(self.container),
            "reports": ReportView(self.container, self.project, self._on_project_updated),
            "about": AboutView(self.container, self.project),
        }

        for view in self.views.values():
            view.grid(row=0, column=0, sticky="nsew")

    # ---------- Gestion d'état / titre ----------

    def _update_window_title(self):
        name = getattr(self.project, "name", "Projet")
        if self.current_project_path:
            path_display = self.current_project_path
        else:
            path_display = "Non enregistré"
        dirty_mark = " *" if self.is_dirty else ""
        self.title(f"MK-St_Venant — {name} [{path_display}]{dirty_mark}")

    def _mark_dirty(self, dirty: bool = True):
        self.is_dirty = bool(dirty)
        self._update_window_title()

    def _on_project_updated(self, is_dirty: bool = True):
        """Appelée dès qu'une modification intervient pour rafraîchir les vues dépendantes."""
        if is_dirty:
            self.is_dirty = True
        self._update_window_title()

        for key in ("dashboard", "air_valves", "drains", "profile", "project_info", "reports", "about"):
            view = self.views.get(key)
            if view and hasattr(view, "refresh"):
                try:
                    view.refresh()
                except Exception:
                    pass

    @staticmethod
    def _copy_project_data(source: HydraulicProject, target: HydraulicProject):
        """Copie les données d'un projet dans une autre instance, puis recalcule."""
        for attribute in PROJECT_ATTRIBUTES:
            value = getattr(source, attribute, None)
            if attribute in ("identity", "air_valves", "drains", "profile_points"):
                value = copy.deepcopy(value)
            setattr(target, attribute, value)
        target.calculate_all()

    def _replace_project(self, new_project: HydraulicProject):
        """Remplace les données du projet courant en conservant l'instance référencée par les vues."""
        self._copy_project_data(new_project, self.project)

    def _sync_branch_selector(self):
        labels = [project.name for project in self.branch_projects] or ["Projet courant"]
        if hasattr(self, "branch_combo"):
            self.branch_combo.configure(values=labels)
            self.branch_combo.set(labels[self.active_branch_index])

    def _reset_single_branch(self, project: HydraulicProject):
        """Réinitialise le sélecteur après un import ou une ouverture mono-projet."""
        self.branch_projects = [copy.deepcopy(project)]
        self.active_branch_index = 0
        self._sync_branch_selector()

    def _load_branch_projects(self, projects: list[HydraulicProject]):
        """Charge un réseau multi-branches et active la première branche."""
        if not projects:
            raise ValueError("Aucune branche n'a été importée.")
        self.branch_projects = [copy.deepcopy(project) for project in projects]
        self.active_branch_index = 0
        self._sync_branch_selector()
        self._replace_project(self.branch_projects[0])
        self.current_project_path = None

    def _capture_current_branch(self):
        """Enregistre les éventuelles modifications de la branche affichée."""
        if self.branch_projects:
            self._copy_project_data(self.project, self.branch_projects[self.active_branch_index])

    def _on_branch_selected(self, label: str):
        """Bascule d'une branche WaterGems à une autre sans perdre les éditions."""
        if not self.branch_projects:
            return
        matches = [
            index for index, project in enumerate(self.branch_projects)
            if project.name == label
        ]
        if not matches:
            return
        index = matches[0]
        if index == self.active_branch_index:
            return
        self._capture_current_branch()
        self.active_branch_index = index
        self._copy_project_data(self.branch_projects[index], self.project)
        self.current_project_path = None
        self._on_project_updated(is_dirty=True)

    # ---------- Navigation ----------

    def _select_view(self, view_key: str):
        """Active la vue demandée et met en surbrillance son bouton."""
        for k, btn in self.nav_buttons.items():
            if k == view_key:
                btn.configure(fg_color=("#1F497D", "#1E90FF"), text_color="#FFFFFF")
            else:
                btn.configure(fg_color="transparent", text_color=("gray10", "gray90"))

        target_view = self.views.get(view_key)
        if target_view:
            if hasattr(target_view, "refresh"):
                try:
                    target_view.refresh()
                except Exception:
                    pass
            target_view.tkraise()

    # ---------- Fichier / persistance ----------

    def _confirm_discard_or_save(self) -> bool:
        """Retourne True si l'action peut continuer (projet sauvegardé ou abandon des modifs accepté)."""
        if not self.is_dirty:
            return True
        choice = messagebox.askyesnocancel(
            "Modifications non enregistrées",
            "Le projet actuel contient des modifications non enregistrées.\n\n"
            "Voulez-vous les enregistrer avant de continuer ?",
            icon=messagebox.WARNING,
        )
        if choice is None:  # Annuler
            return False
        if choice is True:  # Oui -> enregistrer
            return self._save_project()
        return True  # Non -> continuer sans enregistrer

    def _new_project(self):
        if not self._confirm_discard_or_save():
            return
        new_proj = HydraulicProject(name="Nouveau projet", description="Projet vierge")
        new_proj.air_valves = []
        new_proj.drains = []
        self._replace_project(new_proj)
        self._reset_single_branch(new_proj)
        self.current_project_path = None
        self._select_view("dashboard")
        self._on_project_updated(is_dirty=False)

    def _open_project(self):
        if not self._confirm_discard_or_save():
            return
        fpath = filedialog.askopenfilename(
            title="Ouvrir un projet MK-St_Venant",
            filetypes=PROJECT_FILETYPES,
        )
        if not fpath:
            return
        try:
            loaded = HydraulicProject.load_from_file(fpath)
            self._replace_project(loaded)
            self._reset_single_branch(loaded)
            self.current_project_path = fpath
            self._select_view("dashboard")
            self._on_project_updated(is_dirty=False)
            messagebox.showinfo("Projet ouvert", f"Projet chargé avec succès :\n{fpath}")
        except Exception as e:
            messagebox.showerror("Erreur d'ouverture", f"Impossible d'ouvrir le projet :\n{e}")

    def _save_project(self) -> bool:
        if not self.current_project_path:
            return self._save_project_as()
        try:
            self.project.save_to_file(self.current_project_path)
            self._mark_dirty(False)
            messagebox.showinfo("Projet enregistré", f"Projet enregistré :\n{self.current_project_path}")
            return True
        except Exception as e:
            messagebox.showerror("Erreur d'enregistrement", f"Impossible d'enregistrer le projet :\n{e}")
            return False

    def _save_project_as(self) -> bool:
        initial = (self.project.name or "projet").replace(" ", "_")
        fpath = filedialog.asksaveasfilename(
            title="Enregistrer le projet sous",
            initialfile=f"{initial}.mkst.json",
            defaultextension=".mkst.json",
            filetypes=PROJECT_FILETYPES,
        )
        if not fpath:
            return False
        try:
            self.project.save_to_file(fpath)
            self.current_project_path = fpath
            self._mark_dirty(False)
            messagebox.showinfo("Projet enregistré", f"Projet enregistré :\n{fpath}")
            return True
        except Exception as e:
            messagebox.showerror("Erreur d'enregistrement", f"Impossible d'enregistrer le projet :\n{e}")
            return False

    def _import_excel_from_menu(self):
        """Import générique : détecte automatiquement le producteur du classeur."""
        if not self._confirm_discard_or_save():
            return
        fpath = filedialog.askopenfilename(
            title="Importer un fichier Excel (MK-St_Venant / HydraRegime / WaterGems)",
            filetypes=[("Fichiers Excel", "*.xlsx;*.xlsm"), ("Tous les fichiers", "*.*")],
        )
        if not fpath:
            return
        try:
            kind = detect_xlsx_kind(fpath)
            projects = import_xlsx_auto(fpath)
            if len(projects) == 1:
                self._replace_project(projects[0])
                self._reset_single_branch(projects[0])
            else:
                self._load_branch_projects(projects)
            self.current_project_path = None
            self._select_view("reports")
            self._on_project_updated(is_dirty=True)

            labels = {
                "mkst": "classeur MK-St_Venant",
                "regime_permanent": "HydraRegime / Régime Permanent V01",
                "watergems": "WaterGems",
            }
            details = "\n".join(
                f"• {project.name} : {len(project.air_valves)} points hauts, "
                f"{len(project.drains)} points bas"
                for project in projects
            )
            hint = (
                "Utilisez le sélecteur « Branche active » pour analyser chaque branche."
                if len(projects) > 1
                else "Pensez à enregistrer le projet (Fichier > Enregistrer)."
            )
            messagebox.showinfo(
                "Import réussi",
                f"Format détecté : {labels.get(kind, kind)}\n{details}\n\n{hint}",
            )
        except Exception as e:
            messagebox.showerror("Erreur d'importation", f"Impossible d'importer le fichier Excel :\n{e}")

    def _import_regime_permanent_from_menu(self):
        """Importe les résultats XLSX d'HydraRegime Pro (régime permanent)."""
        if not self._confirm_discard_or_save():
            return
        fpath = filedialog.askopenfilename(
            title="Importer un classeur HydraRegime (régime permanent)",
            filetypes=[("Fichiers Excel", "*.xlsx;*.xlsm"), ("Tous les fichiers", "*.*")],
        )
        if not fpath:
            return
        try:
            require_xlsx_kind(fpath, "regime_permanent")
            new_proj = import_regime_permanent_xlsx(fpath)
            self._replace_project(new_proj)
            self._reset_single_branch(new_proj)
            self.current_project_path = None
            self._select_view("reports")
            self._on_project_updated(is_dirty=True)
            messagebox.showinfo(
                "Import Régime Permanent réussi",
                "Les résultats hydrauliques ont été convertis en points hauts/bas "
                "et les débits équivalents ont été recalculés.\n\n"
                f"{import_summary(self.project)}\n\n"
                "Pensez à enregistrer le projet (Fichier > Enregistrer).",
            )
        except Exception as e:
            messagebox.showerror(
                "Erreur d'importation",
                f"Impossible d'importer le classeur Régime Permanent :\n{e}",
            )

    def _import_watergems_from_menu(self):
        """Importe un tableau de résultats WaterGems contenant plusieurs branches."""
        if not self._confirm_discard_or_save():
            return
        fpath = filedialog.askopenfilename(
            title="Importer un classeur WaterGems (réseau multi-branches)",
            filetypes=[("Fichiers Excel", "*.xlsx;*.xlsm"), ("Tous les fichiers", "*.*")],
        )
        if not fpath:
            return
        try:
            require_xlsx_kind(fpath, "watergems")
            projects = import_watergems_xlsx(fpath)
            self._load_branch_projects(projects)
            self._select_view("reports")
            self._on_project_updated(is_dirty=True)
            messagebox.showinfo(
                "Import WaterGems réussi",
                f"{len(projects)} branche(s) détectée(s). Utilisez le sélecteur "
                "« Branche active » dans la barre latérale pour analyser chaque branche.\n\n"
                f"{watergems_summary(self.branch_projects)}\n\n"
                "Pensez à enregistrer chaque branche séparément si vous voulez la conserver.",
            )
        except Exception as e:
            messagebox.showerror(
                "Erreur d'importation",
                f"Impossible d'importer le classeur WaterGems :\n{e}",
            )

    # ---------- Actions diverses ----------

    def _reload_br3_lot8(self):
        if not self._confirm_discard_or_save():
            return
        confirm = messagebox.askyesno(
            "Réinitialisation",
            "Voulez-vous recharger le jeu de données de référence du projet Adduction BR3_LOT 8 ?",
        )
        if not confirm:
            return
        reloaded = load_br3_lot8_project()
        self._replace_project(reloaded)
        self._reset_single_branch(reloaded)
        self.current_project_path = None
        self._select_view("dashboard")
        self._on_project_updated(is_dirty=False)
        messagebox.showinfo("Projet rechargé", "Le cas de référence BR3_LOT 8 a été rechargé avec succès.")

    def _change_appearance_mode(self, new_mode: str):
        ctk.set_appearance_mode(new_mode)
        if hasattr(self, "theme_menu"):
            try:
                self.theme_menu.set(new_mode)
            except Exception:
                pass

    def _show_about_dialog(self):
        from ui.about_view import APP_NAME, APP_VERSION

        messagebox.showinfo(
            f"À propos de {APP_NAME}",
            f"{APP_NAME}\nVersion {APP_VERSION}\n\n"
            "Outil d'ingénierie hydraulique pour le dimensionnement et la vérification "
            "des ventouses (points hauts) et vidanges (points bas).\n\n"
            "Utilisez Fichier > Enregistrer pour conserver vos imports et calculs dans un fichier projet (.mkst.json).",
        )

    def _on_close(self):
        if not self._confirm_discard_or_save():
            return
        self.destroy()
