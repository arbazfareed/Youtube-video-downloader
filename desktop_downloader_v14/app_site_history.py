"""'History' window: every website you have read, how it changed, and a shareable HTML overview."""
from __future__ import annotations

import tkinter as tk
from pathlib import Path
from tkinter import messagebox, ttk

import site_history
import site_schedule


class SiteHistoryMixin:
    def _site_history_window(self, folder: Path) -> None:
        db = Path(folder) / site_history.DB_NAME
        window = tk.Toplevel(self.root)
        window.title(self._t("Website history"))
        window.transient(self.root)
        window.geometry("900x600")
        window.columnconfigure(0, weight=1)
        window.rowconfigure(1, weight=1)
        window.rowconfigure(3, weight=1)
        summary = tk.StringVar()
        ttk.Label(window, textvariable=summary, style="Section.TLabel", padding=(12, 10, 12, 4)).grid(row=0, column=0, sticky="w")

        sites = ttk.Treeview(window, columns=("url", "runs", "last", "rows", "changes"), show="headings", height=6, selectmode="browse")
        for column, title, width in (("url", "Website", 300), ("runs", "Runs", 50), ("last", "Last run (UTC)", 130),
                                      ("rows", "Rows", 60), ("changes", "Latest change", 300)):
            sites.heading(column, text=self._t(title))
            sites.column(column, width=width, anchor="w")
        sites.grid(row=1, column=0, sticky="nsew", padx=12)

        runs = ttk.Treeview(window, columns=("when", "rows", "tables", "changes"), show="headings", height=5, selectmode="browse")
        for column, title, width in (("when", "When (UTC)", 140), ("rows", "Rows", 60), ("tables", "Tables", 60), ("changes", "What changed", 520)):
            runs.heading(column, text=self._t(title))
            runs.column(column, width=width, anchor="w")
        runs.grid(row=2, column=0, sticky="nsew", padx=12, pady=(8, 0))
        detail = tk.Text(window, wrap="word", height=8, state="disabled")
        detail.grid(row=3, column=0, sticky="nsew", padx=12, pady=8)
        state = {"sites": [], "runs": []}

        def show(text: str) -> None:
            detail.configure(state="normal")
            detail.delete("1.0", "end")
            detail.insert("1.0", text)
            detail.configure(state="disabled")

        def reload(select: str | None = None) -> None:
            state["sites"] = site_history.list_sites(db)
            sites.delete(*sites.get_children())
            runs.delete(*runs.get_children())
            for index, site in enumerate(state["sites"]):
                sites.insert("", "end", iid=str(index), values=(
                    site["url"], site["runs"], site["last"][:16].replace("T", " "), site["rows"], site["changes"]))
            total = sum(s["runs"] for s in state["sites"])
            summary.set(f"{len(state['sites'])} {self._t('websites')} · {total} {self._t('runs')}" if state["sites"]
                        else self._t("No runs saved yet. Get data from a website and it will appear here."))
            show("")

        def picked_site():
            chosen = sites.selection()
            return state["sites"][int(chosen[0])] if chosen else None

        def on_site(_event=None) -> None:
            site = picked_site()
            runs.delete(*runs.get_children())
            show("")
            if not site:
                return
            state["runs"] = site_history.list_runs(db, site["key"])
            for index, run in enumerate(state["runs"]):
                runs.insert("", "end", iid=str(index), values=(run["taken_at"][:16].replace("T", " "), run["rows"], run["tables"], run["changes"]))
            if state["runs"]:
                runs.selection_set("0")

        def on_run(_event=None) -> None:
            chosen = runs.selection()
            if not chosen:
                return
            run = state["runs"][int(chosen[0])]
            changes = site_history.changes_for_run(db, run["id"])
            page_diffs = site_history.page_diffs_for_run(db, run["id"])
            if changes is None and not page_diffs:
                show(self._t("This is the first saved run for these settings, so there is nothing to compare with."))
                return
            lines = []
            if changes is not None:
                lines += [site_schedule.summarize(changes), ""]
                for change in changes[:40]:
                    detail_text = f"{len(change['added'])} new, {len(change['removed'])} gone, {len(change['changed'])} changed"
                    lines.append(f"- {change['table']}: {change['status'].replace('_', ' ')} ({detail_text})")
            if page_diffs:
                lines += ["", "Page text diffs"]
                for diff in page_diffs[:20]:
                    lines.append(
                        f"- {diff['url']}: {diff['added']} added, "
                        f"{diff['removed']} removed, {diff['changed']} changed"
                    )
                    lines.extend(f"  {line}" for line in diff["diff"].splitlines()[2:22])
            show("\n".join(lines))

        sites.bind("<<TreeviewSelect>>", on_site)
        runs.bind("<<TreeviewSelect>>", on_run)

        def open_dashboard() -> None:
            try:
                path = site_history.write_dashboard_html(db, Path(folder) / "website-history.html")
            except OSError as error:
                messagebox.showerror(self._t("Website history"), str(error), parent=window)
                return
            self._open_path(path)

        def open_run_folder() -> None:
            chosen = runs.selection()
            if not chosen:
                return
            run_folder = state["runs"][int(chosen[0])]["folder"]
            if run_folder and Path(run_folder).exists():
                self._open_path(Path(run_folder))
            else:
                messagebox.showinfo(self._t("Website history"), self._t("The files of that run are no longer there."), parent=window)

        def forget() -> None:
            site = picked_site()
            if site and messagebox.askyesno(
                    self._t("Forget this website?"),
                    self._t("Its history is removed. Your saved files are not touched."), parent=window):
                site_history.forget_site(db, site["key"])
                reload()

        bar = ttk.Frame(window, padding=(12, 0, 12, 12))
        bar.grid(row=4, column=0, sticky="e")
        ttk.Button(bar, text=self._t("Open overview page"), command=open_dashboard).pack(side="left", padx=4)
        ttk.Button(bar, text=self._t("Open that run's folder"), command=open_run_folder).pack(side="left", padx=4)
        ttk.Button(bar, text=self._t("Forget this website"), command=forget).pack(side="left", padx=4)
        ttk.Button(bar, text=self._t("Close"), command=window.destroy).pack(side="left", padx=4)
        reload()
        if state["sites"]:
            sites.selection_set("0")
