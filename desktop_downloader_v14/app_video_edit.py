"""'Edit video' window: trim a clip, pick a thumbnail frame, merge several clips together, or
remove a clip's audio track.

This is its own plain window with the app's existing look (the same style as "Saved Wi-Fi
passwords" and the other small tool windows) rather than a copy of any video-editing program's
layout or icons.

Every edit runs ffmpeg, a separate program that can take anywhere from a moment to a long while
(merging large clips especially). That work always runs on the background executor and is polled
with ``self.root.after``, the same pattern every other window in the app uses, so a slow edit never
freezes this window or the rest of the app.
"""
from __future__ import annotations

import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

import video_editor
from app_support import AUDIO_MEDIA_EXTENSIONS, PLAYABLE_MEDIA_EXTENSIONS, VIDEO_MEDIA_EXTENSIONS
from window_accessibility import make_status_readout_focusable, make_toplevel_accessible

_VIDEO_FILETYPES = [
    ("Video files", " ".join(f"*{ext}" for ext in sorted(VIDEO_MEDIA_EXTENSIONS))),
    ("All files", "*.*"),
]
_AUDIO_FILETYPES = [
    ("Audio files", " ".join(f"*{ext}" for ext in sorted(AUDIO_MEDIA_EXTENSIONS))),
    ("All files", "*.*"),
]


def _parse_timecode(text: str) -> float:
    """Accepts plain seconds ("12.5") or "mm:ss"/"hh:mm:ss"; raises ValueError if it's neither."""
    text = text.strip()
    if not text:
        raise ValueError("empty")
    if ":" not in text:
        return float(text)
    parts = [float(part) for part in text.split(":")]
    seconds = 0.0
    for part in parts:
        seconds = seconds * 60 + part
    return seconds


