"""Windows Wi-Fi tools.

All netsh calls run on the app's background executor and are polled on Tk's
event loop. No network command is allowed to block the UI thread.
"""
from __future__ import annotations

import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk

import site_wifi
import wifi_internet_health as internet_health
import wifi_problem_predictor as problem_predictor
import network_failure_intelligence as failure_intelligence
import wifi_password_strength
import wifi_disconnect_analyzer
import wifi_event_correlator
import wifi_incident_report
import wifi_autoconnect_manager
import wifi_dns_profile_manager
import wifi_captive_portal_detector
from window_accessibility import make_status_readout_focusable, make_toplevel_accessible


def _wifi_signal_sort_key(network: site_wifi.WifiNearbyNetwork) -> int:
    """Signal strength as a sortable number, strongest first.

    netsh reports signal as a "NN%" string (or leaves it blank for a network whose
    strength it could not read). A network with no readable signal is sorted after
    every network whose strength is known, rather than wherever netsh happened to
    list it, so a blank reading never outranks a weak-but-known one.
    """
    digits = "".join(ch for ch in network.signal if ch.isdigit())
    return int(digits) if digits else -1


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
        overview_label = ttk.Label(
            window, textvariable=overview, justify="left", wraplength=710,
            padding=(12, 8), style="Hint.TLabel",
        )
        overview_label.grid(row=1, column=0, sticky="ew", padx=12)
        make_status_readout_focusable(overview_label)

        controls = ttk.Frame(window)
        controls.grid(row=2, column=0, sticky="ew", padx=14, pady=(8, 6))
        controls.columnconfigure(1, weight=1)
        ttk.Label(controls, text=self._t("Search saved networks")).grid(
            row=0, column=0, sticky="w", padx=(0, 8))
        search = tk.StringVar()
        search_entry = ttk.Entry(controls, textvariable=search)
        search_entry.grid(row=0, column=1, sticky="ew")
        status = tk.StringVar(value=self._t("Loading…"))
        status_label = ttk.Label(controls, textvariable=status)
        status_label.grid(row=0, column=2, sticky="e", padx=(10, 0))
        make_status_readout_focusable(status_label)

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
        window.update_idletasks()
        window.geometry("+%d+%d" % (
            self.root.winfo_rootx() + 50, self.root.winfo_rooty() + 40))
        window.grab_set()
        make_toplevel_accessible(window, initial_focus=search_entry)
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
        status_label = ttk.Label(window, textvariable=status, style="Hint.TLabel")
        status_label.grid(row=1, column=0, sticky="e", padx=12)
        make_status_readout_focusable(status_label)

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
        make_toplevel_accessible(window, initial_focus=tree)
        load_list()


    def open_wifi_password_strength_checker(self) -> None:
        """Assess one locally saved Wi-Fi password without displaying or retaining it."""
        if not site_wifi.is_supported():
            messagebox.showinfo(
                self._t("Not available here"),
                self._t("Saved Wi-Fi Password Strength Checker is currently available on Windows only."),
                parent=self.root,
            )
            return

        window = tk.Toplevel(self.root)
        window.title(self._t("Saved Wi-Fi Password Strength Checker"))
        window.transient(self.root)
        window.geometry("620x460")
        window.minsize(500, 380)
        window.columnconfigure(0, weight=1)
        window.rowconfigure(2, weight=1)

        ttk.Label(
            window, text=self._t("Check a saved network password"),
            font=("Segoe UI", 13, "bold"),
        ).grid(row=0, column=0, sticky="w", padx=14, pady=(14, 5))
        ttk.Label(
            window,
            text=self._t(
                "Choose a Wi-Fi profile already saved on this computer. The password is checked locally "
                "only after you click Analyze. It is never shown, saved, or sent over the network."
            ),
            wraplength=570, justify="left",
        ).grid(row=1, column=0, sticky="ew", padx=14, pady=(0, 10))

        controls = ttk.Frame(window)
        controls.grid(row=2, column=0, sticky="n", padx=14, pady=4)
        controls.columnconfigure(1, weight=1)
        ttk.Label(controls, text=self._t("Saved network")).grid(
            row=0, column=0, sticky="w", padx=(0, 8), pady=5
        )
        selected = tk.StringVar()
        network_box = ttk.Combobox(controls, textvariable=selected, state="readonly", width=42)
        network_box.grid(row=0, column=1, sticky="ew", pady=5)
        status = tk.StringVar(value=self._t("Loading saved network names…"))
        ttk.Label(window, textvariable=status, style="Hint.TLabel").grid(
            row=3, column=0, sticky="ew", padx=14, pady=5
        )
        report = tk.Text(window, wrap="word", height=12, padx=10, pady=8, state="disabled")
        report.grid(row=4, column=0, sticky="nsew", padx=14, pady=6)
        window.rowconfigure(4, weight=1)
        footer = ttk.Frame(window)
        footer.grid(row=5, column=0, sticky="e", padx=14, pady=12)
        analyze_button = ttk.Button(footer, text=self._t("Analyze"))
        analyze_button.pack(side="left", padx=(0, 8))
        ttk.Button(footer, text=self._t("Close"), command=window.destroy).pack(side="left")

        closed = False

        def show_report(lines: list[str]) -> None:
            if closed or not window.winfo_exists():
                return
            report.configure(state="normal")
            report.delete("1.0", "end")
            report.insert("1.0", "\n".join(self._t(line) for line in lines))
            report.configure(state="disabled")

        def load_profiles() -> None:
            future = self.executor.submit(site_wifi.list_profile_names)

            def finish() -> None:
                if closed or not window.winfo_exists():
                    return
                if not future.done():
                    window.after(150, finish)
                    return
                try:
                    names = future.result()
                    network_box.configure(values=names)
                    if names:
                        network_box.current(0)
                        status.set(self._t("Select a saved network and click Analyze."))
                    else:
                        status.set(self._t("No saved Wi-Fi profiles were found on this computer."))
                        analyze_button.configure(state="disabled")
                except Exception as error:
                    status.set(self._t("Could not list saved networks: {reason}").format(reason=error))
                    analyze_button.configure(state="disabled")

            window.after(150, finish)

        def analyze() -> None:
            name = selected.get().strip()
            if not name:
                status.set(self._t("Choose a saved network first."))
                return
            analyze_button.configure(state="disabled")
            status.set(self._t("Checking password locally…"))
            future = self.executor.submit(site_wifi.reveal_password, name)

            def finish() -> None:
                if closed or not window.winfo_exists():
                    return
                if not future.done():
                    window.after(150, finish)
                    return
                try:
                    network = future.result()
                    secret = network.password or ""
                    assessment = wifi_password_strength.assess_password(secret, name)
                    network.password = None
                    secret = None
                    show_report(wifi_password_strength.build_report(assessment))
                    status.set(self._t("Assessment complete. The password was not displayed or saved."))
                except Exception as error:
                    status.set(self._t("Could not assess this network: {reason}").format(reason=error))
                finally:
                    if window.winfo_exists():
                        analyze_button.configure(state="normal")

            window.after(150, finish)

        def close_window() -> None:
            nonlocal closed
            closed = True
            window.destroy()

        analyze_button.configure(command=analyze)
        window.protocol("WM_DELETE_WINDOW", close_window)
        window.bind("<Escape>", lambda _event: close_window())
        make_toplevel_accessible(window, initial_focus=network_box, close=close_window)
        load_profiles()

    def open_wifi_qr_generator(self) -> None:
        """Generate a local QR code for one saved Wi-Fi profile on explicit request."""
        if not site_wifi.is_supported():
            messagebox.showinfo(
                self._t("Not available here"),
                self._t("Wi-Fi QR Code Generator is currently available on Windows only."),
                parent=self.root,
            )
            return

        window = tk.Toplevel(self.root)
        window.title(self._t("Wi-Fi QR Code Generator"))
        window.transient(self.root)
        window.geometry("560x560")
        window.minsize(460, 480)
        window.columnconfigure(0, weight=1)
        window.rowconfigure(2, weight=1)

        ttk.Label(
            window, text=self._t("Share a saved Wi-Fi connection"),
            font=("Segoe UI", 13, "bold"),
        ).grid(row=0, column=0, sticky="w", padx=14, pady=(14, 5))
        ttk.Label(
            window,
            text=self._t(
                "Choose a network saved on this computer. The password is read only after you click Generate. "
                "Anyone who scans a secured-network QR code may be able to join that network. Keep it private."
            ),
            wraplength=520, justify="left", style="Hint.TLabel",
        ).grid(row=1, column=0, sticky="ew", padx=14, pady=(0, 10))

        body = ttk.Frame(window)
        body.grid(row=2, column=0, sticky="nsew", padx=14)
        body.columnconfigure(0, weight=1)
        body.rowconfigure(1, weight=1)
        ttk.Label(body, text=self._t("Saved networks")).grid(row=0, column=0, sticky="w")
        listing = ttk.Treeview(body, columns=("network", "security"), show="headings", height=6, selectmode="browse")
        listing.heading("network", text=self._t("Network"))
        listing.heading("security", text=self._t("Security"))
        listing.column("network", width=280, anchor="w")
        listing.column("security", width=180, anchor="w")
        listing.grid(row=1, column=0, sticky="nsew", pady=(4, 8))
        qr_label = ttk.Label(body, text=self._t("Select a network and generate its QR code."))
        qr_label.grid(row=2, column=0, pady=8)
        status = tk.StringVar(value=self._t("Loading saved networks…"))
        ttk.Label(window, textvariable=status, style="Hint.TLabel").grid(
            row=3, column=0, sticky="ew", padx=14, pady=(0, 4)
        )
        buttons = ttk.Frame(window)
        buttons.grid(row=4, column=0, sticky="e", padx=14, pady=12)
        generate = ttk.Button(buttons, text=self._t("Generate QR code"), state="disabled")
        generate.pack(side="left", padx=(0, 8))
        ttk.Button(buttons, text=self._t("Close"), command=window.destroy).pack(side="left")
        profiles: dict[str, object] = {}
        photo = None

        def load_profiles() -> None:
            future = self.executor.submit(site_wifi.get_network_overview)

            def finish() -> None:
                if not window.winfo_exists():
                    return
                if not future.done():
                    self.root.after(150, finish)
                    return
                try:
                    overview = future.result()
                except Exception as error:
                    status.set(self._t("Could not load saved networks: {error}").format(error=error))
                    return
                profiles.clear()
                for network in overview.networks:
                    profiles[network.name] = network
                    listing.insert("", "end", iid=network.name, values=(
                        network.name, network.authentication or self._t("Unknown")
                    ))
                status.set(self._t("Saved networks: {count}").format(count=len(profiles)))
                generate.configure(state="normal" if profiles else "disabled")
                if not profiles:
                    status.set(self._t("No saved Wi-Fi profiles were found."))

            self.root.after(150, finish)

        def create_qr() -> None:
            nonlocal photo
            selected = listing.selection()
            if not selected:
                status.set(self._t("Select a saved network first."))
                return
            name = selected[0]
            network = profiles.get(name)
            if network is None:
                return
            generate.configure(state="disabled")
            status.set(self._t("Preparing a local QR code…"))

            def build_image():
                import wifi_qr
                authentication = str(getattr(network, "authentication", "") or "")
                if "open" in authentication.casefold() or "none" in authentication.casefold():
                    password = None
                else:
                    saved = site_wifi.reveal_password(name)
                    password = saved.password
                payload = wifi_qr.build_wifi_qr_payload(name, password, authentication)
                return wifi_qr.make_wifi_qr_image(payload)

            future = self.executor.submit(build_image)

            def finish() -> None:
                nonlocal photo
                if not window.winfo_exists():
                    return
                if not future.done():
                    self.root.after(150, finish)
                    return
                generate.configure(state="normal")
                try:
                    image = future.result()
                    image.thumbnail((300, 300))
                    from PIL import ImageTk
                    photo = ImageTk.PhotoImage(image)
                    qr_label.configure(image=photo, text="")
                    status.set(self._t("QR code created locally. Keep it private; it contains Wi-Fi access details."))
                except Exception as error:
                    photo = None
                    qr_label.configure(image="", text=self._t("No QR code generated."))
                    status.set(self._t("Could not generate QR code: {error}").format(error=error))

            self.root.after(150, finish)

        generate.configure(command=create_qr)
        listing.bind("<Double-1>", lambda _event: create_qr())
        window.bind("<Escape>", lambda _event: window.destroy())
        window.grab_set()
        make_toplevel_accessible(window, initial_focus=listing)
        load_profiles()


    def open_wifi_finder(self) -> None:
        """Show nearby broadcast networks and safe, local recovery availability."""
        if not site_wifi.is_supported():
            messagebox.showinfo(
                self._t("Not available here"),
                self._t("Nearby Wi-Fi discovery is currently available on Windows only."),
                parent=self.root,
            )
            return

        window = tk.Toplevel(self.root)
        window.title(self._t("Wi-Fi & Home IT Assistant"))
        window.transient(self.root)
        window.geometry("940x570")
        window.minsize(720, 440)
        window.columnconfigure(0, weight=1)
        window.rowconfigure(2, weight=1)

        ttk.Label(
            window,
            text=self._t("Wi-Fi & Home IT Assistant — nearby networks"),
            font=("Segoe UI", 13, "bold"),
        ).grid(row=0, column=0, sticky="w", padx=14, pady=(12, 3))
        ttk.Label(
            window,
            text=self._t(
                "Scans network names and broadcast security details only. It does not attempt passwords or connect to networks."
            ),
            wraplength=890,
            style="Hint.TLabel",
        ).grid(row=1, column=0, sticky="ew", padx=14, pady=(0, 8))

        table_frame = ttk.Frame(window)
        table_frame.grid(row=2, column=0, sticky="nsew", padx=14)
        table_frame.rowconfigure(0, weight=1)
        table_frame.columnconfigure(0, weight=1)
        columns = ("network", "security", "encryption", "signal", "channel", "saved", "bssid")
        tree = ttk.Treeview(table_frame, columns=columns, show="headings", selectmode="browse")
        headings = (
            ("network", "Network"), ("security", "Security"),
            ("encryption", "Encryption"), ("signal", "Signal"),
            ("channel", "Channel"), ("saved", "Password status"),
            ("bssid", "Access point"),
        )
        for column, label in headings:
            tree.heading(column, text=self._t(label))
        for column, width in (
            ("network", 190), ("security", 150), ("encryption", 100),
            ("signal", 70), ("channel", 70), ("saved", 100), ("bssid", 150),
        ):
            tree.column(column, width=width, minwidth=55, anchor="w")
        tree.grid(row=0, column=0, sticky="nsew")
        scrollbar = ttk.Scrollbar(table_frame, orient="vertical", command=tree.yview)
        scrollbar.grid(row=0, column=1, sticky="ns")
        tree.configure(yscrollcommand=scrollbar.set)

        controls = ttk.Frame(window)
        controls.grid(row=3, column=0, sticky="ew", padx=14, pady=(8, 0))
        controls.columnconfigure(1, weight=1)
        ttk.Label(controls, text=self._t("Filter")).grid(row=0, column=0, padx=(0, 8))
        search = tk.StringVar()
        search_entry = ttk.Entry(controls, textvariable=search)
        search_entry.grid(row=0, column=1, sticky="ew")
        status = tk.StringVar(value=self._t("Ready to scan"))
        ttk.Label(controls, textvariable=status).grid(row=0, column=2, padx=(10, 0))

        footer = ttk.Frame(window)
        footer.grid(row=4, column=0, sticky="ew", padx=14, pady=12)
        ttk.Label(
            footer,
            text=self._t("Unknown password? Use an authorized recovery source; nearby signal data cannot reveal it."),
            wraplength=490,
            style="Hint.TLabel",
        ).pack(side="left", fill="x", expand=True)
        scan_button = ttk.Button(footer, text=self._t("Scan nearby networks"))
        scan_button.pack(side="right", padx=(8, 0))
        show_password_button = ttk.Button(
            footer, text=self._t("Show password"), state="disabled",
        )
        show_password_button.pack(side="right", padx=(8, 0))
        ttk.Button(
            footer, text=self._t("Saved passwords…"),
            command=self.open_wifi_passwords,
        ).pack(side="right", padx=(8, 0))
        ttk.Button(
            footer, text=self._t("Recovery help"),
            command=lambda: self._show_wifi_recovery_help(tree, nearby, window),
        ).pack(side="right", padx=(8, 0))
        ttk.Button(
            footer,
            text=self._t("Check my Wi-Fi password"),
            command=self.open_wifi_password_audit,
        ).pack(side="right", padx=(8, 0))
        ttk.Button(
            footer,
            text=self._t("Security advice"),
            command=lambda: self._show_wifi_security_advice(tree, nearby, window),
        ).pack(side="right", padx=(8, 0))
        ttk.Button(footer, text=self._t("Connection details"), command=self.open_wifi_manager).pack(side="right", padx=(8, 0))
        ttk.Button(footer, text=self._t("Close"), command=window.destroy).pack(side="right")

        nearby: list[site_wifi.WifiNearbyNetwork] = []

        def render_rows() -> None:
            query = search.get().strip().casefold()
            for item in tree.get_children():
                tree.delete(item)
            for index, network in enumerate(nearby):
                searchable = " ".join((
                    network.name, network.authentication, network.encryption,
                    network.channel, " ".join(network.bssids),
                )).casefold()
                if query and query not in searchable:
                    continue
                if network.saved_password_available is True:
                    saved_label = self._t("Saved password found on this PC (hidden)")
                elif network.saved_password_available is None and network.saved_on_this_pc:
                    saved_label = self._t("Saved profile found; password not verified")
                elif network.saved_on_this_pc:
                    saved_label = self._t("Saved profile found; no stored password key")
                else:
                    saved_label = self._t("Not saved on this PC")
                tree.insert(
                    "", "end", iid=str(index),
                    values=(
                        network.name,
                        network.authentication or self._t("Unknown"),
                        network.encryption or self._t("Unknown"),
                        network.signal or self._t("Unknown"),
                        network.channel or self._t("Unknown"),
                        saved_label,
                        network.bssids[0] if network.bssids else self._t("Unknown"),
                    ),
                )
            update_show_password_button()

        def selected_network() -> site_wifi.WifiNearbyNetwork | None:
            selected = tree.selection()
            if not selected:
                return None
            index = int(selected[0])
            if index < 0 or index >= len(nearby):
                return None
            return nearby[index]

        def update_show_password_button(*_args) -> None:
            network = selected_network()
            show_password_button.configure(
                state="normal" if network is not None and network.saved_password_available else "disabled"
            )

        def show_selected_password() -> None:
            selected = tree.selection()
            network = selected_network()
            if network is None or not network.saved_password_available:
                return
            row_id = selected[0]
            show_password_button.configure(state="disabled")
            status.set(self._t("Reading the saved password…"))
            future = self.executor.submit(site_wifi.reveal_password, network.name)

            def check() -> None:
                if not window.winfo_exists():
                    return
                if not future.done():
                    self.root.after(150, check)
                    return
                status.set(self._t("Networks found: {count}").format(count=len(nearby)))
                update_show_password_button()
                try:
                    revealed = future.result()
                except site_wifi.WifiUnavailable as error:
                    messagebox.showerror(
                        self._t("Could not read this network"), str(error), parent=window
                    )
                    return
                if not tree.exists(row_id):
                    return
                saved_label = (
                    self._t("Saved password: {password}").format(password=revealed.password)
                    if revealed.password
                    else self._t("(no saved password — an open network)")
                )
                tree.set(row_id, "saved", saved_label)

            self.root.after(150, check)

        def scan() -> None:
            scan_button.configure(state="disabled")
            status.set(self._t("Scanning nearby networks…"))
            future = self.executor.submit(site_wifi.scan_nearby_networks)

            def check() -> None:
                if not window.winfo_exists():
                    return
                if not future.done():
                    self.root.after(150, check)
                    return
                scan_button.configure(state="normal")
                try:
                    result = future.result()
                except site_wifi.WifiUnavailable as error:
                    status.set(self._t("Scan failed"))
                    messagebox.showerror(
                        self._t("Wi-Fi scan unavailable"), str(error), parent=window
                    )
                    return
                except Exception as error:
                    status.set(self._t("Scan failed"))
                    messagebox.showerror(
                        self._t("Wi-Fi scan unavailable"), str(error), parent=window
                    )
                    return
                nearby[:] = sorted(result, key=_wifi_signal_sort_key, reverse=True)
                render_rows()
                status.set(self._t("Networks found: {count}").format(count=len(nearby)))

            self.root.after(150, check)

        scan_button.configure(command=scan)
        show_password_button.configure(command=show_selected_password)
        tree.bind("<<TreeviewSelect>>", update_show_password_button)
        search.trace_add("write", lambda *_: render_rows())
        window.bind("<Escape>", lambda _event: window.destroy())
        window.update_idletasks()
        window.geometry("+%d+%d" % (
            self.root.winfo_rootx() + 35, self.root.winfo_rooty() + 35
        ))
        window.grab_set()
        make_toplevel_accessible(window, initial_focus=search_entry)
        scan()

    def _show_wifi_recovery_help(self, tree, nearby, parent) -> None:
        selected = tree.selection()
        if not selected:
            messagebox.showinfo(
                self._t("Select a network"),
                self._t("Select a nearby network first."),
                parent=parent,
            )
            return
        values = tree.item(selected[0], "values")
        network_name = str(values[0]) if values else self._t("Selected network")
        try:
            selected_network = nearby[int(selected[0])]
            saved_here = selected_network.saved_password_available is True
        except (ValueError, IndexError):
            saved_here = False
        if saved_here:
            message = self._t(
                "A saved Wi-Fi password was found in this computer’s local profile. The scanner will not display it. If you own or are authorized to manage this network, use the separate Saved Wi-Fi passwords window for an intentional local reveal."
            )
        else:
            message = self._t(
                "No locally stored password was verified for this network. Wi-Fi broadcasts do not expose password length, characters, or the password itself. Ask the network owner, check the router label or ISP app, or use authorized router administrator access to change it."
            )
        messagebox.showinfo(
            self._t("Recovery options: {name}").format(name=network_name),
            message,
            parent=parent,
        )


    def open_wifi_password_audit(self) -> None:
        """Check a password supplied by its owner; keep it masked and local."""
        window = tk.Toplevel(self.root)
        window.title(self._t("Local Wi-Fi password check"))
        window.transient(self.root)
        window.geometry("560x390")
        window.minsize(480, 330)
        window.columnconfigure(0, weight=1)
        ttk.Label(
            window,
            text=self._t("Check a password you own or are authorized to assess"),
            font=("Segoe UI", 12, "bold"),
            wraplength=520,
        ).grid(row=0, column=0, sticky="w", padx=14, pady=(14, 6))
        ttk.Label(
            window,
            text=self._t("The password is analyzed locally only. It is not sent, saved, logged, or shown in the report."),
            wraplength=520,
            style="Hint.TLabel",
        ).grid(row=1, column=0, sticky="w", padx=14, pady=(0, 10))
        secret = tk.StringVar()
        entry = ttk.Entry(window, textvariable=secret, show="•")
        entry.grid(row=2, column=0, sticky="ew", padx=14, pady=4)
        report = tk.StringVar(value=self._t("Enter a password to see its length, character counts, and strength estimate."))
        ttk.Label(window, textvariable=report, justify="left", wraplength=520).grid(
            row=3, column=0, sticky="nw", padx=14, pady=12
        )

        def analyze() -> None:
            value = secret.get()
            if not value:
                report.set(self._t("Enter a password first."))
                return
            result = site_wifi.audit_wifi_password(value)
            lines = [
                self._t("Strength: {value}").format(value=result["strength"]),
                self._t("Length: {value} characters").format(value=result["length"]),
                self._t("Uppercase: {value}").format(value=result["uppercase"]),
                self._t("Lowercase: {value}").format(value=result["lowercase"]),
                self._t("Digits: {value}").format(value=result["digits"]),
                self._t("Symbols: {value}").format(value=result["symbols"]),
                self._t("Whitespace: {value}").format(value=result["whitespace"]),
                self._t("Estimated entropy: {value} bits (rough heuristic)").format(value=result["estimated_entropy_bits"]),
            ]
            lines.extend(self._t("Advice: {value}").format(value=item) for item in result["warnings"])
            report.set("\n".join(lines))
            secret.set("")

        buttons = ttk.Frame(window)
        buttons.grid(row=4, column=0, sticky="e", padx=14, pady=12)
        ttk.Button(buttons, text=self._t("Analyze locally"), command=analyze).pack(side="left", padx=(0, 8))
        ttk.Button(buttons, text=self._t("Close"), command=window.destroy).pack(side="left")
        window.bind("<Escape>", lambda _event: window.destroy())
        window.grab_set()
        make_toplevel_accessible(window, initial_focus=entry)


    def _show_wifi_security_advice(self, tree, nearby, parent) -> None:
        selected = tree.selection()
        if not selected:
            messagebox.showinfo(
                self._t("Select a network"),
                self._t("Select a nearby network first."),
                parent=parent,
            )
            return
        try:
            network = nearby[int(selected[0])]
        except (ValueError, IndexError):
            return
        advice = site_wifi.wifi_security_advice(
            network.authentication, network.encryption
        )
        messagebox.showinfo(
            self._t("Security guidance: {name}").format(name=network.name),
            "\n\n".join(advice) + "\n\n" + self._t(
                "This is guidance from broadcast labels only, not a full security audit."
            ),
            parent=parent,
        )


    def open_authorized_wifi_recovery(self) -> None:
        """Guide an explicitly authorized owner through Wi-Fi credential source discovery."""
        import wifi_recovery

        if not site_wifi.is_supported():
            messagebox.showinfo(
                self._t("Not available here"),
                self._t("Authorized Wi-Fi recovery assistance is currently available on Windows only."),
                parent=self.root,
            )
            return

        window = tk.Toplevel(self.root)
        window.title(self._t("Authorized Wi-Fi Recovery"))
        window.transient(self.root)
        window.geometry("720x610")
        window.minsize(620, 520)
        window.columnconfigure(1, weight=1)
        window.rowconfigure(9, weight=1)

        ttk.Label(
            window, text=self._t("Identify the neighbour's network"),
            font=("Segoe UI", 13, "bold"),
        ).grid(row=0, column=0, columnspan=2, sticky="w", padx=14, pady=(12, 4))
        ttk.Label(
            window,
            text=self._t("Enter any combination of SSID, BSSID and channel. These identify the access point; they do not contain its password."),
            wraplength=680, style="Hint.TLabel",
        ).grid(row=1, column=0, columnspan=2, sticky="ew", padx=14, pady=(0, 10))

        fields = {}
        first_field_entry = None
        for row, (key, label, hint) in enumerate((
            ("ssid", "Network name (SSID)", ""),
            ("bssid", "BSSID", "Example: 10:20:30:40:50:60"),
            ("channel", "Channel", "Example: 36"),
            ("owner", "Owner name / label", ""),
            ("note", "Permission note (optional)", ""),
        ), start=2):
            ttk.Label(window, text=self._t(label)).grid(
                row=row, column=0, sticky="w", padx=14, pady=5)
            value = tk.StringVar()
            entry = ttk.Entry(window, textvariable=value)
            entry.grid(row=row, column=1, sticky="ew", padx=14, pady=5)
            if hint:
                entry.insert(0, hint if key == "bssid" else "")
                if key == "bssid":
                    entry.delete(0, "end")
            fields[key] = value
            if first_field_entry is None:
                first_field_entry = entry

        authorized = tk.BooleanVar(value=False)
        ttk.Checkbutton(
            window,
            text=self._t("The network owner explicitly asked me to help recover access to this network."),
            variable=authorized,
        ).grid(row=7, column=0, columnspan=2, sticky="w", padx=14, pady=(8, 4))

        sources = {
            "phone": tk.BooleanVar(value=False),
            "computer": tk.BooleanVar(value=False),
            "router": tk.BooleanVar(value=False),
            "isp": tk.BooleanVar(value=False),
            "backup": tk.BooleanVar(value=False),
        }
        ttk.Label(
            window, text=self._t("Owner-authorized recovery sources"),
            font=("Segoe UI", 10, "bold"),
        ).grid(row=8, column=0, columnspan=2, sticky="w", padx=14, pady=(8, 2))
        source_frame = ttk.Frame(window)
        source_frame.grid(row=9, column=0, columnspan=2, sticky="nsew", padx=14)
        for col, (key, label) in enumerate((
            ("phone", "Owner's connected phone / QR share"),
            ("computer", "Owner's connected computer"),
            ("router", "Router administration / label"),
            ("isp", "ISP account or provider app"),
            ("backup", "Owner-controlled password backup"),
        )):
            ttk.Checkbutton(
                source_frame, text=self._t(label), variable=sources[key],
            ).grid(row=col, column=0, sticky="w", pady=2)

        credential_retrieved = tk.BooleanVar(value=False)
        connection_verified = tk.BooleanVar(value=False)
        confirmation_frame = ttk.LabelFrame(
            window, text=self._t("Owner confirmation — no password entry required")
        )
        confirmation_frame.grid(
            row=10, column=0, columnspan=2, sticky="ew", padx=14, pady=(8, 2)
        )
        ttk.Checkbutton(
            confirmation_frame,
            text=self._t("The owner confirms they retrieved the password from an authorized source."),
            variable=credential_retrieved,
        ).pack(anchor="w", padx=8, pady=3)
        ttk.Checkbutton(
            confirmation_frame,
            text=self._t("The owner confirms the device successfully connected using that password."),
            variable=connection_verified,
        ).pack(anchor="w", padx=8, pady=3)

        status = tk.StringVar(value=self._t("Waiting for owner authorization."))
        status_label = ttk.Label(
            window, textvariable=status, wraplength=680, justify="left",
            padding=(10, 8), style="Hint.TLabel",
        )
        status_label.grid(row=11, column=0, columnspan=2, sticky="ew", padx=14, pady=(8, 2))
        make_status_readout_focusable(status_label)
        detail = tk.StringVar(
            value=self._t("No passwords are requested, displayed, logged, or saved by this workflow.")
        )
        ttk.Label(
            window, textvariable=detail, wraplength=680, justify="left",
        ).grid(row=12, column=0, columnspan=2, sticky="ew", padx=14, pady=4)

        buttons = ttk.Frame(window)
        buttons.grid(row=13, column=0, columnspan=2, sticky="e", padx=14, pady=12)
        check_button = ttk.Button(buttons, text=self._t("Identify network & check sources"))
        check_button.pack(side="left", padx=(0, 8))
        ttk.Button(buttons, text=self._t("Close"), command=window.destroy).pack(side="left")

        def check_sources() -> None:
            try:
                target = wifi_recovery.WifiRecoveryTarget(
                    ssid=fields["ssid"].get(),
                    bssid=fields["bssid"].get(),
                    channel=fields["channel"].get(),
                ).normalized()
                session = wifi_recovery.RecoverySession(
                    target=target,
                    owner_name=fields["owner"].get(),
                    owner_authorized=authorized.get(),
                    authorization_note=fields["note"].get(),
                )
            except ValueError as error:
                messagebox.showwarning(self._t("Check recovery details"), str(error), parent=window)
                return

            check_button.configure(state="disabled")
            status.set(self._t("Scanning nearby network metadata…"))
            detail.set(self._t("Checking this computer's saved-profile names; no key material is read."))

            def inspect_sources():
                return site_wifi.scan_nearby_networks(), site_wifi.list_profile_names()

            future = self.executor.submit(inspect_sources)

            def poll() -> None:
                if not window.winfo_exists():
                    return
                if not future.done():
                    self.root.after(150, poll)
                    return
                check_button.configure(state="normal")
                try:
                    nearby, saved_names = future.result()
                    matches = wifi_recovery.match_nearby_target(target, nearby)
                    local_status = wifi_recovery.local_profile_source_status(target, saved_names)
                except Exception as error:
                    status.set(self._t("Recovery unavailable: {reason}").format(reason=error))
                    detail.set(self._t("The scan failed. No connection or password attempt was made."))
                    return

                owner_sources = [key for key, value in sources.items() if value.get()]
                session.source_status["this_computer"] = local_status
                session.source_status["owner_sources_selected"] = ", ".join(owner_sources)
                current = wifi_recovery.recovery_status(
                    authorized=session.owner_authorized,
                    match_count=len(matches),
                    # A checked source is only a possible source, not proof of retrieval.
                    source_available=False,
                    credential_retrieved_by_owner=credential_retrieved.get(),
                    connection_verified_by_owner=connection_verified.get(),
                )
                if current == wifi_recovery.RecoveryStatus.TARGET_NOT_FOUND:
                    status.set(self._t("Target not found nearby. Check the SSID, BSSID and channel."))
                elif current == wifi_recovery.RecoveryStatus.TARGET_AMBIGUOUS:
                    status.set(self._t("Multiple matching access points found. Add the exact BSSID."))
                elif current == wifi_recovery.RecoveryStatus.SOURCE_REQUIRED:
                    status.set(self._t("Network identified. The owner must retrieve the password from an authorized source; selecting a source is not enough."))
                elif current == wifi_recovery.RecoveryStatus.VERIFICATION_REQUIRED:
                    status.set(self._t("Owner confirms the password was retrieved. The owner must test the connection on their own device."))
                elif current == wifi_recovery.RecoveryStatus.VERIFIED:
                    status.set(self._t("Owner confirms the device connected successfully. This is an owner-reported result, not an independent app test."))
                else:
                    status.set(self._t("Network identified: {count} matching access point(s).").format(count=len(matches)))
                match_lines = [
                    f"{item.ssid} | BSSID: {item.bssid or self._t('Unknown')} | "
                    f"Channel: {item.channel or self._t('Unknown')} | "
                    f"{item.authentication or self._t('Security unknown')}"
                    for item in matches
                ]
                source_lines = [
                    self._t("This computer: {status}").format(status=local_status),
                    self._t("Potential owner-selected sources (not yet checked): {sources}").format(
                        sources=", ".join(owner_sources) if owner_sources
                        else self._t("None selected")),
                    self._t("Phone, router and ISP sources must be opened by the owner; this app does not sign in to them automatically."),
                    self._t("Owner confirms password retrieved: {value}").format(
                        value=self._t("Yes") if credential_retrieved.get() else self._t("No")),
                    self._t("Owner confirms connection tested: {value}").format(
                        value=self._t("Yes") if connection_verified.get() else self._t("No")),
                    self._t("These are owner-reported confirmations only. The app does not receive or store the password and does not attempt a connection."),
                ]
                detail.set("\n".join(match_lines + source_lines))
            self.root.after(150, poll)

        check_button.configure(command=check_sources)
        window.bind("<Escape>", lambda _event: window.destroy())
        window.grab_set()
        make_toplevel_accessible(window, initial_focus=first_field_entry)


    def open_wifi_diagnostics(self) -> None:
        """Show read-only Wi-Fi link, signal, channel observations and advice."""
        import wifi_diagnostics

        if not site_wifi.is_supported():
            messagebox.showinfo(
                self._t("Not available here"),
                self._t("Wi-Fi Diagnostics is currently available on Windows only."),
                parent=self.root,
            )
            return

        window = tk.Toplevel(self.root)
        window.title(self._t("Wi-Fi Diagnostics & Troubleshooting"))
        window.transient(self.root)
        window.geometry("720x560")
        window.minsize(560, 420)
        window.columnconfigure(0, weight=1)
        window.rowconfigure(1, weight=1)

        ttk.Label(
            window, text=self._t("Connection health and practical troubleshooting"),
            font=("Segoe UI", 13, "bold"),
        ).grid(row=0, column=0, sticky="w", padx=14, pady=(12, 6))

        report = tk.Text(window, wrap="word", height=20, padx=12, pady=10)
        report.grid(row=1, column=0, sticky="nsew", padx=14, pady=6)
        report.configure(state="disabled")

        status = tk.StringVar(value=self._t("Ready to inspect this connection."))
        ttk.Label(window, textvariable=status, style="Hint.TLabel").grid(
            row=2, column=0, sticky="ew", padx=14, pady=4
        )
        buttons = ttk.Frame(window)
        buttons.grid(row=3, column=0, sticky="e", padx=14, pady=12)
        refresh_button = ttk.Button(buttons, text=self._t("Run diagnostics"))
        refresh_button.pack(side="left", padx=(0, 8))
        ttk.Button(buttons, text=self._t("Close"), command=window.destroy).pack(side="left")

        def show_report(value: str) -> None:
            report.configure(state="normal")
            report.delete("1.0", "end")
            report.insert("1.0", value)
            report.configure(state="disabled")

        def run_diagnostics() -> None:
            refresh_button.configure(state="disabled")
            status.set(self._t("Reading Wi-Fi link and nearby broadcast metadata…"))

            def collect():
                overview = site_wifi.get_network_overview()
                # Read broadcast metadata only; do not inspect saved key material.
                names = [item.name for item in overview.networks]
                nearby = site_wifi.scan_broadcast_networks(saved_profile_names=names)
                return overview, nearby

            future = self.executor.submit(collect)

            def poll() -> None:
                if not window.winfo_exists():
                    return
                if not future.done():
                    self.root.after(150, poll)
                    return
                refresh_button.configure(state="normal")
                try:
                    overview, nearby = future.result()
                    lines = wifi_diagnostics.build_diagnostics(overview, nearby)
                    show_report("\n\n".join(self._t(line) for line in lines))
                    status.set(self._t("Diagnostics complete. Recommendations are advisory."))
                except Exception as error:
                    status.set(self._t("Diagnostics could not complete."))
                    show_report(self._t("Could not read Wi-Fi information: {reason}").format(reason=error))

            self.root.after(150, poll)

        refresh_button.configure(command=run_diagnostics)
        window.bind("<Escape>", lambda _event: window.destroy())
        window.grab_set()
        make_toplevel_accessible(window, initial_focus=refresh_button)
        run_diagnostics()



    def open_wifi_stability_monitor(self) -> None:
        """Monitor this PC's Wi-Fi connection stability in memory while open."""
        import wifi_stability

        if not site_wifi.is_supported():
            messagebox.showinfo(
                self._t("Not available here"),
                self._t("Wi-Fi Stability Monitor is currently available on Windows only."),
                parent=self.root,
            )
            return

        window = tk.Toplevel(self.root)
        window.title(self._t("Wi-Fi Connection Stability Monitor"))
        window.transient(self.root)
        window.geometry("700x500")
        window.minsize(540, 380)
        window.columnconfigure(0, weight=1)
        window.rowconfigure(2, weight=1)

        ttk.Label(
            window, text=self._t("Live connection stability"),
            font=("Segoe UI", 13, "bold"),
        ).grid(row=0, column=0, sticky="w", padx=14, pady=(12, 4))
        status = tk.StringVar(value=self._t("Monitoring is stopped. Press Start to begin."))
        ttk.Label(window, textvariable=status, style="Hint.TLabel").grid(
            row=1, column=0, sticky="ew", padx=14, pady=4
        )
        report = tk.Text(window, wrap="word", padx=10, pady=8, height=18)
        report.grid(row=2, column=0, sticky="nsew", padx=14, pady=6)
        report.configure(state="disabled")

        controls = ttk.Frame(window)
        controls.grid(row=4, column=0, sticky="e", padx=14, pady=12)
        start_button = ttk.Button(controls, text=self._t("Start monitoring"))
        start_button.pack(side="left", padx=(0, 8))
        ttk.Button(controls, text=self._t("Close"), command=window.destroy).pack(side="left")

        monitor = wifi_stability.WifiStabilityMonitor(max_samples=60)
        running = False
        in_flight = False
        closed = False

        def render() -> None:
            lines = monitor.report_lines()
            report.configure(state="normal")
            report.delete("1.0", "end")
            report.insert("1.0", "\n".join(self._t(line) for line in lines))
            report.configure(state="disabled")

        def poll_again() -> None:
            nonlocal in_flight
            if closed or not running or in_flight or not window.winfo_exists():
                return
            in_flight = True
            status.set(self._t("Sampling this computer's Wi-Fi link…"))
            future = self.executor.submit(site_wifi.get_network_overview)

            def finish() -> None:
                nonlocal in_flight
                if closed or not window.winfo_exists():
                    return
                if not future.done():
                    self.root.after(150, finish)
                    return
                in_flight = False
                try:
                    overview = future.result()
                    monitor.observe(overview)
                    render()
                    status.set(self._t("Monitoring active · {count} samples").format(
                        count=monitor.sample_count
                    ))
                except Exception as error:
                    status.set(self._t("Sample failed: {reason}").format(reason=error))
                if running and not closed:
                    window.after(15000, poll_again)

            window.after(150, finish)

        def toggle() -> None:
            nonlocal running
            running = not running
            if running:
                start_button.configure(text=self._t("Pause monitoring"))
                poll_again()
            else:
                start_button.configure(text=self._t("Resume monitoring"))
                status.set(self._t("Monitoring paused. Samples remain only in this window."))

        def close_monitor() -> None:
            nonlocal running, closed
            running = False
            closed = True
            window.destroy()

        start_button.configure(command=toggle)
        window.protocol("WM_DELETE_WINDOW", close_monitor)
        window.bind("<Escape>", lambda _event: close_monitor())
        window.grab_set()
        make_toplevel_accessible(window, initial_focus=start_button, close=close_monitor)


    def open_wifi_channel_planner(self) -> None:
        """Recommend less-observed Wi-Fi channels from nearby broadcast metadata."""
        import wifi_channel_planner

        if not site_wifi.is_supported():
            messagebox.showinfo(
                self._t("Not available here"),
                self._t("Wi-Fi Channel Planner is currently available on Windows only."),
                parent=self.root,
            )
            return

        window = tk.Toplevel(self.root)
        window.title(self._t("Wi-Fi Channel Planner"))
        window.transient(self.root)
        window.geometry("720x540")
        window.minsize(560, 420)
        window.columnconfigure(0, weight=1)
        window.rowconfigure(1, weight=1)

        ttk.Label(
            window, text=self._t("Choose a clearer Wi-Fi channel"),
            font=("Segoe UI", 13, "bold"),
        ).grid(row=0, column=0, sticky="w", padx=14, pady=(12, 6))
        report = tk.Text(window, wrap="word", padx=12, pady=10, height=20)
        report.grid(row=1, column=0, sticky="nsew", padx=14, pady=6)
        report.configure(state="disabled")
        status = tk.StringVar(value=self._t("Ready to scan nearby Wi-Fi broadcasts."))
        ttk.Label(window, textvariable=status, style="Hint.TLabel").grid(
            row=2, column=0, sticky="ew", padx=14, pady=4
        )
        buttons = ttk.Frame(window)
        buttons.grid(row=3, column=0, sticky="e", padx=14, pady=12)
        scan_button = ttk.Button(buttons, text=self._t("Scan and plan"))
        scan_button.pack(side="left", padx=(0, 8))
        ttk.Button(buttons, text=self._t("Close"), command=window.destroy).pack(side="left")

        def show_report(value: str) -> None:
            report.configure(state="normal")
            report.delete("1.0", "end")
            report.insert("1.0", value)
            report.configure(state="disabled")

        def scan() -> None:
            scan_button.configure(state="disabled")
            status.set(self._t("Reading nearby broadcast channels…"))

            def collect():
                return site_wifi.scan_broadcast_networks()

            future = self.executor.submit(collect)

            def poll() -> None:
                if not window.winfo_exists():
                    return
                if not future.done():
                    self.root.after(150, poll)
                    return
                scan_button.configure(state="normal")
                try:
                    nearby = future.result()
                    lines = wifi_channel_planner.build_channel_plan(nearby)
                    show_report("\n\n".join(self._t(line) for line in lines))
                    status.set(self._t("Scan complete. Recommendations are based on visible broadcasts only."))
                except Exception as error:
                    status.set(self._t("Channel planning could not complete."))
                    show_report(self._t("Could not scan nearby Wi-Fi channels: {reason}").format(reason=error))

            self.root.after(150, poll)

        scan_button.configure(command=scan)
        window.bind("<Escape>", lambda _event: window.destroy())
        window.grab_set()
        make_toplevel_accessible(window, initial_focus=scan_button)
        scan()


    def open_wifi_internet_health_check(self) -> None:
        """Check DNS and public endpoint reachability without blocking the UI."""
        import wifi_internet_health

        if not site_wifi.is_supported():
            messagebox.showinfo(
                self._t("Not available here"),
                self._t("Wi-Fi Internet Health Check is currently available on Windows only."),
                parent=self.root,
            )
            return

        window = tk.Toplevel(self.root)
        window.title(self._t("Wi-Fi Internet Health Check"))
        window.transient(self.root)
        window.geometry("700x500")
        window.minsize(540, 380)
        window.columnconfigure(0, weight=1)
        window.rowconfigure(1, weight=1)

        ttk.Label(
            window, text=self._t("Check DNS and internet reachability"),
            font=("Segoe UI", 13, "bold"),
        ).grid(row=0, column=0, sticky="w", padx=14, pady=(12, 6))
        report = tk.Text(window, wrap="word", padx=12, pady=10, height=18)
        report.grid(row=1, column=0, sticky="nsew", padx=14, pady=6)
        report.configure(state="disabled")
        status = tk.StringVar(value=self._t("Ready to run a read-only connection check."))
        ttk.Label(window, textvariable=status, style="Hint.TLabel").grid(
            row=2, column=0, sticky="ew", padx=14, pady=4
        )
        buttons = ttk.Frame(window)
        buttons.grid(row=3, column=0, sticky="e", padx=14, pady=12)
        run_button = ttk.Button(buttons, text=self._t("Run health check"))
        run_button.pack(side="left", padx=(0, 8))
        ttk.Button(buttons, text=self._t("Close"), command=window.destroy).pack(side="left")

        def show_report(value: str) -> None:
            report.configure(state="normal")
            report.delete("1.0", "end")
            report.insert("1.0", value)
            report.configure(state="disabled")

        def run_check() -> None:
            run_button.configure(state="disabled")
            status.set(self._t("Checking Wi-Fi connection, DNS and internet endpoint…"))

            def collect():
                overview = site_wifi.get_network_overview()
                return wifi_internet_health.run_checks(
                    connected=str(overview.state).casefold() == "connected"
                )

            future = self.executor.submit(collect)

            def poll() -> None:
                if not window.winfo_exists():
                    return
                if not future.done():
                    self.root.after(150, poll)
                    return
                run_button.configure(state="normal")
                try:
                    result = future.result()
                    lines = wifi_internet_health.build_report(result)
                    show_report("\n\n".join(self._t(line) for line in lines))
                    status.set(self._t("Check complete. Results are advisory."))
                except Exception as error:
                    status.set(self._t("Health check could not complete."))
                    show_report(self._t("Could not check this connection: {reason}").format(reason=error))

            self.root.after(150, poll)

        run_button.configure(command=run_check)
        window.bind("<Escape>", lambda _event: window.destroy())
        window.grab_set()
        make_toplevel_accessible(window, initial_focus=run_button)
        run_check()

    
    def open_wifi_speed_latency_monitor(self) -> None:
        """Run a user-approved, bounded internet speed and latency test."""
        import wifi_speed_monitor
        import wifi_quality_history

        if not site_wifi.is_supported():
            messagebox.showinfo(
                self._t("Not available here"),
                self._t("Wi-Fi Speed & Latency Monitor is currently available on Windows only."),
                parent=self.root,
            )
            return

        approved = messagebox.askyesno(
            self._t("Internet speed test"),
            self._t(
                "This test sends about 4.5 MiB to and from Cloudflare's public speed-test service "
                "(up to 4 MiB download and 0.5 MiB upload), and sends five ping requests. "
                "Continue?"
            ),
            parent=self.root,
        )
        if not approved:
            return

        window = tk.Toplevel(self.root)
        window.title(self._t("Wi-Fi Speed & Latency Monitor"))
        window.transient(self.root)
        window.geometry("720x540")
        window.minsize(560, 420)
        window.columnconfigure(0, weight=1)
        window.rowconfigure(1, weight=1)

        ttk.Label(
            window, text=self._t("Internet speed, ping, jitter and packet loss"),
            font=("Segoe UI", 13, "bold"),
        ).grid(row=0, column=0, sticky="w", padx=14, pady=(12, 6))
        report = tk.Text(window, wrap="word", padx=12, pady=10, height=20)
        report.grid(row=1, column=0, sticky="nsew", padx=14, pady=6)
        report.configure(state="disabled")
        status = tk.StringVar(value=self._t("Preparing a capped speed test…"))
        ttk.Label(window, textvariable=status, style="Hint.TLabel").grid(
            row=2, column=0, sticky="ew", padx=14, pady=4
        )
        buttons = ttk.Frame(window)
        buttons.grid(row=3, column=0, sticky="e", padx=14, pady=12)
        run_button = ttk.Button(buttons, text=self._t("Run again"))
        run_button.pack(side="left", padx=(0, 8))
        history_button = ttk.Button(buttons, text=self._t("View history"))
        history_button.pack(side="left", padx=(0, 8))
        ttk.Button(buttons, text=self._t("Close"), command=window.destroy).pack(side="left")

        def show_report(value: str) -> None:
            report.configure(state="normal")
            report.delete("1.0", "end")
            report.insert("1.0", value)
            report.configure(state="disabled")

        def run_test() -> None:
            run_button.configure(state="disabled")
            status.set(self._t("Measuring ping, download and upload speed…"))

            def collect():
                overview = site_wifi.get_network_overview()
                connected = str(overview.state).casefold() == "connected"
                return wifi_speed_monitor.run_speed_test(connected=connected)

            future = self.executor.submit(collect)

            def poll() -> None:
                if not window.winfo_exists():
                    return
                if not future.done():
                    self.root.after(150, poll)
                    return
                run_button.configure(state="normal")
                try:
                    result = future.result()
                    lines = wifi_speed_monitor.build_report(result)
                    show_report("\n\n".join(self._t(line) for line in lines))
                    if result.get("status") in {"complete", "partial"}:
                        saved = wifi_quality_history.save_record(result)
                        status.set(self._t("Measurement complete. Aggregate results saved locally; {count} records retained.").format(count=len(saved)))
                    else:
                        status.set(self._t("Measurement complete. No usable measurement was available to save."))
                except Exception as error:
                    status.set(self._t("Speed test could not complete."))
                    show_report(self._t("Could not measure this connection: {reason}").format(reason=error))

            self.root.after(150, poll)

        def show_history() -> None:
            records = wifi_quality_history.load_history()
            lines = wifi_quality_history.build_report(records)
            messagebox.showinfo(
                self._t("Wi-Fi Quality History"),
                "\n\n".join(self._t(line) for line in lines),
                parent=window,
            )

        run_button.configure(command=run_test)
        history_button.configure(command=show_history)
        window.bind("<Escape>", lambda _event: window.destroy())
        window.grab_set()
        make_toplevel_accessible(window, initial_focus=run_button)
        run_test()

    
    def open_wifi_device_inventory(self) -> None:
        """Show devices already observed in this PC's local ARP cache."""
        import wifi_device_inventory
        if not site_wifi.is_supported():
            messagebox.showinfo(self._t("Not available here"),self._t("Local Network Device Inventory is currently available on Windows only."),parent=self.root)
            return
        if not messagebox.askyesno(self._t("Local device inventory"),self._t("Read this computer's existing ARP cache? This does not probe or contact other devices."),parent=self.root):
            return
        window=tk.Toplevel(self.root); window.title(self._t("Local Network Device Inventory")); window.transient(self.root); window.geometry("760x520"); window.minsize(560,400); window.columnconfigure(0,weight=1); window.rowconfigure(1,weight=1)
        ttk.Label(window,text=self._t("Recently observed local network devices"),font=("Segoe UI",13,"bold")).grid(row=0,column=0,sticky="w",padx=14,pady=(12,6))
        report=tk.Text(window,wrap="word",padx=12,pady=10); report.grid(row=1,column=0,sticky="nsew",padx=14,pady=6); report.configure(state="disabled")
        status=tk.StringVar(value=self._t("Reading local ARP cache…")); ttk.Label(window,textvariable=status,style="Hint.TLabel").grid(row=2,column=0,sticky="ew",padx=14,pady=4)
        bar=ttk.Frame(window); bar.grid(row=3,column=0,sticky="e",padx=14,pady=12); refresh=ttk.Button(bar,text=self._t("Refresh")); refresh.pack(side="left",padx=(0,8)); ttk.Button(bar,text=self._t("Close"),command=window.destroy).pack(side="left")
        def show(value):
            report.configure(state="normal"); report.delete("1.0","end"); report.insert("1.0",value); report.configure(state="disabled")
        def load():
            refresh.configure(state="disabled"); status.set(self._t("Reading recently observed devices…")); future=self.executor.submit(wifi_device_inventory.read_local_arp_cache)
            def poll():
                if not window.winfo_exists(): return
                if not future.done(): self.root.after(150,poll); return
                refresh.configure(state="normal")
                try:
                    devices=future.result(); show("\n\n".join(self._t(x) for x in wifi_device_inventory.build_report(devices))); status.set(self._t("Snapshot complete; only local ARP-cache entries are shown."))
                except Exception as error:
                    status.set(self._t("Device inventory could not complete.")); show(self._t("Could not read local device list: {reason}").format(reason=error))
            self.root.after(150,poll)
        refresh.configure(command=load); window.bind("<Escape>",lambda _e:window.destroy()); window.grab_set(); make_toplevel_accessible(window, initial_focus=refresh); load()


    def open_wifi_data_usage_monitor(self) -> None:
        """Show read-only local adapter byte totals and short-term rates."""
        import time
        import wifi_data_usage

        if not site_wifi.is_supported():
            messagebox.showinfo(
                self._t("Not available here"),
                self._t("Wi-Fi Data Usage Monitor is currently available on Windows only."),
                parent=self.root,
            )
            return

        window = tk.Toplevel(self.root)
        window.title(self._t("Wi-Fi Data Usage Monitor"))
        window.transient(self.root)
        window.geometry("760x520")
        window.minsize(560, 400)
        window.columnconfigure(0, weight=1)
        window.rowconfigure(1, weight=1)

        ttk.Label(
            window, text=self._t("Live data usage by network adapter"),
            font=("Segoe UI", 13, "bold"),
        ).grid(row=0, column=0, sticky="w", padx=14, pady=(12, 6))
        report = tk.Text(window, wrap="word", padx=12, pady=10)
        report.grid(row=1, column=0, sticky="nsew", padx=14, pady=6)
        report.configure(state="disabled")
        status = tk.StringVar(value=self._t("Press Start to read local adapter counters."))
        ttk.Label(window, textvariable=status, style="Hint.TLabel").grid(
            row=2, column=0, sticky="ew", padx=14, pady=4
        )
        controls = ttk.Frame(window)
        controls.grid(row=3, column=0, sticky="e", padx=14, pady=12)
        start = ttk.Button(controls, text=self._t("Start monitoring"))
        start.pack(side="left", padx=(0, 8))
        stop = ttk.Button(controls, text=self._t("Stop"), state="disabled")
        stop.pack(side="left", padx=(0, 8))
        ttk.Button(controls, text=self._t("Close"), command=window.destroy).pack(side="left")

        previous = {"rows": None, "time": None}
        running = {"value": False}

        def show(value: str) -> None:
            report.configure(state="normal")
            report.delete("1.0", "end")
            report.insert("1.0", value)
            report.configure(state="disabled")

        def poll_result(future) -> None:
            if not window.winfo_exists():
                return
            if not future.done():
                self.root.after(150, lambda: poll_result(future))
                return
            try:
                rows = future.result()
                now = time.monotonic()
                rates = {}
                if previous["rows"] is not None:
                    rates = wifi_data_usage.calculate_rates(
                        previous["rows"], rows, now - previous["time"]
                    )
                previous["rows"], previous["time"] = rows, now
                show("\n\n".join(self._t(line) for line in wifi_data_usage.build_report(rows, rates)))
                status.set(self._t("Sampling local adapter counters every 2 seconds."))
            except Exception as error:
                status.set(self._t("Could not read adapter counters."))
                show(self._t("Data usage monitoring failed: {reason}").format(reason=error))
                running["value"] = False
                start.configure(state="normal")
                stop.configure(state="disabled")
                return
            if running["value"] and window.winfo_exists():
                self.root.after(2000, sample)

        def sample() -> None:
            if not running["value"] or not window.winfo_exists():
                return
            future = self.executor.submit(wifi_data_usage.read_adapter_counters)
            poll_result(future)

        def begin() -> None:
            if running["value"]:
                return
            running["value"] = True
            previous["rows"], previous["time"] = None, None
            start.configure(state="disabled")
            stop.configure(state="normal")
            status.set(self._t("Taking the first local counter sample…"))
            sample()

        def halt() -> None:
            running["value"] = False
            start.configure(state="normal")
            stop.configure(state="disabled")
            status.set(self._t("Monitoring stopped. No history was saved."))

        start.configure(command=begin)
        stop.configure(command=halt)
        window.bind("<Escape>", lambda _event: window.destroy())
        window.grab_set()
        make_toplevel_accessible(window, initial_focus=start)


    def open_wifi_security_audit(self) -> None:
        """Assess saved/current Wi-Fi security metadata without reading passwords."""
        import wifi_security_audit

        if not site_wifi.is_supported():
            messagebox.showinfo(
                self._t("Not available here"),
                self._t("Wi-Fi Security Audit is currently available on Windows only."),
                parent=self.root,
            )
            return

        window = tk.Toplevel(self.root)
        window.title(self._t("Wi-Fi Security Audit"))
        window.transient(self.root)
        window.geometry("780x540")
        window.minsize(580, 420)
        window.columnconfigure(0, weight=1)
        window.rowconfigure(1, weight=1)
        ttk.Label(
            window, text=self._t("Review Wi-Fi authentication and encryption"),
            font=("Segoe UI", 13, "bold"),
        ).grid(row=0, column=0, sticky="w", padx=14, pady=(12, 6))
        report = tk.Text(window, wrap="word", padx=12, pady=10)
        report.grid(row=1, column=0, sticky="nsew", padx=14, pady=6)
        report.configure(state="disabled")
        status = tk.StringVar(value=self._t("Checking saved profile metadata…"))
        ttk.Label(window, textvariable=status, style="Hint.TLabel").grid(
            row=2, column=0, sticky="ew", padx=14, pady=4
        )
        controls = ttk.Frame(window)
        controls.grid(row=3, column=0, sticky="e", padx=14, pady=12)

        def show(value: str) -> None:
            report.configure(state="normal")
            report.delete("1.0", "end")
            report.insert("1.0", value)
            report.configure(state="disabled")

        def load() -> None:
            status.set(self._t("Reading Wi-Fi security metadata in the background…"))
            refresh.configure(state="disabled")
            future = self.executor.submit(site_wifi.get_network_overview)

            def poll() -> None:
                if not window.winfo_exists():
                    return
                if not future.done():
                    self.root.after(150, poll)
                    return
                try:
                    overview = future.result()
                    findings = wifi_security_audit.audit_overview(overview)
                    lines = wifi_security_audit.build_report(findings)
                    show("\n\n".join(self._t(line) for line in lines))
                    status.set(self._t("Audit complete. No password material was accessed."))
                except Exception as error:
                    show(self._t("Could not complete Wi-Fi security audit: {reason}").format(reason=error))
                    status.set(self._t("Audit could not complete."))
                finally:
                    if window.winfo_exists():
                        refresh.configure(state="normal")
            poll()

        refresh = ttk.Button(controls, text=self._t("Refresh"), command=load)
        refresh.pack(side="left", padx=(0, 8))
        ttk.Button(controls, text=self._t("Close"), command=window.destroy).pack(side="left")
        window.bind("<Escape>", lambda _event: window.destroy())
        window.grab_set()
        make_toplevel_accessible(window, initial_focus=refresh)
        load()


    def open_wifi_adapter_health(self) -> None:
        """Display read-only physical adapter and signed-driver details."""
        import wifi_adapter_health

        if not site_wifi.is_supported():
            messagebox.showinfo(
                self._t("Not available here"),
                self._t("Adapter and driver details are currently available on Windows only."),
                parent=self.root,
            )
            return

        window = tk.Toplevel(self.root)
        window.title(self._t("Wi-Fi Adapter & Driver Health"))
        window.transient(self.root)
        window.geometry("780x540")
        window.minsize(580, 420)
        window.columnconfigure(0, weight=1)
        window.rowconfigure(1, weight=1)
        ttk.Label(
            window, text=self._t("Local network adapter and driver information"),
            font=("Segoe UI", 13, "bold"),
        ).grid(row=0, column=0, sticky="w", padx=14, pady=(12, 6))
        report = tk.Text(window, wrap="word", padx=12, pady=10)
        report.grid(row=1, column=0, sticky="nsew", padx=14, pady=6)
        report.configure(state="disabled")
        status = tk.StringVar(value=self._t("Reading adapter details…"))
        ttk.Label(window, textvariable=status, style="Hint.TLabel").grid(
            row=2, column=0, sticky="ew", padx=14, pady=4
        )
        controls = ttk.Frame(window)
        controls.grid(row=3, column=0, sticky="e", padx=14, pady=12)

        def show(value: str) -> None:
            report.configure(state="normal")
            report.delete("1.0", "end")
            report.insert("1.0", value)
            report.configure(state="disabled")

        def load() -> None:
            refresh.configure(state="disabled")
            status.set(self._t("Reading local adapter and signed-driver metadata in the background…"))
            future = self.executor.submit(wifi_adapter_health.read_adapter_inventory)

            def poll() -> None:
                if not window.winfo_exists():
                    return
                if not future.done():
                    self.root.after(150, poll)
                    return
                try:
                    lines = wifi_adapter_health.build_report(future.result())
                    show("\n\n".join(self._t(line) for line in lines))
                    status.set(self._t("Adapter report ready. No settings were changed."))
                except Exception as error:
                    show(self._t("Could not read adapter details: {reason}").format(reason=error))
                    status.set(self._t("Adapter details could not be read."))
                finally:
                    if window.winfo_exists():
                        refresh.configure(state="normal")
            poll()

        refresh = ttk.Button(controls, text=self._t("Refresh"), command=load)
        refresh.pack(side="left", padx=(0, 8))
        ttk.Button(controls, text=self._t("Close"), command=window.destroy).pack(side="left")
        window.bind("<Escape>", lambda _event: window.destroy())
        window.grab_set()
        make_toplevel_accessible(window, initial_focus=refresh)
        load()



    def open_wifi_evil_twin_detection(self) -> None:
        """Passively compare nearby access points with a user-trusted baseline."""
        import wifi_evil_twin_detection as detector

        if not site_wifi.is_supported():
            messagebox.showinfo(
                self._t("Not available here"),
                self._t("Evil Twin Wi-Fi Detection is currently available on Windows only."),
                parent=self.root,
            )
            return

        window = tk.Toplevel(self.root)
        window.title(self._t("Evil Twin Wi-Fi Detection"))
        window.transient(self.root)
        window.geometry("900x560")
        window.minsize(680, 440)
        window.columnconfigure(0, weight=1)
        window.rowconfigure(2, weight=1)

        ttk.Label(
            window, text=self._t("Compare nearby access points with networks you trust"),
            font=("Segoe UI", 13, "bold"),
        ).grid(row=0, column=0, sticky="w", padx=14, pady=(12, 4))
        ttk.Label(
            window,
            text=self._t("Passive warnings only. An unfamiliar access point may be a legitimate mesh node or extender; it is not proof of an attack."),
            wraplength=850, style="Hint.TLabel",
        ).grid(row=1, column=0, sticky="ew", padx=14, pady=(0, 8))

        choices = tk.StringVar()
        network_picker = ttk.Combobox(window, textvariable=choices, state="readonly", width=55)
        network_picker.grid(row=2, column=0, sticky="new", padx=14, pady=(0, 6))
        report = tk.Text(window, wrap="word", padx=12, pady=10)
        report.grid(row=3, column=0, sticky="nsew", padx=14, pady=6)
        window.rowconfigure(3, weight=1)
        report.configure(state="disabled")
        status = tk.StringVar(value=self._t("Ready to scan nearby Wi-Fi broadcasts."))
        ttk.Label(window, textvariable=status, style="Hint.TLabel").grid(
            row=4, column=0, sticky="ew", padx=14, pady=4
        )
        controls = ttk.Frame(window)
        controls.grid(row=5, column=0, sticky="e", padx=14, pady=12)
        scan_button = ttk.Button(controls, text=self._t("Scan"))
        scan_button.pack(side="left", padx=(0, 8))
        trust_button = ttk.Button(controls, text=self._t("Trust selected network"), state="disabled")
        trust_button.pack(side="left", padx=(0, 8))
        ttk.Button(controls, text=self._t("Close"), command=window.destroy).pack(side="left")
        state = {"networks": []}

        def show(value):
            report.configure(state="normal")
            report.delete("1.0", "end")
            report.insert("1.0", value)
            report.configure(state="disabled")

        def scan():
            scan_button.configure(state="disabled")
            trust_button.configure(state="disabled")
            status.set(self._t("Reading nearby broadcast metadata…"))

            def collect():
                networks = site_wifi.scan_broadcast_networks()
                trusted = detector.load_trusted_networks()
                return networks, detector.analyze(networks, trusted)

            future = self.executor.submit(collect)

            def poll():
                if not window.winfo_exists():
                    return
                if not future.done():
                    self.root.after(150, poll)
                    return
                scan_button.configure(state="normal")
                try:
                    networks, findings = future.result()
                    state["networks"] = networks
                    labels = [f"{item.name} ({', '.join(item.bssids) or 'BSSID unavailable'})" for item in networks]
                    network_picker.configure(values=labels)
                    if labels:
                        network_picker.current(0)
                    if networks:
                        report_lines = detector.build_report(findings)
                        status.set(self._t("Scan complete · {count} access points found. Review warnings; this tool cannot prove a network is malicious.").format(count=len(networks)))
                    else:
                        report_lines = [
                            self._t("Windows completed the scan but reported no nearby access points."),
                            self._t("Check that Wi-Fi is enabled, Airplane mode is off, and the adapter is working. Try again near your router."),
                            self._t("If Windows Settings can see networks but this report cannot, update the Wi-Fi adapter driver."),
                        ]
                        status.set(self._t("Scan complete · no access points reported."))
                    show("\n\n".join(report_lines))
                    trust_button.configure(state="normal" if networks else "disabled")
                except Exception as error:
                    status.set(self._t("Wi-Fi scan could not complete."))
                    show(self._t("Could not inspect nearby Wi-Fi broadcasts: {reason}").format(reason=error))

            self.root.after(150, poll)

        def trust_selected():
            index = network_picker.current()
            if index < 0 or index >= len(state["networks"]):
                return
            network = state["networks"][index]
            if network.hidden or not network.bssids:
                messagebox.showwarning(
                    self._t("Cannot trust this entry"),
                    self._t("A visible network name and valid BSSID are required."),
                    parent=window,
                )
                return
            approved = messagebox.askyesno(
                self._t("Trust this Wi-Fi network?"),
                self._t("Save the selected network, '{name}', as trusted? Only continue if you control or independently verified it.").format(name=network.name),
                parent=window,
            )
            if not approved:
                return
            try:
                detector.trust_network(network)
                status.set(self._t("Trusted baseline saved locally. Scanning again…"))
                scan()
            except Exception as error:
                messagebox.showerror(self._t("Could not save trusted network"), str(error), parent=window)

        scan_button.configure(command=scan)
        trust_button.configure(command=trust_selected)
        window.bind("<Escape>", lambda _event: window.destroy())
        window.grab_set()
        make_toplevel_accessible(window, initial_focus=scan_button)
        scan()




    def open_wifi_device_change_alerts(self) -> None:
        """Compare two manually captured snapshots of this PC's ARP cache."""
        import wifi_device_inventory
        import wifi_device_change_alerts as change_alerts

        window = tk.Toplevel(self.root)
        window.title(self._t("Local Network Device Change Alerts"))
        window.transient(self.root)
        window.geometry("820x540")
        window.minsize(620, 420)
        window.columnconfigure(0, weight=1)
        window.rowconfigure(1, weight=1)

        ttk.Label(
            window,
            text=self._t("Compare local network device snapshots"),
            font=("Segoe UI", 13, "bold"),
        ).grid(row=0, column=0, sticky="w", padx=14, pady=(12, 4))
        ttk.Label(
            window,
            text=self._t(
                "This reads only this PC's existing ARP cache. A new entry is not proof of an intruder, and missing entries may simply be sleeping or unobserved devices."
            ),
            wraplength=780,
            style="Hint.TLabel",
        ).grid(row=0, column=0, sticky="ew", padx=14, pady=(42, 8))

        report = tk.Text(window, wrap="word", padx=12, pady=10)
        report.grid(row=1, column=0, sticky="nsew", padx=14, pady=6)
        report.configure(state="disabled")
        status = tk.StringVar(value=self._t("Capture a baseline to begin."))
        ttk.Label(window, textvariable=status, style="Hint.TLabel").grid(
            row=2, column=0, sticky="ew", padx=14, pady=4
        )
        controls = ttk.Frame(window)
        controls.grid(row=3, column=0, sticky="e", padx=14, pady=12)
        capture_button = ttk.Button(controls, text=self._t("Capture baseline"))
        capture_button.pack(side="left", padx=(0, 8))
        compare_button = ttk.Button(controls, text=self._t("Compare current snapshot"), state="disabled")
        compare_button.pack(side="left", padx=(0, 8))
        ttk.Button(controls, text=self._t("Close"), command=window.destroy).pack(side="left")
        state = {"baseline": None}

        def show(lines):
            report.configure(state="normal")
            report.delete("1.0", "end")
            report.insert("1.0", "\n\n".join(lines))
            report.configure(state="disabled")

        def read_snapshot(on_success):
            capture_button.configure(state="disabled")
            compare_button.configure(state="disabled")
            status.set(self._t("Reading this PC's ARP cache in the background…"))
            future = self.executor.submit(wifi_device_inventory.read_local_arp_cache)

            def poll():
                if not window.winfo_exists():
                    return
                if not future.done():
                    self.root.after(150, poll)
                    return
                capture_button.configure(state="normal")
                try:
                    devices = future.result()
                    on_success(devices)
                except Exception as error:
                    status.set(self._t("Could not read the local ARP cache."))
                    show([self._t("Snapshot failed: {reason}").format(reason=error)])
                    compare_button.configure(state="normal" if state["baseline"] is not None else "disabled")

            self.root.after(150, poll)

        def capture_baseline():
            def completed(devices):
                state["baseline"] = devices
                compare_button.configure(state="normal")
                status.set(self._t("Baseline captured: {count} ARP entries. Capture another snapshot to compare.").format(count=len(devices)))
                show([
                    self._t("Baseline captured successfully."),
                    self._t("Observed entries: {count}").format(count=len(devices)),
                    self._t("The baseline is temporary and will be cleared when this window closes."),
                ])
            read_snapshot(completed)

        def compare_current():
            if state["baseline"] is None:
                return
            def completed(devices):
                result = change_alerts.compare_snapshots(state["baseline"], devices)
                show(change_alerts.build_report(result))
                status.set(self._t("Comparison complete. Review changes; they do not establish unauthorized access."))
                compare_button.configure(state="normal")
            read_snapshot(completed)

        capture_button.configure(command=capture_baseline)
        compare_button.configure(command=compare_current)
        window.bind("<Escape>", lambda _event: window.destroy())
        window.grab_set()
        make_toplevel_accessible(window, initial_focus=capture_button)
        capture_baseline()


    def open_wifi_gateway_dns_monitor(self) -> None:
        """Compare read-only snapshots of this PC's gateway and DNS settings."""
        import wifi_gateway_dns_monitor as monitor
        if not site_wifi.is_supported():
            messagebox.showinfo(self._t("Not available here"),self._t("Gateway and DNS change monitoring is currently available on Windows only."),parent=self.root)
            return
        window=tk.Toplevel(self.root); window.title(self._t("Gateway & DNS Change Monitor"))
        window.transient(self.root); window.geometry("820x560"); window.minsize(620,430)
        window.columnconfigure(0,weight=1); window.rowconfigure(2,weight=1)
        ttk.Label(window,text=self._t("Detect unexpected gateway and DNS changes"),font=("Segoe UI",13,"bold")).grid(row=0,column=0,sticky="w",padx=14,pady=(12,4))
        ttk.Label(window,text=self._t("Compare local adapter settings before and after a network change. VPNs, DHCP renewals, and router updates can cause legitimate changes; a warning is not proof of an attack."),wraplength=780,style="Hint.TLabel").grid(row=1,column=0,sticky="ew",padx=14,pady=(0,8))
        report=tk.Text(window,wrap="word",padx=12,pady=10); report.grid(row=2,column=0,sticky="nsew",padx=14,pady=6); report.configure(state="disabled")
        status=tk.StringVar(value=self._t("Capture a baseline to begin."))
        ttk.Label(window,textvariable=status,style="Hint.TLabel").grid(row=3,column=0,sticky="ew",padx=14,pady=4)
        controls=ttk.Frame(window); controls.grid(row=4,column=0,sticky="e",padx=14,pady=12)
        baseline_button=ttk.Button(controls,text=self._t("Capture baseline")); baseline_button.pack(side="left",padx=(0,8))
        compare_button=ttk.Button(controls,text=self._t("Compare current settings"),state="disabled"); compare_button.pack(side="left",padx=(0,8))
        ttk.Button(controls,text=self._t("Close"),command=window.destroy).pack(side="left")
        state={"baseline":None}
        def show(lines):
            report.configure(state="normal"); report.delete("1.0","end"); report.insert("1.0","\n\n".join(lines)); report.configure(state="disabled")
        def read_snapshot(callback):
            baseline_button.configure(state="disabled"); compare_button.configure(state="disabled")
            status.set(self._t("Reading local network settings in the background…"))
            future=self.executor.submit(monitor.read_network_configuration)
            def poll():
                if not window.winfo_exists(): return
                if not future.done(): self.root.after(150,poll); return
                baseline_button.configure(state="normal")
                try: callback(future.result())
                except Exception as error:
                    status.set(self._t("Could not read network settings."))
                    show([self._t("Snapshot failed: {reason}").format(reason=error)])
                    compare_button.configure(state="normal" if state["baseline"] is not None else "disabled")
            self.root.after(150,poll)
        def capture():
            def done(snapshot):
                state["baseline"]=snapshot; compare_button.configure(state="normal")
                status.set(self._t("Baseline captured for {count} active interfaces.").format(count=len(snapshot)))
                show([self._t("Baseline captured successfully."),*monitor.build_report({"changes":[],"baseline_interfaces":len(snapshot),"current_interfaces":len(snapshot)}),self._t("The baseline remains in memory only until this window closes.")])
            read_snapshot(done)
        def compare():
            if state["baseline"] is None: return
            def done(snapshot):
                show(monitor.build_report(monitor.compare_configurations(state["baseline"],snapshot)))
                status.set(self._t("Comparison complete. Review any changes before taking action."))
                compare_button.configure(state="normal")
            read_snapshot(done)
        baseline_button.configure(command=capture); compare_button.configure(command=compare)
        window.bind("<Escape>",lambda _event:window.destroy()); window.grab_set()
        make_toplevel_accessible(window, initial_focus=baseline_button)
        capture()



    def open_wifi_connection_security_monitor(self) -> None:
        """Monitor this PC's active Wi-Fi connection and trusted security baseline."""
        import wifi_connection_security_monitor as monitor
        import wifi_evil_twin_detection as trusted_store

        if not site_wifi.is_supported():
            messagebox.showinfo(
                self._t("Not available here"),
                self._t("The Wi-Fi Connection Security Monitor is currently available on Windows only."),
                parent=self.root,
            )
            return

        window = tk.Toplevel(self.root)
        window.title(self._t("Wi-Fi Connection Security Monitor"))
        window.transient(self.root)
        window.geometry("880x590")
        window.minsize(680, 460)
        window.columnconfigure(0, weight=1)
        window.rowconfigure(1, weight=1)

        ttk.Label(
            window,
            text=self._t("Monitor the Wi-Fi connection used by this PC"),
            font=("Segoe UI", 13, "bold"),
        ).grid(row=0, column=0, sticky="w", padx=14, pady=(12, 4))
        report = tk.Text(window, wrap="word", padx=12, pady=10)
        report.grid(row=1, column=0, sticky="nsew", padx=14, pady=6)
        report.configure(state="disabled")
        status = tk.StringVar(value=self._t("Start monitoring to inspect the current connection."))
        ttk.Label(window, textvariable=status, style="Hint.TLabel").grid(
            row=2, column=0, sticky="ew", padx=14, pady=4
        )
        controls = ttk.Frame(window)
        controls.grid(row=3, column=0, sticky="e", padx=14, pady=12)
        start_button = ttk.Button(controls, text=self._t("Start monitoring"))
        start_button.pack(side="left", padx=(0, 8))
        stop_button = ttk.Button(controls, text=self._t("Stop"), state="disabled")
        stop_button.pack(side="left", padx=(0, 8))
        trust_button = ttk.Button(controls, text=self._t("Trust current connection"), state="disabled")
        trust_button.pack(side="left", padx=(0, 8))
        close_button = ttk.Button(controls, text=self._t("Close"), command=window.destroy)
        close_button.pack(side="left")
        state = {
            "active": False,
            "pending": False,
            "after_id": None,
            "monitor": monitor.WifiConnectionSecurityMonitor(),
            "snapshot": None,
        }

        def show(lines):
            report.configure(state="normal")
            report.delete("1.0", "end")
            report.insert("1.0", "\n\n".join(lines))
            report.configure(state="disabled")

        def poll_future(future):
            if not window.winfo_exists():
                return
            if not future.done():
                self.root.after(150, lambda: poll_future(future))
                return
            state["pending"] = False
            try:
                overview = future.result()
                snapshot = monitor.snapshot_from_overview(overview)
                state["snapshot"] = snapshot
                findings = state["monitor"].observe(
                    snapshot, trusted_store.load_trusted_networks()
                )
                show(state["monitor"].report_lines())
                if not snapshot.connected:
                    status.set(self._t("This PC is not currently connected to Wi-Fi."))
                elif findings:
                    status.set(self._t("Check complete. Review the trusted-baseline warnings below."))
                else:
                    status.set(self._t("Check complete. No trusted-baseline issue was identified."))
                trust_button.configure(state="normal" if snapshot.connected and snapshot.ssid and snapshot.bssid else "disabled")
            except Exception as error:
                status.set(self._t("Could not read the current Wi-Fi connection."))
                show([self._t("Connection check failed: {reason}").format(reason=error)])
            if state["active"] and window.winfo_exists():
                state["after_id"] = self.root.after(15000, check_now)

        def check_now():
            if not state["active"] or state["pending"] or not window.winfo_exists():
                return
            state["pending"] = True
            status.set(self._t("Reading connected Wi-Fi metadata in the background…"))
            future = self.executor.submit(site_wifi.get_network_overview)
            self.root.after(150, lambda: poll_future(future))

        def start():
            if state["active"]:
                return
            state["active"] = True
            start_button.configure(state="disabled")
            stop_button.configure(state="normal")
            status.set(self._t("Monitoring every 15 seconds while this window remains open."))
            check_now()

        def stop():
            state["active"] = False
            if state["after_id"] is not None:
                try:
                    self.root.after_cancel(state["after_id"])
                except tk.TclError:
                    pass
                state["after_id"] = None
            start_button.configure(state="normal")
            stop_button.configure(state="disabled")
            status.set(self._t("Monitoring stopped. The event history remains visible until this window closes."))

        def trust_current():
            snapshot = state["snapshot"]
            if snapshot is None or not snapshot.connected or not snapshot.ssid or not snapshot.bssid:
                return
            approved = messagebox.askyesno(
                self._t("Trust this connected access point?"),
                self._t("Save {ssid} ({bssid}) as an approved access point on this computer? Continue only if you own or independently verified this network.").format(
                    ssid=snapshot.ssid, bssid=snapshot.bssid
                ),
                parent=window,
            )
            if not approved:
                return
            try:
                trusted_store.trust_network(type("ConnectedNetwork", (), {
                    "name": snapshot.ssid,
                    "bssids": (snapshot.bssid,),
                    "authentication": snapshot.authentication,
                    "encryption": snapshot.cipher,
                })())
                status.set(self._t("Trusted baseline saved locally. Checking the connection again…"))
                state["monitor"] = monitor.WifiConnectionSecurityMonitor()
                check_now()
            except Exception as error:
                messagebox.showerror(self._t("Could not save trusted baseline"), str(error), parent=window)

        start_button.configure(command=start)
        stop_button.configure(command=stop)
        trust_button.configure(command=trust_current)

        def close_window():
            stop()
            window.destroy()

        close_button.configure(command=close_window)
        window.protocol("WM_DELETE_WINDOW", close_window)
        window.bind("<Escape>", lambda _event: close_window())
        window.grab_set()
        make_toplevel_accessible(window, initial_focus=start_button, close=close_window)
        start()


    def open_wifi_auto_connect_privacy_audit(self) -> None:
        """Review saved-profile auto-connect and hidden-network behavior without changing settings."""
        import wifi_profile_privacy_audit as audit

        if not site_wifi.is_supported():
            messagebox.showinfo(
                self._t("Not available here"),
                self._t("Wi-Fi Auto-Connect Privacy Audit is currently available on Windows only."),
                parent=self.root,
            )
            return

        window = tk.Toplevel(self.root)
        window.title(self._t("Wi-Fi Auto-Connect Privacy Audit"))
        window.transient(self.root)
        window.geometry("820x560")
        window.minsize(620, 440)
        window.columnconfigure(0, weight=1)
        window.rowconfigure(1, weight=1)
        ttk.Label(
            window,
            text=self._t("Review when Windows may automatically join saved Wi-Fi networks"),
            font=("Segoe UI", 13, "bold"),
        ).grid(row=0, column=0, sticky="w", padx=14, pady=(12, 6))
        report = tk.Text(window, wrap="word", padx=12, pady=10)
        report.grid(row=1, column=0, sticky="nsew", padx=14, pady=6)
        report.configure(state="disabled")
        status = tk.StringVar(value=self._t("Ready to inspect saved Wi-Fi profile settings."))
        ttk.Label(window, textvariable=status, style="Hint.TLabel").grid(
            row=2, column=0, sticky="ew", padx=14, pady=4
        )
        controls = ttk.Frame(window)
        controls.grid(row=3, column=0, sticky="e", padx=14, pady=12)
        refresh = ttk.Button(controls, text=self._t("Refresh"))
        refresh.pack(side="left", padx=(0, 8))
        ttk.Button(controls, text=self._t("Close"), command=window.destroy).pack(side="left")

        def show(value: str) -> None:
            report.configure(state="normal")
            report.delete("1.0", "end")
            report.insert("1.0", value)
            report.configure(state="disabled")

        def load() -> None:
            refresh.configure(state="disabled")
            status.set(self._t("Reading saved profile settings in the background…"))
            future = self.executor.submit(site_wifi.get_network_overview)

            def poll() -> None:
                if not window.winfo_exists():
                    return
                if not future.done():
                    self.root.after(150, poll)
                    return
                refresh.configure(state="normal")
                try:
                    overview = future.result()
                    findings = audit.audit_profiles(overview.networks)
                    show("\n".join(audit.build_report(findings)))
                    status.set(self._t("Profiles reviewed: {count}").format(count=len(findings)))
                except Exception as error:
                    status.set(self._t("Could not read saved profile settings."))
                    show(str(error))
            self.root.after(150, poll)

        refresh.configure(command=load)
        window.bind("<Escape>", lambda _event: window.destroy())
        window.grab_set()
        make_toplevel_accessible(window, initial_focus=refresh)
        load()


    def open_wifi_adapter_performance_audit(self) -> None:
        """Inspect driver-exposed adapter performance settings without changing them."""
        import wifi_adapter_performance_audit as audit

        if not site_wifi.is_supported():
            messagebox.showinfo(
                self._t("Not available here"),
                self._t("Wi-Fi Adapter Performance Audit is currently available on Windows only."),
                parent=self.root,
            )
            return

        window = tk.Toplevel(self.root)
        window.title(self._t("Wi-Fi Adapter Performance Audit"))
        window.transient(self.root)
        window.geometry("820x560")
        window.minsize(620, 440)
        window.columnconfigure(0, weight=1)
        window.rowconfigure(1, weight=1)
        ttk.Label(
            window,
            text=self._t("Review adapter power, roaming, preferred-band, and transmit-power settings"),
            font=("Segoe UI", 13, "bold"),
        ).grid(row=0, column=0, sticky="w", padx=14, pady=(12, 6))
        report = tk.Text(window, wrap="word", padx=12, pady=10)
        report.grid(row=1, column=0, sticky="nsew", padx=14, pady=6)
        report.configure(state="disabled")
        status = tk.StringVar(value=self._t("Ready to inspect network adapter settings."))
        ttk.Label(window, textvariable=status, style="Hint.TLabel").grid(
            row=2, column=0, sticky="ew", padx=14, pady=4
        )
        controls = ttk.Frame(window)
        controls.grid(row=3, column=0, sticky="e", padx=14, pady=12)
        refresh = ttk.Button(controls, text=self._t("Refresh"))
        refresh.pack(side="left", padx=(0, 8))
        ttk.Button(controls, text=self._t("Close"), command=window.destroy).pack(side="left")

        def show(value: str) -> None:
            report.configure(state="normal")
            report.delete("1.0", "end")
            report.insert("1.0", value)
            report.configure(state="disabled")

        def load() -> None:
            refresh.configure(state="disabled")
            status.set(self._t("Reading adapter settings in the background…"))
            future = self.executor.submit(audit.read_adapter_settings)

            def poll() -> None:
                if not window.winfo_exists():
                    return
                if not future.done():
                    self.root.after(150, poll)
                    return
                refresh.configure(state="normal")
                try:
                    adapters = future.result()
                    show("\n".join(audit.build_report(adapters)))
                    status.set(self._t("Adapters reviewed: {count}").format(count=len(adapters)))
                except Exception as error:
                    status.set(self._t("Could not read adapter settings."))
                    show(str(error))
            self.root.after(150, poll)

        refresh.configure(command=load)
        window.bind("<Escape>", lambda _event: window.destroy())
        window.grab_set()
        make_toplevel_accessible(window, initial_focus=refresh)
        load()

    def open_wifi_coverage_survey(self) -> None:
        """Compare Wi-Fi signal at user-labelled rooms without collecting location data."""
        import wifi_coverage_survey as coverage

        if not site_wifi.is_supported():
            messagebox.showinfo(
                self._t("Not available here"),
                self._t("Wi-Fi Coverage Survey is currently available on Windows only."),
                parent=self.root,
            )
            return

        window = tk.Toplevel(self.root)
        window.title(self._t("Wi-Fi Coverage Survey"))
        window.transient(self.root)
        window.geometry("820x560")
        window.minsize(620, 440)
        window.columnconfigure(0, weight=1)
        window.rowconfigure(2, weight=1)

        ttk.Label(
            window,
            text=self._t("Measure signal strength in different rooms or positions"),
            font=("Segoe UI", 13, "bold"),
        ).grid(row=0, column=0, sticky="w", padx=14, pady=(12, 5))
        ttk.Label(
            window,
            text=self._t("Enter a room name, stand in that location, then capture a sample. Repeat each location a few times for a more useful comparison. No GPS is used."),
            wraplength=770,
            style="Hint.TLabel",
        ).grid(row=1, column=0, sticky="ew", padx=14, pady=(0, 8))

        report = tk.Text(window, wrap="word", padx=12, pady=10)
        report.grid(row=2, column=0, sticky="nsew", padx=14, pady=6)
        report.configure(state="disabled")
        status = tk.StringVar(value=self._t("Ready to measure the current Wi-Fi signal."))
        ttk.Label(window, textvariable=status, style="Hint.TLabel").grid(
            row=3, column=0, sticky="ew", padx=14, pady=4
        )

        controls = ttk.Frame(window)
        controls.grid(row=4, column=0, sticky="ew", padx=14, pady=12)
        controls.columnconfigure(1, weight=1)
        ttk.Label(controls, text=self._t("Room / location")).grid(
            row=0, column=0, sticky="w", padx=(0, 8)
        )
        location = tk.StringVar()
        location_entry = ttk.Entry(controls, textvariable=location, width=24)
        location_entry.grid(
            row=0, column=1, sticky="ew"
        )
        capture = ttk.Button(controls, text=self._t("Capture sample"))
        capture.grid(row=0, column=2, padx=(8, 0))
        clear = ttk.Button(controls, text=self._t("Clear survey"))
        clear.grid(row=0, column=3, padx=(8, 0))
        ttk.Button(controls, text=self._t("Close"), command=window.destroy).grid(
            row=0, column=4, padx=(8, 0)
        )

        survey = coverage.WifiCoverageSurvey()

        def show_report() -> None:
            report.configure(state="normal")
            report.delete("1.0", "end")
            report.insert("1.0", "\n".join(survey.report_lines()))
            report.configure(state="disabled")

        def clear_survey() -> None:
            survey.clear()
            show_report()
            status.set(self._t("Survey cleared. No samples are stored on disk."))

        def capture_sample() -> None:
            label = location.get().strip()
            if not label:
                messagebox.showinfo(
                    self._t("Location required"),
                    self._t("Enter a room or position name before capturing a sample."),
                    parent=window,
                )
                return
            capture.configure(state="disabled")
            status.set(self._t("Reading current Wi-Fi signal in the background…"))
            future = self.executor.submit(site_wifi.get_network_overview)

            def poll() -> None:
                if not window.winfo_exists():
                    return
                if not future.done():
                    self.root.after(150, poll)
                    return
                capture.configure(state="normal")
                try:
                    overview = future.result()
                    if str(overview.state).casefold() != "connected":
                        raise ValueError("This PC is not connected to Wi-Fi.")
                    sample = survey.add_sample(
                        label, overview.signal, overview.connected_ssid
                    )
                    status.set(self._t("Captured {signal}% at {location}.").format(
                        signal=sample.signal_percent, location=sample.location
                    ))
                    show_report()
                except Exception as error:
                    status.set(self._t("Could not capture a Wi-Fi signal sample."))
                    messagebox.showerror(
                        self._t("Wi-Fi sample unavailable"), str(error), parent=window
                    )

            self.root.after(150, poll)

        capture.configure(command=capture_sample)
        clear.configure(command=clear_survey)
        window.bind("<Escape>", lambda _event: window.destroy())
        window.grab_set()
        make_toplevel_accessible(window, initial_focus=location_entry)
        show_report()

    def open_wifi_roaming_monitor(self) -> None:
        """Observe access-point roaming and link changes while this window is open."""
        import wifi_roaming_monitor as roaming

        if not site_wifi.is_supported():
            messagebox.showinfo(
                self._t("Not available here"),
                self._t("Wi-Fi Roaming Monitor is currently available on Windows only."),
                parent=self.root,
            )
            return

        window = tk.Toplevel(self.root)
        window.title(self._t("Wi-Fi Roaming Monitor"))
        window.transient(self.root)
        window.geometry("760x520")
        window.minsize(580, 400)
        window.columnconfigure(0, weight=1)
        window.rowconfigure(2, weight=1)
        ttk.Label(
            window,
            text=self._t("Track access-point roaming, network switches, and link changes"),
            font=("Segoe UI", 13, "bold"),
        ).grid(row=0, column=0, sticky="w", padx=14, pady=(12, 4))
        status = tk.StringVar(value=self._t("Monitoring is stopped. Press Start to begin."))
        ttk.Label(window, textvariable=status, style="Hint.TLabel").grid(
            row=1, column=0, sticky="ew", padx=14, pady=4
        )
        report = tk.Text(window, wrap="word", padx=10, pady=8)
        report.grid(row=2, column=0, sticky="nsew", padx=14, pady=6)
        report.configure(state="disabled")
        controls = ttk.Frame(window)
        controls.grid(row=3, column=0, sticky="e", padx=14, pady=12)
        start_button = ttk.Button(controls, text=self._t("Start monitoring"))
        start_button.pack(side="left", padx=(0, 8))
        ttk.Button(controls, text=self._t("Close"), command=lambda: close_monitor()).pack(side="left")

        monitor = roaming.WifiRoamingMonitor(max_samples=120)
        running = False
        in_flight = False
        closed = False

        def render() -> None:
            report.configure(state="normal")
            report.delete("1.0", "end")
            report.insert("1.0", "\n".join(self._t(line) for line in monitor.report_lines()))
            report.configure(state="disabled")

        def poll_again() -> None:
            nonlocal in_flight
            if closed or not running or in_flight or not window.winfo_exists():
                return
            in_flight = True
            status.set(self._t("Sampling this computer's Wi-Fi access point…"))
            future = self.executor.submit(site_wifi.get_network_overview)

            def finish() -> None:
                nonlocal in_flight
                if closed or not window.winfo_exists():
                    return
                if not future.done():
                    window.after(150, finish)
                    return
                in_flight = False
                try:
                    monitor.observe(future.result())
                    render()
                    status.set(self._t("Monitoring active · {count} samples").format(
                        count=len(monitor.samples)
                    ))
                except Exception as error:
                    status.set(self._t("Sample failed: {reason}").format(reason=error))
                if running and not closed:
                    window.after(10000, poll_again)

            window.after(150, finish)

        def toggle() -> None:
            nonlocal running
            running = not running
            if running:
                start_button.configure(text=self._t("Pause monitoring"))
                poll_again()
            else:
                start_button.configure(text=self._t("Resume monitoring"))
                status.set(self._t("Monitoring paused. Samples remain only in this window."))

        def close_monitor() -> None:
            nonlocal running, closed
            running = False
            closed = True
            window.destroy()

        start_button.configure(command=toggle)
        window.protocol("WM_DELETE_WINDOW", close_monitor)
        window.bind("<Escape>", lambda _event: close_monitor())
        window.grab_set()
        make_toplevel_accessible(window, initial_focus=start_button, close=close_monitor)
        render()



    def open_wifi_problem_predictor(self) -> None:
        """Show evidence-based Wi-Fi problem warnings using bounded local samples."""
        if not site_wifi.is_supported():
            messagebox.showinfo(self._t("Not available here"), self._t("Smart Wi-Fi Problem Predictor is currently available on Windows only."), parent=self.root)
            return
        window = tk.Toplevel(self.root)
        window.title(self._t("Smart Wi-Fi Problem Predictor"))
        window.transient(self.root)
        window.geometry("760x520")
        window.minsize(600, 400)
        window.columnconfigure(0, weight=1)
        window.rowconfigure(1, weight=1)
        ttk.Label(window, text=self._t("Evidence-based connection warnings"), font=("Segoe UI", 13, "bold")).grid(row=0, column=0, sticky="w", padx=14, pady=(12, 4))
        report = tk.Text(window, wrap="word", height=18, state="disabled")
        report.grid(row=1, column=0, sticky="nsew", padx=14, pady=8)
        status = tk.StringVar(value=self._t("Ready. Start monitoring to collect samples."))
        ttk.Label(window, textvariable=status, style="Hint.TLabel").grid(row=2, column=0, sticky="ew", padx=14, pady=(0, 6))
        controls = ttk.Frame(window)
        controls.grid(row=3, column=0, sticky="e", padx=14, pady=12)
        history = problem_predictor.WifiProblemPredictor(max_samples=40)
        running = False
        closed = False
        busy = False

        def render() -> None:
            report.configure(state="normal")
            report.delete("1.0", "end")
            report.insert("1.0", "\n".join(problem_predictor.build_report(history)))
            report.configure(state="disabled")

        def close_window() -> None:
            nonlocal running, closed
            running = False
            closed = True
            window.destroy()

        def schedule() -> None:
            if running and not closed:
                window.after(15000, sample)

        def sample() -> None:
            nonlocal busy
            if closed or busy:
                return
            busy = True
            status.set(self._t("Checking Wi-Fi link and internet reachability…"))
            future = self.executor.submit(self._collect_wifi_problem_sample)
            def finish() -> None:
                nonlocal busy
                if closed or not window.winfo_exists():
                    return
                if not future.done():
                    window.after(150, finish)
                    return
                busy = False
                try:
                    history.observe(future.result())
                    status.set(self._t("Samples collected: {count}").format(count=history.sample_count))
                    render()
                except Exception as error:
                    status.set(self._t("Could not collect a sample: {error}").format(error=error))
                schedule()
            window.after(150, finish)

        def start() -> None:
            nonlocal running
            if running:
                return
            running = True
            start_button.configure(state="disabled")
            status.set(self._t("Monitoring started. Samples stay in memory only."))
            sample()

        def stop() -> None:
            nonlocal running
            running = False
            start_button.configure(state="normal")
            status.set(self._t("Monitoring stopped. Review the collected evidence."))
            render()

        start_button = ttk.Button(controls, text=self._t("Start monitoring"), command=start)
        start_button.pack(side="left", padx=(0, 8))
        ttk.Button(controls, text=self._t("Stop"), command=stop).pack(side="left", padx=(0, 8))
        ttk.Button(controls, text=self._t("Close"), command=close_window).pack(side="left")
        window.protocol("WM_DELETE_WINDOW", close_window)
        window.bind("<Escape>", lambda _event: close_window())
        make_toplevel_accessible(window, initial_focus=start_button, close=close_window)
        render()

    def _collect_wifi_problem_sample(self) -> dict[str, object]:
        """Collect local metadata and reachability checks on a worker thread."""
        overview = site_wifi.get_network_overview()
        connected = str(getattr(overview, "state", "")).casefold() == "connected"
        health = internet_health.run_checks(connected=connected)
        import re
        match = re.search(r"(\d{1,3})\s*%", str(getattr(overview, "signal", "") or ""))
        return {
            "connected": connected,
            "ssid": str(getattr(overview, "connected_ssid", "") or ""),
            "signal_percent": min(100, int(match.group(1))) if match else None,
            "channel": str(getattr(overview, "channel", "") or ""),
            "radio_type": str(getattr(overview, "radio_type", "") or ""),
            "dns_ok": health.get("dns_ok"),
            "ping_replies": int(health.get("ping_replies", 0) or 0),
            "ping_average_ms": health.get("ping_average_ms"),
            "health_status": str(health.get("status", "")),
        }


    def open_wifi_profile_backup_restore(self) -> None:
        """Back up selected local WLAN profiles in an authenticated encrypted file."""
        import wifi_profile_backup as profile_backup

        if not site_wifi.is_supported():
            messagebox.showinfo(
                self._t("Not available here"),
                self._t("Wi-Fi profile backup and restore is currently available on Windows only."),
                parent=self.root,
            )
            return

        window = tk.Toplevel(self.root)
        window.title(self._t("Encrypted Wi-Fi Profile Backup & Restore"))
        window.transient(self.root)
        window.geometry("700x500")
        window.minsize(560, 400)
        window.columnconfigure(0, weight=1)
        window.rowconfigure(2, weight=1)

        ttk.Label(
            window,
            text=self._t("Protect saved Wi-Fi profiles with encryption"),
            font=("Segoe UI", 13, "bold"),
        ).grid(row=0, column=0, sticky="w", padx=14, pady=(14, 5))
        ttk.Label(
            window,
            text=self._t(
                "Select profiles to back up. Passwords are included only inside an encrypted file. "
                "Choose a strong backup passphrase and keep it safe; it cannot be recovered. "
                "Restore imports profiles but does not automatically connect to any network."
            ),
            wraplength=650, justify="left",
        ).grid(row=1, column=0, sticky="ew", padx=14, pady=(0, 10))

        list_frame = ttk.Frame(window)
        list_frame.grid(row=2, column=0, sticky="nsew", padx=14, pady=4)
        list_frame.rowconfigure(0, weight=1)
        list_frame.columnconfigure(0, weight=1)
        profiles = tk.Listbox(list_frame, selectmode="extended", exportselection=False)
        profiles.grid(row=0, column=0, sticky="nsew")
        scroll = ttk.Scrollbar(list_frame, orient="vertical", command=profiles.yview)
        scroll.grid(row=0, column=1, sticky="ns")
        profiles.configure(yscrollcommand=scroll.set)

        status = tk.StringVar(value=self._t("Loading saved Wi-Fi profiles…"))
        ttk.Label(window, textvariable=status, style="Hint.TLabel").grid(
            row=3, column=0, sticky="ew", padx=14, pady=(6, 2)
        )
        controls = ttk.Frame(window)
        controls.grid(row=4, column=0, sticky="e", padx=14, pady=12)
        backup_button = ttk.Button(controls, text=self._t("Back up selected…"))
        backup_button.pack(side="left", padx=(0, 8))
        restore_button = ttk.Button(controls, text=self._t("Restore from file…"))
        restore_button.pack(side="left", padx=(0, 8))
        ttk.Button(controls, text=self._t("Close"), command=window.destroy).pack(side="left")

        names: list[str] = []
        closed = False

        def poll(future, callback) -> None:
            if closed or not window.winfo_exists():
                return
            if not future.done():
                window.after(150, lambda: poll(future, callback))
                return
            try:
                callback(future.result())
            except Exception as error:
                status.set(self._t("Operation failed: {reason}").format(reason=error))
                messagebox.showerror(self._t("Wi-Fi profile operation failed"), str(error), parent=window)

        def load_profiles() -> None:
            future = self.executor.submit(site_wifi.list_profile_names)

            def loaded(result: list[str]) -> None:
                names[:] = list(result)
                profiles.delete(0, "end")
                for name in names:
                    profiles.insert("end", name)
                status.set(self._t("Saved profiles found: {count}").format(count=len(names)))
                if not names:
                    backup_button.configure(state="disabled")
            poll(future, loaded)

        def backup_selected() -> None:
            indexes = profiles.curselection()
            selected = [names[index] for index in indexes]
            if not selected:
                status.set(self._t("Select at least one saved profile to back up."))
                return
            passphrase = simpledialog.askstring(
                self._t("Backup passphrase"),
                self._t("Create a strong passphrase (at least 12 characters). It is not stored."),
                show="*", parent=window,
            )
            if passphrase is None:
                return
            confirmation = simpledialog.askstring(
                self._t("Confirm backup passphrase"),
                self._t("Enter the same backup passphrase again."),
                show="*", parent=window,
            )
            if confirmation is None:
                return
            if passphrase != confirmation:
                status.set(self._t("Passphrases did not match. Nothing was exported."))
                return
            if len(passphrase) < 12:
                status.set(self._t("Use a passphrase with at least 12 characters."))
                return
            destination = filedialog.asksaveasfilename(
                parent=window, title=self._t("Save encrypted Wi-Fi backup"),
                defaultextension=".wifibackup",
                filetypes=[(self._t("Encrypted Wi-Fi backup"), "*.wifibackup"), (self._t("All files"), "*.*")],
            )
            if not destination:
                return
            backup_button.configure(state="disabled")
            restore_button.configure(state="disabled")
            status.set(self._t("Exporting selected profiles and encrypting the backup…"))
            future = self.executor.submit(
                profile_backup.backup_profiles, selected, passphrase, destination
            )
            passphrase = None
            confirmation = None

            def completed(result) -> None:
                backup_button.configure(state="normal")
                restore_button.configure(state="normal")
                status.set(self._t("Encrypted backup created for {count} profiles.").format(count=result["count"]))
                messagebox.showinfo(
                    self._t("Backup complete"),
                    self._t("The backup is encrypted. Keep your passphrase separate from the backup file."),
                    parent=window,
                )
            poll(future, completed)

        def restore_selected() -> None:
            source = filedialog.askopenfilename(
                parent=window, title=self._t("Select encrypted Wi-Fi backup"),
                filetypes=[(self._t("Encrypted Wi-Fi backup"), "*.wifibackup"), (self._t("All files"), "*.*")],
            )
            if not source:
                return
            passphrase = simpledialog.askstring(
                self._t("Backup passphrase"),
                self._t("Enter the passphrase used when this backup was created."),
                show="*", parent=window,
            )
            if passphrase is None:
                return
            try:
                preview = profile_backup.inspect_backup(source, passphrase)
            except Exception as error:
                status.set(self._t("Could not open backup: {reason}").format(reason=error))
                messagebox.showerror(self._t("Backup unavailable"), str(error), parent=window)
                return
            names_preview = preview["profile_names"]
            if not messagebox.askyesno(
                self._t("Confirm profile restore"),
                self._t("Import {count} Wi-Fi profiles? Existing profiles may be updated. This will not connect automatically.\n\n{names}").format(
                    count=len(names_preview), names="\n".join(names_preview)
                ),
                parent=window,
            ):
                return
            backup_button.configure(state="disabled")
            restore_button.configure(state="disabled")
            status.set(self._t("Restoring encrypted profiles…"))
            future = self.executor.submit(profile_backup.restore_profiles, source, passphrase)
            passphrase = None

            def restored(result) -> None:
                backup_button.configure(state="normal")
                restore_button.configure(state="normal")
                status.set(self._t("Restored {count} profiles.").format(count=result["count"]))
                messagebox.showinfo(
                    self._t("Restore complete"),
                    self._t("Profiles were imported. Windows will use them when you choose to connect."),
                    parent=window,
                )
            poll(future, restored)

        backup_button.configure(command=backup_selected)
        restore_button.configure(command=restore_selected)
        window.protocol("WM_DELETE_WINDOW", lambda: close_window())
        window.bind("<Escape>", lambda _event: close_window())

        def close_window() -> None:
            nonlocal closed
            closed = True
            window.destroy()

        make_toplevel_accessible(window, initial_focus=profiles, close=close_window)
        load_profiles()



    def open_wifi_disconnect_analyzer(self) -> None:
        """Review recent local Windows WLAN events without changing network settings."""
        analyzer = wifi_event_correlator

        if not site_wifi.is_supported():
            messagebox.showinfo(
                self._t("Not available here"),
                self._t("Wi-Fi disconnect history is currently available on Windows only."),
                parent=self.root,
            )
            return

        window = tk.Toplevel(self.root)
        window.title(self._t("Wi-Fi Disconnect Root-Cause Analyzer"))
        window.transient(self.root)
        window.geometry("850x560")
        window.minsize(650, 430)
        window.columnconfigure(0, weight=1)
        window.rowconfigure(2, weight=1)

        ttk.Label(
            window,
            text=self._t("Understand recent Wi-Fi connection failures"),
            font=("Segoe UI", 13, "bold"),
        ).grid(row=0, column=0, sticky="w", padx=14, pady=(14, 5))
        ttk.Label(
            window,
            text=self._t(
                "Reads the local Windows WLAN event log only. It does not scan other devices, "
                "read saved passwords, or change network settings. Findings are clues, not a "
                "guaranteed diagnosis."
            ),
            wraplength=800, justify="left",
        ).grid(row=1, column=0, sticky="ew", padx=14, pady=(0, 8))

        summary = tk.StringVar(value=self._t("Choose a history range and select Refresh."))
        ttk.Label(window, textvariable=summary, style="Hint.TLabel", wraplength=800).grid(
            row=2, column=0, sticky="new", padx=14, pady=(0, 6)
        )
        table_frame = ttk.Frame(window)
        table_frame.grid(row=3, column=0, sticky="nsew", padx=14, pady=4)
        window.rowconfigure(3, weight=1)
        table_frame.rowconfigure(0, weight=1)
        table_frame.columnconfigure(0, weight=1)
        columns = ("time", "event", "source", "network", "reason")
        tree = ttk.Treeview(table_frame, columns=columns, show="headings", height=12)
        for column, label in (
            ("time", "Time (UTC)"), ("event", "Event"), ("source", "Source"),
            ("network", "Network"), ("reason", "Reason code"),
        ):
            tree.heading(column, text=self._t(label))
        tree.column("time", width=185, anchor="w")
        tree.column("event", width=240, anchor="w")
        tree.column("source", width=170, anchor="w")
        tree.column("network", width=160, anchor="w")
        tree.column("reason", width=120, anchor="w")
        tree.grid(row=0, column=0, sticky="nsew")
        scroll = ttk.Scrollbar(table_frame, orient="vertical", command=tree.yview)
        scroll.grid(row=0, column=1, sticky="ns")
        tree.configure(yscrollcommand=scroll.set)

        hints = tk.Text(window, height=5, wrap="word", state="disabled")
        hints.grid(row=4, column=0, sticky="ew", padx=14, pady=(6, 4))
        controls = ttk.Frame(window)
        controls.grid(row=5, column=0, sticky="e", padx=14, pady=12)
        ttk.Label(controls, text=self._t("History")).pack(side="left", padx=(0, 6))
        days = tk.StringVar(value="7")
        range_box = ttk.Combobox(
            controls, textvariable=days, values=("1", "3", "7", "14", "30"),
            width=5, state="readonly",
        )
        range_box.pack(side="left", padx=(0, 10))
        status = tk.StringVar(value=self._t("Not refreshed yet."))
        ttk.Label(controls, textvariable=status).pack(side="left", padx=(0, 10))
        refresh_button = ttk.Button(controls, text=self._t("Refresh"))
        refresh_button.pack(side="left", padx=(0, 8))
        export_button = ttk.Button(controls, text=self._t("Export private report"), state="disabled")
        export_button.pack(side="left", padx=(0, 8))
        ttk.Button(controls, text=self._t("Close"), command=window.destroy).pack(side="left")

        latest_report: dict[str, object] | None = None

        def export_current() -> None:
            if latest_report is None:
                return
            destination = filedialog.asksaveasfilename(
                parent=window, title=self._t("Export Wi-Fi incident report"),
                defaultextension=".json", filetypes=[("JSON report", "*.json")],
                initialfile="wifi-incident-report.json",
            )
            if not destination:
                return
            try:
                wifi_incident_report.export_report(latest_report, destination)
            except Exception as error:
                messagebox.showerror(
                    self._t("Could not export report"), str(error), parent=window
                )
                return
            status.set(self._t("Private report exported. Network names were redacted."))

        export_button.configure(command=export_current)

        def render(report: dict[str, object]) -> None:
            nonlocal latest_report
            latest_report = report
            export_button.configure(state="normal")
            for item in tree.get_children():
                tree.delete(item)
            events = report.get("events", [])
            for index, event in enumerate(events):
                tree.insert(
                    "", "end", iid=str(index),
                    values=(event.timestamp, event.label, event.source, event.ssid, event.reason_code),
                )
            lines = [
                self._t("Last {days} days: {total} events, {failures} failed attempts, "
                        "{disconnects} disconnects, {successes} successful connections.").format(
                    days=report.get("days", days.get()), total=report.get("total", 0),
                    failures=report.get("failures", 0), disconnects=report.get("disconnects", 0),
                    successes=report.get("successes", 0),
                )
            ]
            summary.set(lines[0])
            hints.configure(state="normal")
            hints.delete("1.0", "end")
            hints.insert("1.0", "\n".join(
                f"• {self._t(hint)}" for hint in report.get("hints", [])
            ))
            hints.configure(state="disabled")
            warnings = report.get("warnings", [])
            if warnings:
                status.set(self._t("Loaded {count} events; some logs were unavailable.").format(count=len(events)))
            else:
                status.set(self._t("Loaded {count} events from WLAN, System, and DNS logs.").format(count=len(events)))

        def refresh() -> None:
            refresh_button.configure(state="disabled")
            status.set(self._t("Correlating WLAN, DHCP, DNS, and adapter event history…"))
            future = self.executor.submit(analyzer.read_diagnostic_timeline, int(days.get()), 250)

            def poll() -> None:
                if not window.winfo_exists():
                    return
                if not future.done():
                    window.after(150, poll)
                    return
                refresh_button.configure(state="normal")
                try:
                    render(future.result())
                except Exception as error:
                    status.set(self._t("Could not read event history."))
                    messagebox.showerror(
                        self._t("Wi-Fi event history unavailable"), str(error), parent=window
                    )
            window.after(150, poll)

        refresh_button.configure(command=refresh)
        window.bind("<Escape>", lambda _event: window.destroy())
        window.grab_set()
        make_toplevel_accessible(window, initial_focus=refresh_button)
        refresh()

    def open_wifi_dns_profile_manager(self) -> None:
        """Choose and test IPv4 DNS settings for an active Wi-Fi adapter."""
        manager = wifi_dns_profile_manager
        if not site_wifi.is_supported():
            messagebox.showinfo(
                self._t("Not available here"),
                self._t("Wi-Fi DNS Profile Manager is currently available on Windows only."),
                parent=self.root,
            )
            return

        window = tk.Toplevel(self.root)
        window.title(self._t("Wi-Fi DNS Profile Manager"))
        window.transient(self.root)
        window.geometry("650x430")
        window.minsize(540, 360)
        window.columnconfigure(0, weight=1)

        ttk.Label(
            window, text=self._t("Choose DNS servers for this Wi-Fi adapter"),
            font=("Segoe UI", 13, "bold"),
        ).grid(row=0, column=0, sticky="w", padx=14, pady=(14, 5))
        ttk.Label(
            window,
            text=self._t(
                "Select a trusted preset or enter custom IPv4 DNS addresses. "
                "Changes affect this adapter only. Automatic (DHCP) restores automatic DNS. "
                "IPv6 DNS settings are not changed. Applying settings may require administrator permission."
            ),
            wraplength=610, justify="left",
        ).grid(row=1, column=0, sticky="ew", padx=14, pady=(0, 12))

        body = ttk.Frame(window)
        body.grid(row=2, column=0, sticky="ew", padx=14)
        body.columnconfigure(1, weight=1)
        ttk.Label(body, text=self._t("Wi-Fi adapter")).grid(row=0, column=0, sticky="w", pady=5)
        adapter = tk.StringVar()
        adapter_box = ttk.Combobox(body, textvariable=adapter, state="readonly")
        adapter_box.grid(row=0, column=1, sticky="ew", pady=5)
        ttk.Label(body, text=self._t("DNS preset")).grid(row=1, column=0, sticky="w", pady=5)
        preset = tk.StringVar(value="Automatic (DHCP)")
        preset_box = ttk.Combobox(
            body, textvariable=preset, state="readonly", values=(*manager.PRESETS, "Custom"),
        )
        preset_box.grid(row=1, column=1, sticky="ew", pady=5)
        ttk.Label(body, text=self._t("Custom IPv4 DNS")).grid(row=2, column=0, sticky="w", pady=5)
        custom = tk.StringVar()
        custom_entry = ttk.Entry(body, textvariable=custom)
        custom_entry.grid(row=2, column=1, sticky="ew", pady=5)
        ttk.Label(
            body, text=self._t("Separate addresses with commas, e.g. 1.1.1.1, 1.0.0.1"),
            style="Hint.TLabel",
        ).grid(row=3, column=1, sticky="w", pady=(0, 6))

        current = tk.StringVar(value=self._t("Current saved IPv4 DNS: not loaded"))
        ttk.Label(window, textvariable=current, wraplength=610, style="Hint.TLabel").grid(
            row=3, column=0, sticky="ew", padx=14, pady=(12, 4))
        status = tk.StringVar(value=self._t("Loading active Wi-Fi adapters…"))
        ttk.Label(window, textvariable=status, wraplength=610).grid(
            row=4, column=0, sticky="ew", padx=14, pady=4)

        actions = ttk.Frame(window)
        actions.grid(row=5, column=0, sticky="e", padx=14, pady=12)
        apply_button = ttk.Button(actions, text=self._t("Apply DNS"))
        apply_button.pack(side="left", padx=(0, 8))
        test_button = ttk.Button(actions, text=self._t("Test DNS"))
        test_button.pack(side="left", padx=(0, 8))
        refresh_button = ttk.Button(actions, text=self._t("Refresh"))
        refresh_button.pack(side="left", padx=(0, 8))
        ttk.Button(actions, text=self._t("Close"), command=window.destroy).pack(side="left")
        busy = False
        closed = False

        def set_busy(value: bool) -> None:
            nonlocal busy
            busy = value
            state = "disabled" if value else "normal"
            for button in (apply_button, test_button, refresh_button):
                button.configure(state=state)
            adapter_box.configure(state="disabled" if value else "readonly")
            preset_box.configure(state="disabled" if value else "readonly")

        def run_task(label: str, task, done) -> None:
            if busy or closed:
                return
            set_busy(True)
            status.set(self._t(label))
            future = self.executor.submit(task)

            def poll() -> None:
                if closed or not window.winfo_exists():
                    return
                if not future.done():
                    window.after(150, poll)
                    return
                set_busy(False)
                try:
                    done(future.result())
                except Exception as error:
                    status.set(self._t("Operation failed: {reason}").format(reason=error))
                    messagebox.showerror(self._t("Wi-Fi DNS operation failed"), str(error), parent=window)
            window.after(150, poll)

        def show_current(result) -> None:
            servers = result.get("servers", [])
            current.set(
                self._t("Current saved IPv4 DNS: {servers}").format(
                    servers=", ".join(servers) if servers else self._t("Automatic (DHCP)")
                )
            )
            status.set(self._t("DNS settings loaded for {adapter}.").format(adapter=result.get("interface", "")))

        def load_current() -> None:
            name = adapter.get().strip()
            if name:
                run_task("Reading current DNS settings…",
                         lambda: manager.read_dns_settings(name), show_current)

        def load_adapters() -> None:
            def loaded(names) -> None:
                adapter_box.configure(values=names)
                if names:
                    adapter.set(names[0])
                    load_current()
                else:
                    current.set(self._t("No active Wi-Fi adapters were found."))
                    status.set(self._t("Connect to Wi-Fi and refresh."))
            run_task("Finding active Wi-Fi adapters…", manager.list_wifi_interfaces, loaded)

        def selected_servers() -> list[str]:
            if preset.get() == "Custom":
                values = [part.strip() for part in custom.get().split(",") if part.strip()]
                return manager.validate_dns_servers(values)
            if preset.get() not in manager.PRESETS:
                raise ValueError("Choose a listed DNS preset or Custom.")
            return list(manager.PRESETS[preset.get()])

        def apply_selected() -> None:
            name = adapter.get().strip()
            if not name:
                status.set(self._t("Choose a Wi-Fi adapter first."))
                return
            try:
                servers = selected_servers()
            except ValueError as error:
                messagebox.showerror(self._t("Invalid DNS servers"), str(error), parent=window)
                return
            description = ", ".join(servers) if servers else self._t("Automatic (DHCP)")
            if not messagebox.askyesno(
                self._t("Confirm DNS change"),
                self._t("Apply {servers} to {adapter}?").format(servers=description, adapter=name),
                parent=window,
            ):
                return

            def applied(result) -> None:
                show_current(result)
                status.set(self._t("DNS settings updated. Use Test DNS to check name resolution."))
            run_task("Applying DNS settings…",
                     lambda: manager.apply_dns_profile(name, servers), applied)

        def test_dns() -> None:
            def tested(addresses) -> None:
                status.set(self._t("DNS test passed. example.com resolved to: {addresses}").format(
                    addresses=", ".join(addresses)))
            run_task("Testing DNS resolution…", manager.test_dns_resolution, tested)

        def preset_changed(_event=None) -> None:
            custom_entry.configure(state="normal" if preset.get() == "Custom" else "disabled")
        preset_box.bind("<<ComboboxSelected>>", preset_changed)
        apply_button.configure(command=apply_selected)
        test_button.configure(command=test_dns)
        refresh_button.configure(command=load_adapters)
        window.protocol("WM_DELETE_WINDOW", lambda: close_window())
        window.bind("<Escape>", lambda _event: close_window())

        def close_window() -> None:
            nonlocal closed
            closed = True
            window.destroy()

        make_toplevel_accessible(window, initial_focus=adapter_box, close=close_window)
        preset_changed()
        load_adapters()

    def open_wifi_captive_portal_detector(self) -> None:
        """Run a read-only captive portal check without following sign-in redirects."""
        detector = wifi_captive_portal_detector
        window = tk.Toplevel(self.root)
        window.title(self._t("Wi-Fi Captive Portal Detector"))
        window.transient(self.root)
        window.geometry("650x470")
        window.minsize(520, 380)
        window.columnconfigure(0, weight=1)
        window.rowconfigure(2, weight=1)

        ttk.Label(
            window, text=self._t("Check whether this network needs a sign-in"),
            font=("Segoe UI", 13, "bold"),
        ).grid(row=0, column=0, sticky="w", padx=14, pady=(14, 5))
        ttk.Label(
            window,
            text=self._t(
                "This sends small, unauthenticated checks to standard connectivity endpoints. "
                "It does not open sign-in pages, follow redirects, read saved passwords, or change settings."
            ),
            wraplength=610, justify="left", style="Hint.TLabel",
        ).grid(row=1, column=0, sticky="ew", padx=14, pady=(0, 10))

        report = tk.Text(window, wrap="word", height=14, padx=10, pady=8, state="disabled")
        report.grid(row=2, column=0, sticky="nsew", padx=14, pady=6)
        status = tk.StringVar(value=self._t("Ready to check the current network."))
        ttk.Label(window, textvariable=status, wraplength=610).grid(
            row=3, column=0, sticky="ew", padx=14, pady=5
        )
        footer = ttk.Frame(window)
        footer.grid(row=4, column=0, sticky="e", padx=14, pady=12)
        check_button = ttk.Button(footer, text=self._t("Check now"))
        check_button.pack(side="left", padx=(0, 8))
        ttk.Button(footer, text=self._t("Close"), command=window.destroy).pack(side="left")
        closed = False

        def show_report(lines: list[str]) -> None:
            if closed or not window.winfo_exists():
                return
            report.configure(state="normal")
            report.delete("1.0", "end")
            report.insert("1.0", "\n".join(lines))
            report.configure(state="disabled")

        def run_check() -> None:
            if closed:
                return
            check_button.configure(state="disabled")
            status.set(self._t("Checking standard connectivity endpoints…"))
            future = self.executor.submit(detector.run_detection)

            def finish() -> None:
                if closed or not window.winfo_exists():
                    return
                if not future.done():
                    window.after(150, finish)
                    return
                check_button.configure(state="normal")
                try:
                    result = future.result()
                    show_report([self._t(line) for line in detector.build_report(result)])
                    status.set(self._t("Check complete: {status}").format(status=result["status"]))
                except Exception as error:
                    status.set(self._t("Check failed: {reason}").format(reason=error))
            window.after(150, finish)

        def close_window() -> None:
            nonlocal closed
            closed = True
            window.destroy()

        check_button.configure(command=run_check)
        window.protocol("WM_DELETE_WINDOW", close_window)
        window.bind("<Escape>", lambda _event: close_window())
        make_toplevel_accessible(window, initial_focus=check_button, close=close_window)
        run_check()


    def open_wifi_path_mtu_diagnostic(self) -> None:
        """Run a bounded, read-only path-MTU check away from Tk's event thread."""
        import wifi_path_mtu_diagnostic as path_mtu

        if not site_wifi.is_supported():
            messagebox.showinfo(
                self._t("Not available here"),
                self._t("Wi-Fi Path MTU Diagnostic is currently available on Windows only."),
                parent=self.root,
            )
            return

        window = tk.Toplevel(self.root)
        window.title(self._t("Wi-Fi Path MTU & Fragmentation Diagnostic"))
        window.transient(self.root)
        window.geometry("720x560")
        window.minsize(560, 420)
        window.columnconfigure(0, weight=1)
        window.rowconfigure(3, weight=1)

        ttk.Label(
            window, text=self._t("Check whether larger network packets reach a target"),
            font=("Segoe UI", 13, "bold"),
        ).grid(row=0, column=0, sticky="w", padx=14, pady=(12, 6))
        ttk.Label(
            window,
            text=self._t(
                "Uses eight bounded ICMP probes with Don't Fragment enabled. "
                "A size-related failure can also be caused by ICMP filtering; results are advisory."
            ),
            wraplength=680, justify="left", style="Hint.TLabel",
        ).grid(row=1, column=0, sticky="ew", padx=14, pady=(0, 8))

        target_row = ttk.Frame(window)
        target_row.grid(row=2, column=0, sticky="ew", padx=14, pady=4)
        target_row.columnconfigure(1, weight=1)
        ttk.Label(target_row, text=self._t("Target IP or host")).grid(
            row=0, column=0, sticky="w", padx=(0, 8)
        )
        target = tk.StringVar(value="1.1.1.1")
        target_entry = ttk.Entry(target_row, textvariable=target)
        target_entry.grid(row=0, column=1, sticky="ew")

        report = tk.Text(window, wrap="word", height=16, padx=12, pady=10, state="disabled")
        report.grid(row=3, column=0, sticky="nsew", padx=14, pady=6)
        status = tk.StringVar(value=self._t("Ready. No probes have been sent."))
        ttk.Label(window, textvariable=status, style="Hint.TLabel").grid(
            row=4, column=0, sticky="ew", padx=14, pady=4
        )
        footer = ttk.Frame(window)
        footer.grid(row=5, column=0, sticky="e", padx=14, pady=12)
        run_button = ttk.Button(footer, text=self._t("Run diagnostic"))
        run_button.pack(side="left", padx=(0, 8))
        ttk.Button(footer, text=self._t("Close"), command=window.destroy).pack(side="left")

        closed = False

        def show_report(lines: list[str]) -> None:
            if closed or not window.winfo_exists():
                return
            report.configure(state="normal")
            report.delete("1.0", "end")
            report.insert("1.0", "\n\n".join(self._t(line) for line in lines))
            report.configure(state="disabled")

        def run_check() -> None:
            if closed:
                return
            try:
                host = path_mtu.validate_target(target.get())
            except ValueError as error:
                messagebox.showwarning(self._t("Invalid target"), self._t(str(error)), parent=window)
                return
            approved = messagebox.askyesno(
                self._t("Send diagnostic probes?"),
                self._t(
                    "Send up to eight ICMP ping probes to {target}? The test does not change "
                    "network settings, but the target or network may log these requests."
                ).format(target=host),
                parent=window,
            )
            if not approved:
                return
            run_button.configure(state="disabled")
            target_entry.configure(state="disabled")
            status.set(self._t("Testing packet sizes in the background…"))
            future = self.executor.submit(path_mtu.run_mtu_diagnostic, host)

            def finish() -> None:
                if closed or not window.winfo_exists():
                    return
                if not future.done():
                    window.after(150, finish)
                    return
                run_button.configure(state="normal")
                target_entry.configure(state="normal")
                try:
                    result = future.result()
                    show_report(path_mtu.build_report(result))
                    status.set(self._t("Diagnostic complete: {status}").format(status=result.status))
                except Exception as error:
                    status.set(self._t("Diagnostic failed: {reason}").format(reason=error))

            window.after(150, finish)

        def close_window() -> None:
            nonlocal closed
            closed = True
            window.destroy()

        run_button.configure(command=run_check)
        window.protocol("WM_DELETE_WINDOW", close_window)
        window.bind("<Escape>", lambda _event: close_window())
        window.grab_set()
        make_toplevel_accessible(window, initial_focus=target_entry, close=close_window)

    def open_wifi_threat_center(self) -> None:
        """Run a unified, read-only assessment using existing Wi-Fi evidence sources."""
        import wifi_threat_center as threat_center
        import wifi_evil_twin_detection as evil_twin

        if not site_wifi.is_supported():
            messagebox.showinfo(
                self._t("Not available here"),
                self._t("Wi-Fi Security & Threat Detection Center is currently available on Windows only."),
                parent=self.root,
            )
            return

        window = tk.Toplevel(self.root)
        window.title(self._t("Wi-Fi Security & Threat Detection Center"))
        window.transient(self.root)
        window.geometry("860x620")
        window.minsize(640, 460)
        window.columnconfigure(0, weight=1)
        window.rowconfigure(1, weight=1)

        ttk.Label(
            window, text=self._t("One evidence-based view of your Wi-Fi security"),
            font=("Segoe UI", 14, "bold"),
        ).grid(row=0, column=0, sticky="w", padx=14, pady=(12, 5))
        report = tk.Text(window, wrap="word", padx=12, pady=10, state="disabled")
        report.grid(row=1, column=0, sticky="nsew", padx=14, pady=6)
        status = tk.StringVar(value=self._t("Ready to assess local Wi-Fi metadata."))
        ttk.Label(window, textvariable=status, style="Hint.TLabel").grid(
            row=2, column=0, sticky="ew", padx=14, pady=4
        )
        controls = ttk.Frame(window)
        controls.grid(row=3, column=0, sticky="e", padx=14, pady=12)
        refresh_button = ttk.Button(controls, text=self._t("Run assessment"))
        refresh_button.pack(side="left", padx=(0, 8))
        ttk.Button(
            controls, text=self._t("Trusted AP settings…"),
            command=self.open_wifi_evil_twin_detection,
        ).pack(side="left", padx=(0, 8))
        ttk.Button(
            controls, text=self._t("Live connection monitor…"),
            command=self.open_wifi_connection_security_monitor,
        ).pack(side="left", padx=(0, 8))
        ttk.Button(
            controls, text=self._t("Gateway/DNS monitor…"),
            command=self.open_wifi_gateway_dns_monitor,
        ).pack(side="left", padx=(0, 8))
        close_button = ttk.Button(controls, text=self._t("Close"))
        close_button.pack(side="left")

        closed = False

        def show(lines: list[str]) -> None:
            if closed or not window.winfo_exists():
                return
            report.configure(state="normal")
            report.delete("1.0", "end")
            report.insert("1.0", "\n\n".join(self._t(line) for line in lines))
            report.configure(state="disabled")

        def assess_now() -> None:
            if closed:
                return
            refresh_button.configure(state="disabled")
            status.set(self._t("Reading saved profiles and nearby broadcast metadata in the background…"))

            def collect():
                overview = site_wifi.get_network_overview()
                names = [item.name for item in overview.networks]
                nearby = site_wifi.scan_broadcast_networks(saved_profile_names=names)
                trusted = evil_twin.load_trusted_networks()
                return threat_center.assess(overview, nearby, trusted)

            future = self.executor.submit(collect)

            def poll() -> None:
                if closed or not window.winfo_exists():
                    return
                if not future.done():
                    window.after(150, poll)
                    return
                refresh_button.configure(state="normal")
                try:
                    result = future.result()
                    show(threat_center.build_report(result))
                    score = result["risk_score"]
                    score_text = self._t("not scored") if score is None else f"{score}/100"
                    status.set(self._t(
                        "Assessment complete: {verdict} | Risk score: {score}"
                    ).format(verdict=result["verdict"], score=score_text))
                except Exception as error:
                    show([self._t("Assessment failed: {reason}").format(reason=error)])
                    status.set(self._t("Could not complete the security assessment."))
            window.after(150, poll)

        def close_window() -> None:
            nonlocal closed
            closed = True
            window.destroy()

        refresh_button.configure(command=assess_now)
        close_button.configure(command=close_window)
        window.protocol("WM_DELETE_WINDOW", close_window)
        window.bind("<Escape>", lambda _event: close_window())
        window.grab_set()
        make_toplevel_accessible(window, initial_focus=refresh_button, close=close_window)
        assess_now()

    def open_wifi_threat_watchtower(self) -> None:
        """Continuously watch trusted Wi-Fi metadata and retain local alert history."""
        import wifi_evil_twin_detection as evil_twin
        import wifi_threat_center as threat_center
        import wifi_threat_watchtower as watchtower

        if not site_wifi.is_supported():
            messagebox.showinfo(
                self._t("Not available here"),
                self._t("Wi-Fi Threat Watchtower is currently available on Windows only."),
                parent=self.root,
            )
            return

        window = tk.Toplevel(self.root)
        window.title(self._t("Wi-Fi Threat Watchtower"))
        window.transient(self.root)
        window.geometry("860x620")
        window.minsize(640, 460)
        window.columnconfigure(0, weight=1)
        window.rowconfigure(1, weight=1)

        ttk.Label(
            window, text=self._t("Continuous passive monitoring of trusted Wi-Fi networks"),
            font=("Segoe UI", 14, "bold"),
        ).grid(row=0, column=0, sticky="w", padx=14, pady=(12, 5))
        report = tk.Text(window, wrap="word", padx=12, pady=10, state="disabled")
        report.grid(row=1, column=0, sticky="nsew", padx=14, pady=6)
        status = tk.StringVar(value=self._t("Monitoring is stopped."))
        ttk.Label(window, textvariable=status, style="Hint.TLabel").grid(
            row=2, column=0, sticky="ew", padx=14, pady=4
        )
        controls = ttk.Frame(window)
        controls.grid(row=3, column=0, sticky="ew", padx=14, pady=12)
        ttk.Label(controls, text=self._t("Scan interval (seconds):")).pack(side="left")
        interval_var = tk.StringVar(value="30")
        interval_box = ttk.Spinbox(controls, from_=15, to=3600, increment=5, width=7, textvariable=interval_var)
        interval_box.pack(side="left", padx=(6, 12))
        start_button = ttk.Button(controls, text=self._t("Start monitoring"))
        start_button.pack(side="left", padx=(0, 8))
        stop_button = ttk.Button(controls, text=self._t("Stop"), state="disabled")
        stop_button.pack(side="left", padx=(0, 8))
        history_button = ttk.Button(controls, text=self._t("View alert history"))
        history_button.pack(side="left", padx=(0, 8))
        close_button = ttk.Button(controls, text=self._t("Close"))
        close_button.pack(side="right")

        monitor = None
        closed = False

        def show(lines: list[str]) -> None:
            if closed or not window.winfo_exists():
                return
            report.configure(state="normal")
            report.delete("1.0", "end")
            report.insert("1.0", "\n\n".join(self._t(line) for line in lines))
            report.configure(state="disabled")

        def scan():
            overview = site_wifi.get_network_overview()
            names = [item.name for item in overview.networks]
            nearby = site_wifi.scan_broadcast_networks(saved_profile_names=names)
            trusted = evil_twin.load_trusted_networks()
            return threat_center.assess(overview, nearby, trusted)

        def on_update(result, new_rows, error) -> None:
            def update_ui() -> None:
                if closed or not window.winfo_exists():
                    return
                if error is not None:
                    status.set(self._t("Scan failed: {reason}").format(reason=error))
                    return
                score = result.get("risk_score")
                score_text = self._t("not scored") if score is None else f"{score}/100"
                status.set(self._t(
                    "Monitoring active | {verdict} | Risk: {score} | New alerts: {count}"
                ).format(verdict=result.get("verdict", "UNKNOWN"),
                         score=score_text, count=len(new_rows)))
                if new_rows:
                    lines = ["NEW WI-FI SECURITY FINDINGS", ""]
                    for row in new_rows:
                        lines.extend([
                            f"{row['level'].upper()}: {row['title']}",
                            row["detail"],
                            f"Evidence: {row['source']}",
                            f"Recorded: {row['timestamp']}",
                            "",
                        ])
                    show(lines)
                elif result:
                    show(threat_center.build_report(result))
            try:
                self.root.after(0, update_ui)
            except Exception:
                pass

        def start_monitoring() -> None:
            nonlocal monitor
            if monitor is not None and monitor.running:
                return
            try:
                seconds = int(interval_var.get())
                if seconds < 15 or seconds > 3600:
                    raise ValueError
            except (TypeError, ValueError):
                messagebox.showwarning(
                    self._t("Invalid interval"),
                    self._t("Choose a scan interval between 15 and 3600 seconds."),
                    parent=window,
                )
                return
            monitor = watchtower.ThreatWatchtower(
                scan=scan, on_update=on_update, interval_seconds=seconds,
            )
            start_button.configure(state="disabled")
            stop_button.configure(state="normal")
            interval_box.configure(state="disabled")
            status.set(self._t("Starting first passive scan…"))
            monitor.start()

        def stop_monitoring() -> None:
            nonlocal monitor
            if monitor is not None:
                monitor.stop(timeout=0.5)
                monitor = None
            start_button.configure(state="normal")
            stop_button.configure(state="disabled")
            interval_box.configure(state="normal")
            status.set(self._t("Monitoring stopped. Local alert history is preserved."))

        def view_history() -> None:
            rows = watchtower.load_history()
            show(watchtower.format_history(rows))

        def close_window() -> None:
            nonlocal closed
            closed = True
            if monitor is not None:
                monitor.stop(timeout=0.5)
            window.destroy()

        start_button.configure(command=start_monitoring)
        stop_button.configure(command=stop_monitoring)
        history_button.configure(command=view_history)
        close_button.configure(command=close_window)
        window.protocol("WM_DELETE_WINDOW", close_window)
        window.bind("<Escape>", lambda _event: close_window())
        window.grab_set()
        make_toplevel_accessible(window, initial_focus=start_button, close=close_window)
        show([
            "Watchtower is stopped until you press Start monitoring.",
            "It passively reads Windows WLAN profile and nearby broadcast metadata at your chosen interval.",
            "New findings are stored in a bounded local history. Repeated identical findings do not create duplicate alerts until they disappear and return.",
            "No Wi-Fi passwords, traffic, or device probes are used. No network settings are changed.",
            "A warning is an indicator to verify, not proof of an attack.",
        ])



    def open_network_failure_intelligence(self) -> None:
        """Show cross-platform network trend warnings from bounded local samples."""
        import universal_network_doctor

        window = tk.Toplevel(self.root)
        window.title(self._t("Network Failure Prediction & Root-Cause Intelligence"))
        window.transient(self.root)
        window.geometry("780x570")
        window.minsize(600, 430)
        window.columnconfigure(0, weight=1)
        window.rowconfigure(1, weight=1)

        ttk.Label(
            window,
            text=self._t("Detect recurring failures before they become persistent"),
            font=("Segoe UI", 13, "bold"),
        ).grid(row=0, column=0, sticky="w", padx=14, pady=(12, 6))
        report = tk.Text(window, wrap="word", padx=12, pady=10, state="disabled")
        report.grid(row=1, column=0, sticky="nsew", padx=14, pady=6)
        status = tk.StringVar(value=self._t("Ready. Collect several samples to establish a trend."))
        status_label = ttk.Label(window, textvariable=status, style="Hint.TLabel")
        status_label.grid(row=2, column=0, sticky="ew", padx=14, pady=4)
        make_status_readout_focusable(status_label)
        controls = ttk.Frame(window)
        controls.grid(row=3, column=0, sticky="e", padx=14, pady=12)
        collect_button = ttk.Button(controls, text=self._t("Collect sample"))
        collect_button.pack(side="left", padx=(0, 8))
        start_button = ttk.Button(controls, text=self._t("Start 60-second monitoring"))
        start_button.pack(side="left", padx=(0, 8))
        stop_button = ttk.Button(controls, text=self._t("Stop"), state="disabled")
        stop_button.pack(side="left", padx=(0, 8))
        ttk.Button(controls, text=self._t("Close"), command=window.destroy).pack(side="left")

        records = failure_intelligence.load_history()
        running = False
        closed = False
        busy = False

        def render() -> None:
            report.configure(state="normal")
            report.delete("1.0", "end")
            report.insert("1.0", "\n".join(failure_intelligence.build_report(records)))
            report.configure(state="disabled")

        def schedule_next() -> None:
            if running and not closed:
                window.after(60000, collect)

        def collect() -> None:
            nonlocal busy, records
            if closed or busy:
                return
            busy = True
            collect_button.configure(state="disabled")
            status.set(self._t("Running DNS, TCP, HTTPS and captive-portal checks…"))
            future = self.executor.submit(
                universal_network_doctor.run_diagnostics, timeout=2.5
            )

            def finish() -> None:
                nonlocal busy, records
                if closed or not window.winfo_exists():
                    return
                if not future.done():
                    window.after(150, finish)
                    return
                busy = False
                collect_button.configure(state="normal")
                try:
                    result = future.result()
                    records = failure_intelligence.save_record(result)
                    assessment = failure_intelligence.assess(records)
                    status.set(self._t("Sample saved · {count} total · {risk} risk").format(
                        count=len(records), risk=assessment["risk"].upper()
                    ))
                    render()
                except Exception as error:
                    status.set(self._t("Sample failed: {reason}").format(reason=error))
                schedule_next()

            window.after(150, finish)

        def start() -> None:
            nonlocal running
            if running:
                return
            running = True
            start_button.configure(state="disabled")
            stop_button.configure(state="normal")
            status.set(self._t("Monitoring every 60 seconds. Samples are stored locally."))
            collect()

        def stop() -> None:
            nonlocal running
            running = False
            start_button.configure(state="normal")
            stop_button.configure(state="disabled")
            status.set(self._t("Monitoring stopped. Existing local history is preserved."))
            render()

        def close() -> None:
            nonlocal running, closed
            running = False
            closed = True
            window.destroy()

        collect_button.configure(command=collect)
        start_button.configure(command=start)
        stop_button.configure(command=stop)
        window.protocol("WM_DELETE_WINDOW", close)
        window.bind("<Escape>", lambda _event: close())
        window.grab_set()
        make_toplevel_accessible(window, initial_focus=collect_button)
        render()

    def open_universal_network_doctor(self) -> None:
        """Run cross-platform DNS, TCP, HTTPS, and captive-portal diagnostics."""
        import universal_network_doctor

        window = tk.Toplevel(self.root)
        window.title(self._t("Universal Network Path Doctor"))
        window.transient(self.root)
        window.geometry("760x560")
        window.minsize(580, 420)
        window.columnconfigure(0, weight=1)
        window.rowconfigure(1, weight=1)

        ttk.Label(
            window,
            text=self._t("Find where an internet connection is failing"),
            font=("Segoe UI", 13, "bold"),
        ).grid(row=0, column=0, sticky="w", padx=14, pady=(12, 6))
        report = tk.Text(window, wrap="word", padx=12, pady=10)
        report.grid(row=1, column=0, sticky="nsew", padx=14, pady=6)
        report.configure(state="disabled")
        status = tk.StringVar(value=self._t("Ready. Press Run diagnosis."))
        ttk.Label(window, textvariable=status, style="Hint.TLabel").grid(
            row=2, column=0, sticky="ew", padx=14, pady=4
        )
        controls = ttk.Frame(window)
        controls.grid(row=3, column=0, sticky="e", padx=14, pady=12)
        run_button = ttk.Button(controls, text=self._t("Run diagnosis"))
        run_button.pack(side="left", padx=(0, 8))
        ttk.Button(controls, text=self._t("Close"), command=window.destroy).pack(side="left")

        def show_report(value: str) -> None:
            report.configure(state="normal")
            report.delete("1.0", "end")
            report.insert("1.0", value)
            report.configure(state="disabled")

        def run_check() -> None:
            run_button.configure(state="disabled")
            status.set(self._t("Checking DNS, secure connections, and captive portal…"))
            future = self.executor.submit(
                universal_network_doctor.run_diagnostics, timeout=2.5
            )

            def poll() -> None:
                if not window.winfo_exists():
                    return
                if not future.done():
                    self.root.after(150, poll)
                    return
                run_button.configure(state="normal")
                try:
                    result = future.result()
                    lines = universal_network_doctor.build_report(result)
                    show_report("\n\n".join(self._t(line) for line in lines))
                    status.set(self._t("Diagnosis complete: {state}.").format(state=result["status"].replace("_", " ").title()))
                except Exception as error:
                    status.set(self._t("Diagnosis could not complete."))
                    show_report(self._t("Could not diagnose this connection: {reason}").format(reason=error))

            self.root.after(150, poll)

        run_button.configure(command=run_check)
        window.bind("<Escape>", lambda _event: window.destroy())
        window.grab_set()
        make_toplevel_accessible(window, initial_focus=run_button)

    def open_wifi_environment_drift_intelligence(self) -> None:
        """Learn a local wireless baseline and explain persistent environment changes."""
        import wifi_environment_drift as drift

        if not site_wifi.is_supported():
            messagebox.showinfo(
                self._t("Not available here"),
                self._t("Wi-Fi Environment Change Intelligence is currently available on Windows only."),
                parent=self.root,
            )
            return

        window = tk.Toplevel(self.root)
        window.title(self._t("Wi-Fi Environment Change Intelligence"))
        window.transient(self.root)
        window.geometry("850x600")
        window.minsize(640, 460)
        window.columnconfigure(0, weight=1)
        window.rowconfigure(1, weight=1)

        ttk.Label(
            window,
            text=self._t("Learn your wireless environment and detect persistent changes"),
            font=("Segoe UI", 14, "bold"),
        ).grid(row=0, column=0, sticky="w", padx=14, pady=(12, 5))
        report = tk.Text(window, wrap="word", padx=12, pady=10, state="disabled")
        report.grid(row=1, column=0, sticky="nsew", padx=14, pady=6)
        status = tk.StringVar(value=self._t("Establish a baseline before starting monitoring."))
        ttk.Label(window, textvariable=status, style="Hint.TLabel").grid(
            row=2, column=0, sticky="ew", padx=14, pady=4
        )
        controls = ttk.Frame(window)
        controls.grid(row=3, column=0, sticky="ew", padx=14, pady=12)
        baseline_button = ttk.Button(controls, text=self._t("Establish / reset baseline"))
        baseline_button.pack(side="left", padx=(0, 8))
        start_button = ttk.Button(controls, text=self._t("Start monitoring"))
        start_button.pack(side="left", padx=(0, 8))
        stop_button = ttk.Button(controls, text=self._t("Stop"), state="disabled")
        stop_button.pack(side="left", padx=(0, 8))
        close_button = ttk.Button(controls, text=self._t("Close"))
        close_button.pack(side="right")

        engine = drift.EnvironmentDrift()
        running = False
        busy = False
        closed = False

        def show_report() -> None:
            if closed or not window.winfo_exists():
                return
            report.configure(state="normal")
            report.delete("1.0", "end")
            report.insert("1.0", "\n".join(self._t(line) for line in engine.report_lines()))
            report.configure(state="disabled")

        def capture_environment():
            # Deliberately avoid scan_nearby_networks(): that helper also checks
            # locally saved-key availability. This feature needs broadcast metadata only.
            networks = site_wifi.scan_broadcast_networks()
            interface = site_wifi._fields(site_wifi._run(["wlan", "show", "interfaces"]))
            connected = interface.get("state", "").casefold() == "connected"
            return networks, connected

        def establish() -> None:
            nonlocal busy
            if busy or closed:
                return
            busy = True
            baseline_button.configure(state="disabled")
            start_button.configure(state="disabled")
            status.set(self._t("Capturing passive nearby Wi-Fi metadata…"))
            future = self.executor.submit(capture_environment)

            def finish() -> None:
                nonlocal busy
                if closed or not window.winfo_exists():
                    return
                if not future.done():
                    window.after(150, finish)
                    return
                busy = False
                baseline_button.configure(state="normal")
                start_button.configure(state="normal" if engine.has_baseline else "disabled")
                try:
                    networks, connected = future.result()
                    engine.establish_baseline(networks, connected=connected)
                    status.set(self._t("Baseline saved locally · {count} access points").format(count=len(engine.state["baseline"])))
                    start_button.configure(state="normal")
                    show_report()
                except Exception as error:
                    status.set(self._t("Baseline failed: {reason}").format(reason=error))
            window.after(150, finish)

        def poll() -> None:
            nonlocal busy
            if closed or not running or busy or not window.winfo_exists():
                return
            busy = True
            status.set(self._t("Observing nearby wireless environment…"))
            future = self.executor.submit(capture_environment)

            def finish() -> None:
                nonlocal busy
                if closed or not window.winfo_exists():
                    return
                if not future.done():
                    window.after(150, finish)
                    return
                busy = False
                try:
                    networks, connected = future.result()
                    events = engine.observe(networks, connected=connected)
                    status.set(self._t("Monitoring active · {count} nearby access points · {events} new events").format(
                        count=len(networks), events=len(events)
                    ))
                    show_report()
                except Exception as error:
                    status.set(self._t("Observation failed: {reason}").format(reason=error))
                if running and not closed:
                    window.after(30000, poll)
            window.after(150, finish)

        def start() -> None:
            nonlocal running
            if not engine.has_baseline:
                messagebox.showinfo(
                    self._t("Baseline required"),
                    self._t("Establish a baseline first so changes can be compared with your normal environment."),
                    parent=window,
                )
                return
            running = True
            start_button.configure(state="disabled")
            stop_button.configure(state="normal")
            baseline_button.configure(state="disabled")
            status.set(self._t("Monitoring every 30 seconds."))
            poll()

        def stop() -> None:
            nonlocal running
            running = False
            start_button.configure(state="normal" if engine.has_baseline else "disabled")
            stop_button.configure(state="disabled")
            baseline_button.configure(state="normal")
            status.set(self._t("Monitoring stopped. Your local baseline and timeline are preserved."))

        def close() -> None:
            nonlocal running, closed
            running = False
            closed = True
            window.destroy()

        baseline_button.configure(command=establish)
        start_button.configure(command=start, state="normal" if engine.has_baseline else "disabled")
        stop_button.configure(command=stop)
        close_button.configure(command=close)
        window.protocol("WM_DELETE_WINDOW", close)
        window.bind("<Escape>", lambda _event: close())
        window.grab_set()
        make_toplevel_accessible(window, initial_focus=baseline_button, close=close)
        show_report()



    def open_wifi_interference_intelligence(self) -> None:
        """Estimate nearby-channel contention and correlate it with local quality history."""
        import wifi_interference_intelligence as interference
        import wifi_quality_history

        if not site_wifi.is_supported():
            messagebox.showinfo(
                self._t("Not available here"),
                self._t("Wi-Fi Interference Pattern Intelligence currently uses Windows WLAN metadata."),
                parent=self.root,
            )
            return

        window = tk.Toplevel(self.root)
        window.title(self._t("Wi-Fi Interference Pattern Intelligence"))
        window.transient(self.root)
        window.geometry("820x560")
        window.minsize(620, 440)
        window.columnconfigure(0, weight=1)
        window.rowconfigure(1, weight=1)

        ttk.Label(
            window,
            text=self._t("Estimate nearby channel overlap and compare it with your own connection quality"),
            font=("Segoe UI", 13, "bold"), wraplength=770,
        ).grid(row=0, column=0, sticky="w", padx=14, pady=(14, 6))
        report = tk.Text(window, wrap="word", padx=12, pady=10, state="disabled")
        report.grid(row=1, column=0, sticky="nsew", padx=14, pady=6)
        status = tk.StringVar(value=self._t("Collect a passive environment sample to begin."))
        status_label = ttk.Label(window, textvariable=status, style="Hint.TLabel")
        status_label.grid(row=2, column=0, sticky="ew", padx=14, pady=5)
        make_status_readout_focusable(status_label)
        controls = ttk.Frame(window)
        controls.grid(row=3, column=0, sticky="ew", padx=14, pady=12)
        collect_button = ttk.Button(controls, text=self._t("Collect environment sample"))
        collect_button.pack(side="left", padx=(0, 8))
        refresh_button = ttk.Button(controls, text=self._t("Refresh analysis"))
        refresh_button.pack(side="left", padx=(0, 8))
        ttk.Button(controls, text=self._t("Close"), command=window.destroy).pack(side="right")

        samples = interference.load_history()
        latest = samples[-1] if samples else None
        busy = False
        closed = False

        def render() -> None:
            if closed or not window.winfo_exists():
                return
            lines = interference.build_report(
                latest, samples, wifi_quality_history.load_history()
            )
            report.configure(state="normal")
            report.delete("1.0", "end")
            report.insert("1.0", "\n".join(self._t(line) for line in lines))
            report.configure(state="disabled")

        def collect() -> None:
            nonlocal busy, latest, samples
            if busy or closed:
                return
            busy = True
            collect_button.configure(state="disabled")
            refresh_button.configure(state="disabled")
            status.set(self._t("Reading passive nearby Wi-Fi broadcast metadata…"))

            def capture():
                return site_wifi.scan_broadcast_networks()

            future = self.executor.submit(capture)

            def finish() -> None:
                nonlocal busy, latest, samples
                if closed or not window.winfo_exists():
                    return
                if not future.done():
                    window.after(150, finish)
                    return
                busy = False
                collect_button.configure(state="normal")
                refresh_button.configure(state="normal")
                try:
                    networks = future.result()
                    latest = interference.summarize_environment(networks)
                    samples = interference.save_sample(latest)
                    status.set(self._t("Saved anonymous channel counts for {count} visible access points.").format(
                        count=latest["access_point_count"]
                    ))
                    render()
                except Exception as error:
                    status.set(self._t("Could not collect a sample: {reason}").format(reason=error))
            window.after(150, finish)

        def refresh() -> None:
            render()
            status.set(self._t("Analysis refreshed using the latest local quality history."))

        def close_window() -> None:
            nonlocal closed
            closed = True
            window.destroy()

        collect_button.configure(command=collect)
        refresh_button.configure(command=refresh)
        window.protocol("WM_DELETE_WINDOW", close_window)
        window.bind("<Escape>", lambda _event: close_window())
        window.grab_set()
        make_toplevel_accessible(window, initial_focus=collect_button, close=close_window)
        render()
