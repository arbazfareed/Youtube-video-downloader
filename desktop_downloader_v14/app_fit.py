"""'Will it fit?' button: size, time and disk room per quality, with a recommendation."""
from __future__ import annotations

import tkinter as tk
from tkinter import messagebox, ttk

import fit_planner


class FitPlannerMixin:
    def _recent_speed(self) -> float | None:
        histories = getattr(self, "_speed_history", {}) or {}
        for samples in reversed(list(histories.values())):
            speed = fit_planner.average_speed(samples)
            if speed:
                return speed
        return getattr(self, "_measured_speed", None)

    def will_it_fit(self) -> None:
        from link_compatibility import analyze_link, split_pasted_links

        if len(split_pasted_links(self.url_entry.get())) > 1:
            messagebox.showinfo(self._t("Will it fit?"), self._t("Paste one link at a time to check it."), parent=self.root)
            return
        result = analyze_link(self.url_entry.get())
        if not result.valid:
            messagebox.showerror(self._t("Will it fit?"), result.message, parent=self.root)
            return
        url = self.url_entry.get().strip()
        folder = self.destination.get().strip()
        speed = self._recent_speed()
        self._set_link_feedback(self._t("Checking sizes…"))

        def work():
            try:
                info = fit_planner.fetch_info(url)
                return fit_planner.build_plan(info, fit_planner.free_space(folder or "."), speed)
            except Exception as error:
                return error

        future = self.executor.submit(work)

        def check() -> None:
            if not future.done():
                self.root.after(200, check)
                return
            outcome = future.result()
            if isinstance(outcome, Exception):
                self._set_link_feedback("")
                messagebox.showerror(
                    self._t("Will it fit?"),
                    f"{self._t('Could not read the sizes for this link.')}\n\n{str(outcome)[:300]}", parent=self.root)
                return
            self._set_link_feedback(outcome.message)
            self._fit_plan_dialog(outcome)

        self.root.after(200, check)

    def _fit_plan_dialog(self, plan: fit_planner.Plan) -> None:
        dialog = tk.Toplevel(self.root)
        dialog.title(self._t("Will it fit?"))
        dialog.transient(self.root)
        dialog.geometry("700x380")
        dialog.columnconfigure(0, weight=1)
        dialog.rowconfigure(2, weight=1)
        ttk.Label(dialog, text=plan.title or self._t("This link"), wraplength=660).grid(
            row=0, column=0, sticky="w", padx=12, pady=(10, 2))
        speed_text = (f"{fit_planner.human_size(plan.speed)}/s" if plan.speed else
                      self._t("unknown (start any download once to measure it)"))
        ttk.Label(dialog, text=(f"{self._t('Free space')}: {fit_planner.human_size(plan.free)}   ·   "
                                f"{self._t('Your recent speed')}: {speed_text}"), wraplength=660).grid(
            row=1, column=0, sticky="w", padx=12)
        tree = ttk.Treeview(dialog, columns=("size", "time", "left", "fit"), show="headings", selectmode="browse", height=8)
        for name, label, width in (("size", "Size", 110), ("time", "Time", 110), ("left", "Free afterwards", 140), ("fit", "Fits?", 80)):
            tree.heading(name, text=self._t(label))
            tree.column(name, width=width, anchor="w")
        tree.heading("#0", text="")
        tree.configure(show=("tree", "headings"))
        tree.column("#0", width=170)
        tree.grid(row=2, column=0, sticky="nsew", padx=12, pady=6)
        for index, option in enumerate(plan.options):
            about = "≈ " if option.estimated else ""
            tree.insert("", "end", iid=str(index), text=option.label, values=(
                about + fit_planner.human_size(option.size),
                fit_planner.human_time(option.seconds) if option.seconds is not None else "—",
                fit_planner.human_size(option.free_after) if option.free_after is not None else "—",
                "—" if option.fits is None else (self._t("Yes") if option.fits else self._t("No"))))
        if plan.recommended is not None:
            tree.selection_set(str(plan.options.index(plan.recommended)))
        ttk.Label(dialog, text=plan.message, wraplength=660).grid(row=3, column=0, sticky="w", padx=12)
        bar = ttk.Frame(dialog)
        bar.grid(row=4, column=0, sticky="e", padx=12, pady=10)

        def use() -> None:
            selected = tree.selection()
            if not selected:
                return
            option = plan.options[int(selected[0])]
            if option.height == -1:
                self.mode.set("Best audio")
            elif option.height > 0:
                self.mode.set("Video")
                self.quality.set(option.label)
            dialog.destroy()

        ttk.Button(bar, text=self._t("Close"), command=dialog.destroy).pack(side="right", padx=(8, 0))
        ttk.Button(bar, text=self._t("Use this quality"), style="Accent.TButton", command=use).pack(side="right")
        dialog.grab_set()
