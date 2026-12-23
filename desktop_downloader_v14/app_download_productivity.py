"""Premium download productivity settings UI."""
from __future__ import annotations

import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from pathlib import Path

import download_productivity


class DownloadProductivityMixin:
    def open_download_productivity_window(self) -> None:
        from license_manager import has_premium_feature

        if not has_premium_feature(self.history, "download_productivity"):
            messagebox.showerror(
                "Premium license required",
                "Download productivity tools require the download_productivity license feature.",
                parent=self.root,
            )
            return

        window = tk.Toplevel(self.root)
        window.title(self._t("Download productivity"))
        window.geometry("760x620")
        window.transient(self.root)
        notebook = ttk.Notebook(window)
        notebook.pack(fill="both", expand=True, padx=12, pady=12)

        presets = download_productivity.load_destination_presets(self.history)
        preset_tab = ttk.Frame(notebook, padding=10)
        notebook.add(preset_tab, text=self._t("Destination presets"))
        preset_tab.columnconfigure(1, weight=1)
        preset_name = tk.StringVar()
        preset_destination = tk.StringVar(value=self.destination.get())
        preset_provider = tk.StringVar(value="Local folder")
        preset_folder = tk.StringVar()

        for row, (label, variable) in enumerate((
            ("Preset name", preset_name),
            ("Local destination", preset_destination),
            ("Cloud provider", preset_provider),
            ("Cloud folder", preset_folder),
        )):
            ttk.Label(preset_tab, text=self._t(label)).grid(row=row, column=0, sticky="w", pady=4)
            ttk.Entry(preset_tab, textvariable=variable).grid(row=row, column=1, sticky="ew", padx=(8, 0), pady=4)
        preset_provider_box = ttk.Combobox(
            preset_tab,
            textvariable=preset_provider,
            values=["Local folder", "Amazon S3", "Google Drive", "Dropbox"],
            state="readonly",
        )
        preset_provider_box.grid(row=2, column=1, sticky="ew", padx=(8, 0), pady=4)

        preset_list = tk.Listbox(preset_tab, height=10)
        preset_list.grid(row=5, column=0, columnspan=2, sticky="nsew", pady=(8, 0))
        preset_tab.rowconfigure(5, weight=1)

        def reload_presets() -> None:
            preset_list.delete(0, "end")
            for preset in presets:
                preset_list.insert(
                    "end",
                    f"{preset.name}: {preset.destination} | {preset.cloud_provider}",
                )

        def choose_destination() -> None:
            selected = filedialog.askdirectory(initialdir=preset_destination.get())
            if selected:
                preset_destination.set(selected)

        ttk.Button(preset_tab, text=self._t("Choose folder"), command=choose_destination).grid(
            row=4, column=0, sticky="w", pady=8,
        )

        def save_preset() -> None:
            name = preset_name.get().strip()
            if not name:
                messagebox.showerror("Destination preset", "Enter a preset name.", parent=window)
                return
            preset = download_productivity.DestinationPreset(
                name=name,
                destination=preset_destination.get().strip(),
                cloud_provider=preset_provider.get(),
                cloud_folder=preset_folder.get().strip(),
                mode=getattr(self.mode, "get", lambda: "Video")(),
            )
            presets[:] = [item for item in presets if item.name.casefold() != name.casefold()] + [preset]
            download_productivity.save_destination_presets(self.history, presets)
            reload_presets()

        def apply_preset() -> None:
            choice = preset_list.curselection()
            if not choice:
                return
            preset = presets[choice[0]]
            if preset.destination:
                self.destination.set(preset.destination)
            if hasattr(self, "cloud_provider"):
                self.cloud_provider.set(preset.cloud_provider)
            if hasattr(self, "cloud_folder"):
                self.cloud_folder.set(preset.cloud_folder)
            window.destroy()

        controls = ttk.Frame(preset_tab)
        controls.grid(row=4, column=1, sticky="e", pady=8)
        ttk.Button(controls, text=self._t("Save"), command=save_preset).pack(side="left", padx=4)
        ttk.Button(controls, text=self._t("Apply"), command=apply_preset, style="Accent.TButton").pack(side="left")
        reload_presets()

        organization = download_productivity.load_organization_rules(self.history)
        organization_tab = ttk.Frame(notebook, padding=10)
        notebook.add(organization_tab, text=self._t("Organization rules"))
        organization_tab.columnconfigure(1, weight=1)
        rule_name = tk.StringVar()
        rule_match = tk.StringVar()
        rule_destination = tk.StringVar(value=self.destination.get())
        rule_template = tk.StringVar(value="{mode}")
        for row, (label, variable) in enumerate((
            ("Rule name", rule_name),
            ("Match text", rule_match),
            ("Base destination", rule_destination),
            ("Folder template", rule_template),
        )):
            ttk.Label(organization_tab, text=self._t(label)).grid(row=row, column=0, sticky="w", pady=4)
            ttk.Entry(organization_tab, textvariable=variable).grid(row=row, column=1, sticky="ew", padx=(8, 0), pady=4)

        def choose_rule_destination() -> None:
            selected = filedialog.askdirectory(initialdir=rule_destination.get())
            if selected:
                rule_destination.set(selected)

        ttk.Button(
            organization_tab,
            text=self._t("Choose base folder"),
            command=choose_rule_destination,
        ).grid(row=4, column=0, sticky="w", pady=8)
        rule_list = tk.Listbox(organization_tab, height=12)
        rule_list.grid(row=5, column=0, columnspan=2, sticky="nsew", pady=(8, 0))
        organization_tab.rowconfigure(5, weight=1)

        def reload_rules() -> None:
            rule_list.delete(0, "end")
            for rule in organization:
                rule_list.insert("end", f"{rule.name}: {rule.match} -> {rule.folder_template}")

        def save_rule() -> None:
            name = rule_name.get().strip()
            match = rule_match.get().strip()
            if not name or not match:
                messagebox.showerror("Organization rule", "Enter a rule name and match text.", parent=window)
                return
            rule = download_productivity.OrganizationRule(
                name=name,
                match=match,
                destination=rule_destination.get().strip(),
                folder_template=rule_template.get().strip() or "{mode}",
            )
            organization[:] = [item for item in organization if item.name.casefold() != name.casefold()] + [rule]
            download_productivity.save_organization_rules(self.history, organization)
            reload_rules()

        ttk.Button(
            organization_tab,
            text=self._t("Save rule"),
            command=save_rule,
            style="Accent.TButton",
        ).grid(row=4, column=1, sticky="e", pady=8)
        reload_rules()

        bandwidth = download_productivity.load_bandwidth_profiles(self.history)
        bandwidth_tab = ttk.Frame(notebook, padding=10)
        notebook.add(bandwidth_tab, text=self._t("Bandwidth profiles"))
        bandwidth_tab.columnconfigure(1, weight=1)
        profile_name = tk.StringVar()
        per_download = tk.StringVar(value="Unlimited")
        global_limit = tk.StringVar(value="Unlimited")
        parallel = tk.IntVar(value=3)
        for row, (label, variable, values) in enumerate((
            ("Profile name", profile_name, None),
            ("Per-download limit", per_download, list(getattr(self, "max_speed", tk.StringVar()).get() and ["Unlimited", "256 KB/s", "512 KB/s", "1 MB/s", "2 MB/s", "5 MB/s"])),
            ("Global limit", global_limit, ["Unlimited", "256 KB/s", "512 KB/s", "1 MB/s", "2 MB/s", "5 MB/s"]),
        )):
            ttk.Label(bandwidth_tab, text=self._t(label)).grid(row=row, column=0, sticky="w", pady=4)
            widget = ttk.Entry(bandwidth_tab, textvariable=variable) if values is None else ttk.Combobox(
                bandwidth_tab,
                textvariable=variable,
                values=values,
                state="readonly",
            )
            widget.grid(row=row, column=1, sticky="ew", padx=(8, 0), pady=4)
        ttk.Label(bandwidth_tab, text=self._t("Parallel downloads")).grid(row=3, column=0, sticky="w", pady=4)
        ttk.Spinbox(bandwidth_tab, from_=1, to=10, textvariable=parallel, width=8).grid(
            row=3, column=1, sticky="w", padx=(8, 0), pady=4,
        )
        profile_list = tk.Listbox(bandwidth_tab, height=10)
        profile_list.grid(row=5, column=0, columnspan=2, sticky="nsew", pady=(8, 0))
        bandwidth_tab.rowconfigure(5, weight=1)

        def reload_bandwidth() -> None:
            profile_list.delete(0, "end")
            for item in bandwidth:
                profile_list.insert(
                    "end",
                    f"{item.name}: {item.per_download}, global {item.global_limit}, {item.parallel_downloads} parallel",
                )

        def save_profile() -> None:
            name = profile_name.get().strip()
            if not name:
                messagebox.showerror("Bandwidth profile", "Enter a profile name.", parent=window)
                return
            item = download_productivity.BandwidthProfile(
                name=name,
                per_download=per_download.get(),
                global_limit=global_limit.get(),
                parallel_downloads=max(1, min(10, int(parallel.get()))),
            )
            bandwidth[:] = [existing for existing in bandwidth if existing.name.casefold() != name.casefold()] + [item]
            download_productivity.save_bandwidth_profiles(self.history, bandwidth)
            reload_bandwidth()

        def apply_profile() -> None:
            choice = profile_list.curselection()
            if not choice:
                return
            item = bandwidth[choice[0]]
            if hasattr(self, "max_speed"):
                self.max_speed.set(item.per_download)
            if hasattr(self, "global_max_speed"):
                self.global_max_speed.set(item.global_limit)
            scheduler = getattr(self, "download_scheduler", None)
            if scheduler is not None:
                scheduler.set_max_parallel(item.parallel_downloads)
            window.destroy()

        buttons = ttk.Frame(bandwidth_tab)
        buttons.grid(row=4, column=1, sticky="e", pady=8)
        ttk.Button(buttons, text=self._t("Save"), command=save_profile).pack(side="left", padx=4)
        ttk.Button(buttons, text=self._t("Apply"), command=apply_profile, style="Accent.TButton").pack(side="left")
        reload_bandwidth()

        operations_tab = ttk.Frame(notebook, padding=10)
        notebook.add(operations_tab, text=self._t("Priority, duplicates and integrity"))
        operations_tab.columnconfigure(1, weight=1)

        duplicate_policy = tk.StringVar(
            value=self.history.get_setting("duplicate_file_policy", "rename")
        )
        ttk.Label(operations_tab, text=self._t("Duplicate-file policy")).grid(
            row=0, column=0, sticky="w", pady=4,
        )
        ttk.Combobox(
            operations_tab,
            textvariable=duplicate_policy,
            values=["rename", "skip", "replace"],
            state="readonly",
        ).grid(row=0, column=1, sticky="ew", padx=(8, 0), pady=4)

        job_ids = list(getattr(self, "_queue_job_ids", []))
        job_priority = tk.StringVar(value="Normal")
        job_choice = tk.StringVar()
        ttk.Label(operations_tab, text=self._t("Queue job")).grid(row=1, column=0, sticky="w", pady=4)
        ttk.Combobox(
            operations_tab,
            textvariable=job_choice,
            values=job_ids,
            state="readonly",
        ).grid(row=1, column=1, sticky="ew", padx=(8, 0), pady=4)
        ttk.Label(operations_tab, text=self._t("Job priority")).grid(row=2, column=0, sticky="w", pady=4)
        ttk.Combobox(
            operations_tab,
            textvariable=job_priority,
            values=["Low", "Normal", "High", "Urgent"],
            state="readonly",
        ).grid(row=2, column=1, sticky="ew", padx=(8, 0), pady=4)

        integrity_paths = []
        integrity_output = tk.StringVar(value=str(Path.home() / "Downloads" / "download-integrity.md"))
        ttk.Label(operations_tab, text=self._t("Integrity report")).grid(
            row=4, column=0, sticky="w", pady=(12, 4),
        )
        ttk.Label(
            operations_tab,
            textvariable=integrity_output,
            wraplength=520,
        ).grid(row=4, column=1, sticky="w", padx=(8, 0), pady=(12, 4))

        def choose_integrity_files() -> None:
            selected = filedialog.askopenfilenames(
                parent=window,
                title="Choose downloaded files",
            )
            if not selected:
                return
            integrity_paths[:] = [Path(path) for path in selected]
            integrity_output.set(
                f"{len(integrity_paths)} file(s) selected; choose Write report"
            )

        def write_integrity_report() -> None:
            if not integrity_paths:
                messagebox.showinfo(
                    "Integrity report",
                    "Choose one or more downloaded files first.",
                    parent=window,
                )
                return
            output = filedialog.asksaveasfilename(
                parent=window,
                title="Save integrity report",
                defaultextension=".md",
                filetypes=[("Markdown report", "*.md")],
            )
            if not output:
                return
            report = download_productivity.integrity_report(integrity_paths)
            download_productivity.write_integrity_report(report, Path(output))
            messagebox.showinfo(
                "Integrity report",
                f"Verified {report['verified']} file(s); "
                f"{report['failed']} could not be read.",
                parent=window,
            )

        operations_buttons = ttk.Frame(operations_tab)
        operations_buttons.grid(row=5, column=0, columnspan=2, sticky="e", pady=(12, 0))

        def save_operations() -> None:
            self.history.set_setting("duplicate_file_policy", duplicate_policy.get())
            job_id = job_choice.get().strip()
            if job_id:
                try:
                    download_productivity.set_job_priority(
                        self.history,
                        job_id,
                        job_priority.get(),
                    )
                except ValueError as error:
                    messagebox.showerror("Download priority", str(error), parent=window)
                    return
            messagebox.showinfo("Download productivity", "Settings saved.", parent=window)

        ttk.Button(
            operations_buttons,
            text=self._t("Choose files"),
            command=choose_integrity_files,
        ).pack(side="left", padx=4)
        ttk.Button(
            operations_buttons,
            text=self._t("Write report"),
            command=write_integrity_report,
        ).pack(side="left", padx=4)
        ttk.Button(
            operations_buttons,
            text=self._t("Save"),
            command=save_operations,
            style="Accent.TButton",
        ).pack(side="left")
        ttk.Button(
            operations_buttons,
            text=self._t("Close"),
            command=window.destroy,
        ).pack(side="left", padx=(6, 0))
        window.grab_set()