class VideoEditMixin:
    def open_video_editor(self, initial_path: Path | None = None) -> None:
        window = tk.Toplevel(self.root)
        window.title(self._t("Edit video"))
        window.transient(self.root)
        window.geometry("620x560")
        window.columnconfigure(0, weight=1)
        window.rowconfigure(1, weight=1)

        ttk.Label(
            window, padding=(12, 10, 12, 4), wraplength=590, style="Hint.TLabel",
            text=self._t("Add one or more clips below. Everything here runs on this computer: "
                         "trim a clip, save a frame as its thumbnail, remove its audio, or merge "
                         "several clips together in the order listed."),
        ).grid(row=0, column=0, sticky="we")

        status = tk.StringVar(value="")
        status_label = ttk.Label(window, textvariable=status, style="Hint.TLabel")
        status_label.grid(row=0, column=0, sticky="e", padx=12)
        make_status_readout_focusable(status_label)

        body = ttk.Frame(window)
        body.grid(row=1, column=0, sticky="nsew", padx=12)
        body.columnconfigure(0, weight=1)
        body.rowconfigure(0, weight=1)

        clip_list = tk.Listbox(body, selectmode="browse", height=8, exportselection=False)
        clip_list.grid(row=0, column=0, sticky="nsew")
        clip_scroll = ttk.Scrollbar(body, orient="vertical", command=clip_list.yview)
        clip_scroll.grid(row=0, column=1, sticky="ns")
        clip_list.configure(yscrollcommand=clip_scroll.set)

        clip_buttons = ttk.Frame(body)
        clip_buttons.grid(row=1, column=0, columnspan=2, sticky="we", pady=(4, 10))
        add_clips_button = ttk.Button(clip_buttons, text=self._t("Add clip(s)…"),
                                       command=lambda: add_clips())
        add_clips_button.pack(side="left")
        ttk.Button(clip_buttons, text=self._t("Remove"),
                   command=lambda: remove_selected()).pack(side="left", padx=(8, 0))
        ttk.Button(clip_buttons, text=self._t("Move up"),
                   command=lambda: move_selected(-1)).pack(side="left", padx=(8, 0))
        ttk.Button(clip_buttons, text=self._t("Move down"),
                   command=lambda: move_selected(1)).pack(side="left", padx=(8, 0))

        clips: list[Path] = []

        def refresh_clip_list(select_index: int | None = None) -> None:
            clip_list.delete(0, "end")
            for path in clips:
                clip_list.insert("end", path.name)
            if select_index is not None and 0 <= select_index < len(clips):
                clip_list.selection_clear(0, "end")
                clip_list.selection_set(select_index)

        def add_clips() -> None:
            chosen = filedialog.askopenfilenames(
                parent=window, title=self._t("Add clips"), filetypes=_VIDEO_FILETYPES)
            if not chosen:
                return
            for text in chosen:
                clips.append(Path(text))
            refresh_clip_list(select_index=len(clips) - 1)

        def selected_index() -> int | None:
            selection = clip_list.curselection()
            return selection[0] if selection else None

        def remove_selected() -> None:
            index = selected_index()
            if index is None:
                return
            del clips[index]
            refresh_clip_list()

        def move_selected(step: int) -> None:
            index = selected_index()
            if index is None:
                return
            new_index = index + step
            if not 0 <= new_index < len(clips):
                return
            clips[index], clips[new_index] = clips[new_index], clips[index]
            refresh_clip_list(select_index=new_index)

        # --- Trim -------------------------------------------------------------------------
        trim_frame = ttk.LabelFrame(window, text=self._t("Trim the selected clip"), padding=10)
        trim_frame.grid(row=2, column=0, sticky="we", padx=12, pady=(0, 8))
        ttk.Label(trim_frame, text=self._t("Start")).grid(row=0, column=0)
        start_entry = ttk.Entry(trim_frame, width=10)
        start_entry.insert(0, "0")
        start_entry.grid(row=0, column=1, padx=(4, 12))
        ttk.Label(trim_frame, text=self._t("End (blank = to the end)")).grid(row=0, column=2)
        end_entry = ttk.Entry(trim_frame, width=10)
        end_entry.grid(row=0, column=3, padx=(4, 12))
        trim_button = ttk.Button(trim_frame, text=self._t("Save trimmed clip…"),
                                  command=lambda: do_trim())
        trim_button.grid(row=0, column=4)
        ttk.Label(trim_frame, text=self._t("Times are seconds, or mm:ss / hh:mm:ss."),
                  style="Hint.TLabel").grid(row=1, column=0, columnspan=5, sticky="w", pady=(4, 0))

        # --- Thumbnail ----------------------------------------------------------------------
        thumb_frame = ttk.LabelFrame(window, text=self._t("Choose a thumbnail frame"), padding=10)
        thumb_frame.grid(row=3, column=0, sticky="we", padx=12, pady=(0, 8))
        ttk.Label(thumb_frame, text=self._t("At")).grid(row=0, column=0)
        thumbnail_entry = ttk.Entry(thumb_frame, width=10)
        thumbnail_entry.insert(0, "0")
        thumbnail_entry.grid(row=0, column=1, padx=(4, 12))
        thumbnail_button = ttk.Button(thumb_frame, text=self._t("Save thumbnail…"),
                                      command=lambda: do_thumbnail())
        thumbnail_button.grid(row=0, column=2)

        # --- Audio ----------------------------------------------------------------------------
        audio_frame = ttk.LabelFrame(window, text=self._t("Audio"), padding=10)
        audio_frame.grid(row=4, column=0, sticky="we", padx=12, pady=(0, 8))
        audio_button = ttk.Button(audio_frame, text=self._t("Remove audio track…"),
                                   command=lambda: do_remove_audio())
        audio_button.pack(side="left")
        replace_audio_button = ttk.Button(audio_frame, text=self._t("Replace audio track…"),
                                          command=lambda: do_replace_audio())
        replace_audio_button.pack(side="left", padx=(8, 0))

        # --- Merge ----------------------------------------------------------------------------
        merge_frame = ttk.LabelFrame(window, text=self._t("Merge all listed clips, in order"),
                                      padding=10)
        merge_frame.grid(row=5, column=0, sticky="we", padx=12, pady=(0, 8))
        merge_button = ttk.Button(merge_frame, text=self._t("Merge clips…"),
                                  command=lambda: do_merge())
        merge_button.pack(side="left")

        action_buttons = (trim_button, thumbnail_button, audio_button, replace_audio_button, merge_button)

        close_bar = ttk.Frame(window)
        close_bar.grid(row=6, column=0, sticky="e", padx=12, pady=(0, 10))
        ttk.Button(close_bar, text=self._t("Close"), command=window.destroy).pack(side="left")

        def set_busy(busy: bool) -> None:
            state = "disabled" if busy else "normal"
            for button in action_buttons:
                button.configure(state=state)

        def selected_clip() -> Path | None:
            index = selected_index()
            if index is None:
                if clips:
                    messagebox.showinfo(
                        self._t("Pick a clip"),
                        self._t("Select a clip from the list first."), parent=window)
                return None
            return clips[index]

        def run_edit(work, on_success, *, busy_message: str) -> None:
            """Submit ``work`` (a zero-argument callable) to the executor and poll for it,
            reporting a VideoEditError (or any other failure) without freezing the window."""
            set_busy(True)
            status.set(busy_message)
            future = self.executor.submit(work)

            def check() -> None:
                if not window.winfo_exists():
                    return
                if not future.done():
                    self.root.after(150, check)
                    return
                set_busy(False)
                status.set("")
                try:
                    future.result()
                except video_editor.VideoEditError as error:
                    messagebox.showerror(self._t("Could not finish that edit"), str(error),
                                          parent=window)
                    return
                except Exception as error:  # pragma: no cover - unexpected ffmpeg/OS failure
                    messagebox.showerror(self._t("Could not finish that edit"), str(error),
                                          parent=window)
                    return
                on_success()

            self.root.after(150, check)

        def do_trim() -> None:
            source = selected_clip()
            if source is None:
                return
            try:
                start_seconds = _parse_timecode(start_entry.get())
                end_text = end_entry.get().strip()
                end_seconds = _parse_timecode(end_text) if end_text else None
            except ValueError:
                messagebox.showerror(
                    self._t("Check the times"),
                    self._t("Enter the start (and, optionally, end) as seconds or mm:ss."),
                    parent=window)
                return
            destination_text = filedialog.asksaveasfilename(
                parent=window, title=self._t("Save trimmed clip"),
                defaultextension=source.suffix or ".mp4", initialfile=f"{source.stem}-trim{source.suffix or '.mp4'}",
                filetypes=_VIDEO_FILETYPES)
            if not destination_text:
                return
            destination = Path(destination_text)
            run_edit(
                lambda: video_editor.trim_clip(source, destination, start_seconds, end_seconds),
                lambda: messagebox.showinfo(self._t("Saved"),
                                            self._t("Trimmed clip saved to {name}.").format(name=destination.name),
                                            parent=window),
                busy_message=self._t("Trimming…"),
            )

        def do_thumbnail() -> None:
            source = selected_clip()
            if source is None:
                return
            try:
                timestamp_seconds = _parse_timecode(thumbnail_entry.get())
            except ValueError:
                messagebox.showerror(
                    self._t("Check the time"),
                    self._t("Enter the timestamp as seconds or mm:ss."), parent=window)
                return
            destination_text = filedialog.asksaveasfilename(
                parent=window, title=self._t("Save thumbnail"), defaultextension=".png",
                initialfile=f"{source.stem}-thumbnail.png",
                filetypes=[("PNG image", "*.png"), ("All files", "*.*")])
            if not destination_text:
                return
            destination = Path(destination_text)
            run_edit(
                lambda: video_editor.extract_frame(source, destination, timestamp_seconds),
                lambda: messagebox.showinfo(self._t("Saved"),
                                            self._t("Thumbnail saved to {name}.").format(name=destination.name),
                                            parent=window),
                busy_message=self._t("Saving the frame…"),
            )

        def do_remove_audio() -> None:
            source = selected_clip()
            if source is None:
                return
            destination_text = filedialog.asksaveasfilename(
                parent=window, title=self._t("Save without audio"),
                defaultextension=source.suffix or ".mp4",
                initialfile=f"{source.stem}-no-audio{source.suffix or '.mp4'}",
                filetypes=_VIDEO_FILETYPES)
            if not destination_text:
                return
            destination = Path(destination_text)
            run_edit(
                lambda: video_editor.remove_audio(source, destination),
                lambda: messagebox.showinfo(self._t("Saved"),
                                            self._t("Clip without audio saved to {name}.").format(name=destination.name),
                                            parent=window),
                busy_message=self._t("Removing the audio track…"),
            )

        def do_replace_audio() -> None:
            source = selected_clip()
            if source is None:
                return
            audio_text = filedialog.askopenfilename(
                parent=window, title=self._t("Choose the new audio file"),
                filetypes=_AUDIO_FILETYPES)
            if not audio_text:
                return
            audio_source = Path(audio_text)
            destination_text = filedialog.asksaveasfilename(
                parent=window, title=self._t("Save with the new audio"),
                defaultextension=source.suffix or ".mp4",
                initialfile=f"{source.stem}-new-audio{source.suffix or '.mp4'}",
                filetypes=_VIDEO_FILETYPES)
            if not destination_text:
                return
            destination = Path(destination_text)
            run_edit(
                lambda: video_editor.replace_audio(source, audio_source, destination),
                lambda: messagebox.showinfo(self._t("Saved"),
                                            self._t("Clip with the new audio saved to {name}.").format(name=destination.name),
                                            parent=window),
                busy_message=self._t("Replacing the audio track…"),
            )

        def do_merge() -> None:
            if len(clips) < 2:
                messagebox.showinfo(
                    self._t("Add more clips"),
                    self._t("Add at least two clips to merge them."), parent=window)
                return
            destination_text = filedialog.asksaveasfilename(
                parent=window, title=self._t("Save merged video"), defaultextension=".mp4",
                initialfile="merged.mp4", filetypes=_VIDEO_FILETYPES)
            if not destination_text:
                return
            destination = Path(destination_text)
            ordered_clips = list(clips)
            run_edit(
                lambda: video_editor.merge_clips(ordered_clips, destination),
                lambda: messagebox.showinfo(self._t("Saved"),
                                            self._t("Merged video saved to {name}.").format(name=destination.name),
                                            parent=window),
                busy_message=self._t("Merging clips…"),
            )

        if initial_path is not None:
            clips.append(Path(initial_path))
            refresh_clip_list(select_index=0)

        window.update_idletasks()
        window.geometry("+%d+%d" % (self.root.winfo_rootx() + 60, self.root.winfo_rooty() + 40))
        window.grab_set()
        make_toplevel_accessible(window, initial_focus=add_clips_button)

    def open_video_editor_for_selected(self) -> None:
        """Entry point from the Tools & utilities menu: starts with the currently selected
        download's file already added, when there is one playable video selected."""
        path = None
        get_selected_media_path = getattr(self, "_selected_media_path", None)
        if callable(get_selected_media_path):
            try:
                candidate = get_selected_media_path()
            except Exception:
                candidate = None
            if candidate is not None and Path(candidate).suffix.lower() in PLAYABLE_MEDIA_EXTENSIONS:
                path = Path(candidate)
        self.open_video_editor(initial_path=path)
