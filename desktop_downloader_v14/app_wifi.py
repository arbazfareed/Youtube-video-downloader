"""Windows Wi-Fi tools.

All netsh calls run on the app's background executor and are polled on Tk's
event loop. No network command is allowed to block the UI thread.
"""
from __future__ import annotations

import tkinter as tk
from tkinter import messagebox, ttk

import site_wifi


class WifiMixin:
    def open_wifi_manager(self) -> None:
        if not site_wifi.is_supported():
            messagebox.showinfo(
                self._t("Not available here"),
                self._t("Wi-Fi Network Manager is currently available on Windows only."),
                parent=self.root,
            )
            return

        window = tk.Toplevel(self.root)
        window.title(self._t("Wi-Fi Network Manager"))
        window.transient(self.root)
        window.geometry("760x540")
        window.minsize(600, 420)
        window.columnconfigure(0, weight=1)
        window.rowconfigure(3, weight=1)

        ttk.Label(
            window, text=self._t("Connection overview"),
            font=("Segoe UI", 12, "bold"),
        ).grid(row=0, column=0, sticky="w", padx=14, pady=(12, 4))

        overview = tk.StringVar(value=self._t("Checking the current Wi-Fi connection…"))
        ttk.Label(
            window, textvariable=overview, justify="left", wraplength=710,
            padding=(12, 8), style="Hint.TLabel",
        ).grid(row=1, column=0, sticky="ew", padx=12)

        controls = ttk.Frame(window)
        controls.grid(row=2, column=0, sticky="ew", padx=14, pady=(8, 6))
        controls.columnconfigure(1, weight=1)
        ttk.Label(controls, text=self._t("Search saved networks")).grid(
            row=0, column=0, sticky="w", padx=(0, 8))
        search = tk.StringVar()
        search_entry = ttk.Entry(controls, textvariable=search)
        search_entry.grid(row=0, column=1, sticky="ew")
        status = tk.StringVar(value=self._t("Loading…"))
        ttk.Label(controls, textvariable=status).grid(
            row=0, column=2, sticky="e", padx=(10, 0))

        table_frame = ttk.Frame(window)
        table_frame.grid(row=3, column=0, sticky="nsew", padx=14)
        table_frame.rowconfigure(0, weight=1)
        table_frame.columnconfigure(0, weight=1)
        columns = ("network", "security", "cipher", "status")
        tree = ttk.Treeview(table_frame, columns=columns, show="headings", selectmode="browse")
        for column, label in (
            ("network", "Network"), ("security", "Security"),
            ("cipher", "Encryption"), ("status", "Connection"),
        ):
            tree.heading(column, text=self._t(label))
        tree.column("network", width=250, anchor="w")
        tree.column("security", width=170, anchor="w")
        tree.column("cipher", width=130, anchor="w")
        tree.column("status", width=110, anchor="w")
        tree.grid(row=0, column=0, sticky="nsew")
        scrollbar = ttk.Scrollbar(table_frame, orient="vertical", command=tree.yview)
        scrollbar.grid(row=0, column=1, sticky="ns")
        tree.configure(yscrollcommand=scrollbar.set)

        footer = ttk.Frame(window)
        footer.grid(row=4, column=0, sticky="e", padx=14, pady=12)
        refresh_button = ttk.Button(footer, text=self._t("Refresh"))
        refresh_button.pack(side="left", padx=(0, 8))
        ttk.Button(
            footer, text=self._t("Saved passwords…"),
            command=self.open_wifi_passwords,
        ).pack(side="left", padx=(0, 8))
        ttk.Button(footer, text=self._t("Close"), command=window.destroy).pack(side="left")

        all_networks: list[site_wifi.WifiNetwork] = []

        def render_rows() -> None:
            query = search.get().strip().casefold()
            for item in tree.get_children():
                tree.delete(item)
            for index, network in enumerate(all_networks):
                if query and query not in network.name.casefold():
                    continue
                connection = self._t("Connected") if network.connected else self._t("Saved")
                tree.insert(
                    "", "end", iid=str(index),
                    values=(
                        network.name,
                        network.authentication or self._t("Unknown"),
                        network.cipher or self._t("Unknown"),
                        connection,
                    ),
                )

        def refresh() -> None:
            refresh_button.configure(state="disabled")
            status.set(self._t("Refreshing…"))
            future = self.executor.submit(site_wifi.get_network_overview)

            def check() -> None:
                if not window.winfo_exists():
                    return
                if not future.done():
                    self.root.after(150, check)
                    return
                refresh_button.configure(state="normal")
                try:
                    result = future.result()
                except site_wifi.WifiUnavailable as error:
                    status.set(self._t("Could not refresh"))
                    messagebox.showerror(
                        self._t("Wi-Fi information unavailable"), str(error), parent=window)
                    return
                except Exception as error:
                    status.set(self._t("Could not refresh"))
                    messagebox.showerror(
                        self._t("Wi-Fi information unavailable"), str(error), parent=window)
                    return

                all_networks[:] = result.networks
                if result.state.casefold() == "connected" and result.connected_ssid:
                    lines = [
                        f"{self._t('Connected to')}: {result.connected_ssid}",
                        f"{self._t('Signal')}: {result.signal or self._t('Unknown')}",
                        f"{self._t('Radio')}: {result.radio_type or self._t('Unknown')}",
                        f"{self._t('Channel')}: {result.channel or self._t('Unknown')}",
                        f"{self._t('Link speed')}: ↓ {result.receive_rate or '?'} Mbps / "
                        f"↑ {result.transmit_rate or '?'} Mbps",
                        f"{self._t('Security')}: {result.authentication or self._t('Unknown')} "
                        f"/ {result.cipher or self._t('Unknown')}",
                    ]
                    overview.set("\n".join(lines))
                else:
                    overview.set(self._t("Not connected to a Wi-Fi network."))
                status.set(self._t("Saved networks: {count}").format(count=len(all_networks)))
                render_rows()

            self.root.after(150, check)

        search.trace_add("write", lambda *_: render_rows())
        refresh_button.configure(command=refresh)
        window.bind("<Escape>", lambda _event: window.destroy())
        window.update_idletasks()
        window.geometry("+%d+%d" % (
            self.root.winfo_rootx() + 50, self.root.winfo_rooty() + 40))
        window.grab_set()
        refresh()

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
        ttk.Label(window, textvariable=status, style="Hint.TLabel").grid(
            row=1, column=0, sticky="e", padx=12)

        tree = ttk.Treeview(window, columns=("network", "password"), show="headings", selectmode="browse")
        tree.heading("network", text=self._t("Network"))
        tree.heading("password", text=self._t("Password"))
        tree.column("network", width=260, anchor="w")
        tree.column("password", width=220, anchor="w")
        tree.grid(row=2, column=0, sticky="nsew", padx=12)

        buttons = ttk.Frame(window)
        buttons.grid(row=3, column=0, sticky="e", padx=12, pady=10)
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
