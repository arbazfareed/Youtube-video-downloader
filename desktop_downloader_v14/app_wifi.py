"""'Saved Wi-Fi passwords' window: lists networks this computer remembers and reveals one password at a time.

Every call into ``site_wifi`` runs ``netsh``, a separate program, which can take a moment (or hang if the
Windows network service is slow). That work always runs on the background executor and is polled with
``self.root.after``, the same pattern every other window in the app uses, so a slow or stuck ``netsh`` call
never freezes the window.
"""
from __future__ import annotations

import tkinter as tk
from tkinter import messagebox, ttk

import site_wifi


class WifiMixin:
    def open_wifi_passwords(self) -> None:
        if not site_wifi.is_supported():
            messagebox.showinfo(
                self._t("Not available here"),
                self._t("Saved Wi-Fi passwords can only be read on Windows, because they come from a "
                        "Windows tool (netsh). This only shows networks this computer has already connected "
                        "to and remembered; it cannot find the password for a network nobody here has joined."),
                parent=self.root)
            return

        window = tk.Toplevel(self.root)
        window.title(self._t("Saved Wi-Fi passwords"))
        window.transient(self.root)
        window.geometry("520x420")
        window.columnconfigure(0, weight=1)
        window.rowconfigure(1, weight=1)

        ttk.Label(
            window, padding=(12, 10, 12, 4), wraplength=490, style="Hint.TLabel",
            text=self._t("These are the Wi-Fi networks this computer remembers. Nothing is sent anywhere; "
                         "the password only appears here, on this computer, when you click to show it."),
        ).grid(row=0, column=0, sticky="we")

        status = tk.StringVar(value=self._t("Reading the saved networks…"))
        ttk.Label(window, textvariable=status, style="Hint.TLabel").grid(row=0, column=0, sticky="e", padx=12)

        tree = ttk.Treeview(window, columns=("network", "password"), show="headings", selectmode="browse")
        tree.heading("network", text=self._t("Network"))
        tree.heading("password", text=self._t("Password"))
        tree.column("network", width=260, anchor="w")
        tree.column("password", width=220, anchor="w")
        tree.grid(row=1, column=0, sticky="nsew", padx=12)

        buttons = ttk.Frame(window)
        buttons.grid(row=2, column=0, sticky="e", padx=12, pady=10)
        show_button = ttk.Button(buttons, text=self._t("Show"), state="disabled")
        show_button.pack(side="left", padx=(0, 8))
        ttk.Button(buttons, text=self._t("Close"), command=window.destroy).pack(side="left")

        def set_busy(busy: bool) -> None:
            show_button.configure(state="disabled" if busy else "normal")

        def load_list() -> None:
            future = self.executor.submit(site_wifi.list_profile_names)

            def check() -> None:
                if not window.winfo_exists():
                    return
                if not future.done():
                    self.root.after(150, check)
                    return
                try:
                    names = future.result()
                except site_wifi.WifiUnavailable as error:
                    window.destroy()
                    messagebox.showerror(self._t("Could not read saved networks"), str(error), parent=self.root)
                    return
                status.set("")
                for name in names:
                    tree.insert("", "end", iid=name, values=(name, self._t("(click “Show”)")))
                set_busy(False)

            self.root.after(150, check)

        def show_selected() -> None:
            selected = tree.selection()
            if not selected:
                return
            name = selected[0]
            set_busy(True)
            status.set(self._t("Reading the saved password…"))
            future = self.executor.submit(site_wifi.reveal_password, name)

            def check() -> None:
                if not window.winfo_exists():
                    return
                if not future.done():
                    self.root.after(150, check)
                    return
                set_busy(False)
                status.set("")
                try:
                    network = future.result()
                except site_wifi.WifiUnavailable as error:
                    messagebox.showerror(self._t("Could not read this network"), str(error), parent=window)
                    return
                shown = network.password if network.password else self._t("(no saved password — an open network)")
                tree.set(name, "password", shown)

            self.root.after(150, check)

        show_button.configure(command=show_selected)
        window.update_idletasks()
        window.geometry("+%d+%d" % (self.root.winfo_rootx() + 80, self.root.winfo_rooty() + 60))
        window.grab_set()
        load_list()
