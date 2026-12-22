from __future__ import annotations

import threading
import time

from app_support import (
    datetime,
    os,
    shutil,
    subprocess,
    sys,
    tk,
    Callable,
    Future,
    Path,
    filedialog,
    messagebox,
    ttk,
    urlsplit,
    RequestException,
    convert_docx_to_pdf,
    convert_pdf_to_docx,
    _ffmpeg_directory,
    extract_archive,
    convert_image,
    resize_image,
    scrape_image_urls,
    strip_exif,
    PLAYABLE_MEDIA_EXTENSIONS,
    VIDEO_MEDIA_EXTENSIONS,
    AUDIO_MEDIA_EXTENSIONS,
    _convert_media_to_mp3,
    probe_audio_streams,
    extract_video_thumbnail,
    create_zip_archive,
    parse_custom_headers,
    calculate_checksum,
)

_VLC_DLL_DIRECTORY = None
_IN_APP_PLAYBACK_RATES = ("0.5x", "1.0x", "1.5x", "2.0x")
_AUDIO_SWITCH_VERIFY_DELAY_MS = 250
_AUDIO_SWITCH_MAX_ATTEMPTS = 8
END_MARGIN_MS_FOR_RESUME = 5000
# Keys the Smart Player handles: arrows seek/volume, B = next audio track,
# V = subtitles on/off (same letters VLC uses).
_PLAYBACK_KEY_SEQUENCES = (
    "<Left>", "<Right>", "<Up>", "<Down>",
    "<KeyPress-b>", "<KeyPress-B>", "<KeyPress-v>", "<KeyPress-V>",
)


def _preferred_audio_language_matches(preferred: str, language: str, title: str) -> bool:
    """Match preferred English/Hindi tracks across ISO 639-1 and 639-2 tags."""
    preference = (preferred or "").casefold()
    language_tag = (language or "").casefold().replace("_", "-").split("-", 1)[0]
    track_title = (title or "").casefold()

    if "hin" in preference or "hindi" in preference:
        return language_tag in {"hi", "hin"} or "hindi" in track_title
    if "eng" in preference or "english" in preference:
        return language_tag in {"en", "eng"} or "english" in track_title
    return False


class MediaMixin:
    def _preview_thumbnail_target_size(self) -> tuple[int, int]:
        """How large a static preview thumbnail (video-load fallback, or a selected image file)
        should be drawn. A fixed small cap (260x180 / 200x200) made the preview look tiny
        regardless of how much room the Smart VLC Player card actually had, especially once the
        preview pane was widened on larger windows - fit the current stage area instead, with a
        floor and ceiling so it stays reasonable when the stage hasn't been laid out yet (e.g. in
        tests) or is unusually large.
        """
        holder = getattr(self, "_preview_stage_holder", None)
        width = height = 0
        if holder is not None:
            try:
                if holder.winfo_exists():
                    width, height = holder.winfo_width(), holder.winfo_height()
            except tk.TclError:
                width = height = 0
        if width <= 1 or height <= 1:
            width, height = 420, 260
        return max(160, min(960, width - 12)), max(120, min(720, height - 12))

    def _integrity_guard(self, job_id: str) -> bool:
        baseline = getattr(self, "_integrity_baselines", {}).get(job_id)
        if baseline is None:
            return True
        path, expected_digest = baseline
        try:
            actual_digest = calculate_checksum(path, "sha256")
        except OSError as error:
            messagebox.showerror(
                "Integrity check failed",
                f"The downloaded file is missing or unreadable:\n{path}\n\n{error}",
                parent=self.root,
            )
            return False
        if actual_digest.casefold() != expected_digest.casefold():
            messagebox.showerror(
                "File changed after download",
                f"SHA-256 verification failed for:\n{path}\n\n"
                f"Expected: {expected_digest}\nActual: {actual_digest}\n\n"
                "The file was not opened or extracted.",
                parent=self.root,
            )
            return False
        return True

    def _prompt_audio_track_selection(self, streams: list[dict], parent=None) -> dict | None:
        """Prompt user to choose which audio track to convert from a multi-track media file."""
        if not streams:
            return None
        if len(streams) == 1:
            return streams[0]

        dialog = tk.Toplevel(parent or getattr(self, "root", None))
        dialog.title(self._t("Select Audio Track to Convert"))
        dialog.transient(parent or getattr(self, "root", None))
        dialog.resizable(False, False)
        dialog.configure(background="#202020", padx=16, pady=16)

        ttk.Label(
            dialog,
            text=self._t("This media file contains multiple audio tracks.\nSelect which track you want to convert to MP3:"),
            style="Card.TLabel",
            wraplength=380,
            justify="left",
        ).pack(anchor="w", pady=(0, 12))

        options_map: dict[str, dict] = {}
        display_names: list[str] = []
        preferred = ""
        if hasattr(self, "audio_languages") and hasattr(self.audio_languages, "get"):
            preferred = (self.audio_languages.get() or "").lower()

        default_choice = None

        for stream in streams:
            idx = stream.get("index")
            lang = stream.get("language") or "und"
            title = stream.get("title") or ""
            codec = stream.get("codec") or ""
            parts = []
            if title:
                parts.append(title)
            if lang and lang != "und":
                parts.append(f"[{lang}]")
            if codec:
                parts.append(f"({codec})")
            desc = " ".join(parts) if parts else f"Audio stream #{idx}"
            label = f"Stream #{idx}: {desc}"
            options_map[label] = stream
            display_names.append(label)

            if default_choice is None and _preferred_audio_language_matches(
                preferred, lang, title
            ):
                default_choice = label

        if default_choice is None and display_names:
            default_choice = display_names[0]

        choice_var = tk.StringVar(value=default_choice or "")
        combo = ttk.Combobox(
            dialog,
            textvariable=choice_var,
            values=display_names,
            state="readonly",
            width=45,
        )
        combo.pack(anchor="w", pady=(0, 16))

        result: dict[str, dict | None] = {"selected": None}

        def on_ok():
            selected_label = choice_var.get()
            result["selected"] = options_map.get(selected_label)
            dialog.destroy()

        def on_cancel():
            dialog.destroy()

        button_row = ttk.Frame(dialog)
        button_row.pack(anchor="e")
        ttk.Button(button_row, text=self._t("Cancel"), command=on_cancel).pack(side="right", padx=(8, 0))
        ttk.Button(button_row, text=self._t("Convert"), command=on_ok).pack(side="right")

        dialog.protocol("WM_DELETE_WINDOW", on_cancel)
        try:
            dialog.grab_set()
            dialog.wait_window()
        except Exception:
            pass
        return result["selected"]

    def convert_local_file_to_mp3(self) -> None:
        source_name = filedialog.askopenfilename(
            parent=self.root,
            title="Choose a local audio or video file",
            filetypes=(
                ("Media files", "*.aac *.avi *.flac *.m4a *.mkv *.mov *.mp3 *.mp4 *.mpeg *.mpg *.ogg *.wav *.webm *.wmv"),
                ("All files", "*.*"),
            ),
        )
        if not source_name:
            return
        ffmpeg_directory = _ffmpeg_directory()
        if ffmpeg_directory is None:
            messagebox.showerror(
                "FFmpeg is required",
                "Install FFmpeg to convert local files to MP3, then restart Smart Downloader.",
                parent=self.root,
            )
            return
        source = Path(source_name)
        self.progress_summary.set(f"Checking audio tracks: {source.name}")
        probe_future = self.executor.submit(probe_audio_streams, source, ffmpeg_directory)

        def after_probe() -> None:
            if not probe_future.done():
                self.root.after(100, after_probe)
                return
            try:
                streams = probe_future.result()
            except Exception as error:
                self.progress_summary.set("")
                messagebox.showerror("Could not read this file", str(error), parent=self.root)
                return
            self.progress_summary.set("")
            self._convert_local_file_to_mp3_after_probe(source, ffmpeg_directory, streams)

        self.root.after(100, after_probe)

    def _convert_local_file_to_mp3_after_probe(self, source: Path, ffmpeg_directory, streams: list) -> None:
        chosen_stream_index: int | None = None
        chosen_suffix = ""
        if len(streams) > 1:
            selected_info = self._prompt_audio_track_selection(streams, parent=self.root)
            if selected_info is None:
                return
            chosen_stream_index = selected_info.get("index")
            lang = selected_info.get("language")
            title = selected_info.get("title")
            tag = title or (lang if lang != "und" else "")
            if tag:
                chosen_suffix = f" ({tag})"
        elif len(streams) == 1:
            chosen_stream_index = streams[0].get("index")

        if source.suffix.lower() == ".mp3":
            initial_name = f"{source.stem}{chosen_suffix}_converted.mp3"
        else:
            initial_name = f"{source.stem}{chosen_suffix}.mp3"

        destination_name = filedialog.asksaveasfilename(
            parent=self.root,
            title="Save MP3 file",
            initialdir=str(source.parent),
            initialfile=initial_name,
            defaultextension=".mp3",
            filetypes=(("MP3 audio", "*.mp3"),),
        )
        if not destination_name:
            return
        destination = Path(destination_name)
        if destination.suffix.lower() != ".mp3":
            messagebox.showerror(
                "Choose an MP3 filename",
                "The output filename must end in .mp3.",
                parent=self.root,
            )
            return
        if source.resolve() == destination.resolve():
            messagebox.showerror(
                "Choose a different output file",
                "The converted MP3 must not overwrite the source file.",
                parent=self.root,
            )
            return

        self.progress_summary.set(f"Converting local file to MP3: {source.name}")
        future = self.executor.submit(
            _convert_media_to_mp3, source, destination, ffmpeg_directory, chosen_stream_index,
        )

        def conversion_finished(completed: Future[None]) -> None:
            try:
                completed.result()
            except Exception as error:
                self.events.put(("conversion_failed", str(error)))
            else:
                self.events.put(("conversion_complete", str(destination)))

        future.add_done_callback(conversion_finished)

    def convert_docx_file_to_pdf(self) -> None:
        self._convert_document_file(
            ".docx", ".pdf", convert_docx_to_pdf, "Convert DOCX to PDF"
        )

    def convert_pdf_file_to_docx(self) -> None:
        self._convert_document_file(
            ".pdf", ".docx", convert_pdf_to_docx, "Convert PDF to DOCX"
        )

    def _convert_document_file(
        self,
        source_extension: str,
        output_extension: str,
        converter: Callable[..., Path],
        title: str,
    ) -> None:
        source_name = filedialog.askopenfilename(
            parent=self.root,
            title=f"Choose a {source_extension[1:].upper()} file",
            filetypes=(
                (f"{source_extension[1:].upper()} files", f"*{source_extension}"),
                ("All files", "*.*"),
            ),
        )
        if not source_name:
            return
        source = Path(source_name)
        output_name = filedialog.asksaveasfilename(
            parent=self.root,
            title=f"Save converted {output_extension[1:].upper()} file",
            initialdir=str(source.parent),
            initialfile=f"{source.stem}{output_extension}",
            defaultextension=output_extension,
            filetypes=(
                (f"{output_extension[1:].upper()} files", f"*{output_extension}"),
            ),
            confirmoverwrite=True,
        )
        if not output_name:
            return
        output = Path(output_name)
        if output.suffix.lower() != output_extension:
            messagebox.showerror(
                "Choose the correct output format",
                f"The output filename must end in {output_extension}.",
                parent=self.root,
            )
            return
        self._process_document(
            lambda: converter(source, output, overwrite=True),
            title,
        )

    def _process_document(self, operation, description: str) -> None:
        future = self.executor.submit(operation)

        def check_result() -> None:
            if not future.done():
                self.root.after(100, check_result)
                return
            try:
                result = future.result()
            except Exception as error:
                messagebox.showerror(f"{description} failed", str(error), parent=self.root)
                return
            messagebox.showinfo(description, f"Saved converted file:\n{result}", parent=self.root)

        self.root.after(100, check_result)

    def convert_local_files_to_markdown(self) -> None:
        from file_markdown import FILE_DIALOG_TYPES, convert_files

        selected = filedialog.askopenfilenames(
            parent=self.root,
            title="Choose files to convert to Markdown",
            filetypes=FILE_DIALOG_TYPES,
        )
        if not selected:
            return
        source_paths = [Path(name) for name in selected]
        initial_directory = self.destination.get().strip() or str(source_paths[0].parent)
        output_parent = filedialog.askdirectory(
            parent=self.root,
            title="Choose where to save the Markdown reports",
            initialdir=initial_directory,
            mustexist=True,
        )
        if not output_parent:
            return
        self._process_document(
            lambda: convert_files(source_paths, Path(output_parent)),
            "Convert files to Markdown",
        )

    def _start_gallery_scan(self, page_url: str) -> None:
        try:
            parsed = urlsplit(page_url)
        except ValueError:
            messagebox.showerror("Invalid page link", "Enter a valid public HTTP or HTTPS page link.")
            return
        if parsed.scheme.lower() not in {"http", "https"} or not parsed.hostname:
            messagebox.showerror("Invalid page link", "Enter a valid public HTTP or HTTPS page link.")
            return
        if not self.destination.get().strip():
            messagebox.showerror("Choose a folder", "Select where downloaded images should be saved.")
            return
        if self.expected_checksum.get().strip():
            messagebox.showerror("Checksum unavailable", "A single checksum cannot verify an image gallery.")
            return
        try:
            headers = parse_custom_headers(
                self.custom_headers_text.get("1.0", "end-1c").splitlines()
                if hasattr(self, "custom_headers_text")
                else ()
            )
        except ValueError as error:
            messagebox.showerror("Invalid HTTP headers", str(error), parent=self.root)
            return
        self.progress_summary.set("Scanning the page for image links…")
        future = self.executor.submit(scrape_image_urls, page_url, headers=headers)

        def check_result() -> None:
            if not future.done():
                self.root.after(100, check_result)
                return
            try:
                image_urls = future.result()
            except (RequestException, OSError, ValueError) as error:
                messagebox.showerror("Could not scan image page", str(error))
                return
            if not image_urls:
                messagebox.showinfo("No images found", "No supported image links were found on that page.")
                return
            preview = "\n".join(image_urls[:20])
            if len(image_urls) > 20:
                preview += f"\n… and {len(image_urls) - 20} more"
            if not messagebox.askyesno(
                "Image gallery found",
                f"Found {len(image_urls)} image(s):\n\n{preview}\n\nDownload all to the selected folder?",
            ):
                return
            previous_source = self.source.get()
            previous_mode = self.mode.get()
            try:
                self.source.set("Direct file")
                self.mode.set("Video")
                accepted, _ = self._add_batch_urls(image_urls)
            finally:
                self.source.set(previous_source)
                self.mode.set(previous_mode)
            self.progress_summary.set(f"Added {accepted} of {len(image_urls)} gallery image(s).")

        self.root.after(100, check_result)

    def _show_image_context_menu(self, event) -> None:
        row_id = self.jobs.identify_row(event.y)
        if not row_id:
            return
        self.jobs.selection_set(row_id)
        menu = tk.Menu(self.root, tearoff=False)
        self._style_context_menu(menu)
        menu.add_command(
            label="Open selected file or folder",
            command=self.open_selected_location,
        )
        menu.add_command(
            label="Play selected audio/video",
            command=self.play_selected_media,
        )
        menu.add_command(
            label="Open in system player",
            command=self.open_selected_media_in_system_player,
        )
        menu.add_command(label="Resume / retry", command=self.resume_selected)
        menu.add_command(
            label="Extract selected archive",
            command=self.extract_selected_archive,
        )
        menu.add_separator()
        path = self._selected_output_path()
        if (
            path is not None
            and path.is_file()
            and path.suffix.lower() in {".avif", ".gif", ".jpeg", ".jpg", ".png", ".webp"}
        ):
            self._add_image_tools(menu, path)
        menu.tk_popup(event.x_root, event.y_root)

    def _selected_output_path(self) -> Path | None:
        selected = self.jobs.selection()
        if not selected:
            return None
        job_id = selected[0]
        details = self.jobs.set(job_id, "details").strip()
        if details:
            candidate = Path(details).expanduser()
            if candidate.is_absolute() and candidate.exists():
                return candidate
        path = self._download_paths.get(job_id)
        return path if path is not None and path.exists() else None

    def _add_image_tools(self, menu: tk.Menu, path: Path) -> None:
        menu.add_command(
            label="Strip EXIF (save copy)",
            command=lambda: self._process_image(
                lambda: strip_exif(path), "Strip image metadata"
            ),
        )
        convert_menu = tk.Menu(menu, tearoff=False)
        self._style_context_menu(convert_menu)
        for label, image_format in (
            ("PNG", "PNG"),
            ("JPEG", "JPEG"),
            ("WebP", "WEBP"),
            ("AVIF", "AVIF"),
        ):
            convert_menu.add_command(
                label=label,
                command=lambda fmt=image_format, name=label: self._process_image(
                    lambda: convert_image(path, fmt), f"Convert to {name}"
                ),
            )
        menu.add_cascade(label="Convert image to", menu=convert_menu)
        menu.add_command(
            label="Resize image…",
            command=lambda: self._resize_selected_image(path),
        )

    def open_selected_image_tools(self) -> None:
        selected = self.jobs.selection()
        if selected and not self._integrity_guard(selected[0]):
            return
        path = self._selected_output_path()
        if (
            path is None
            or not path.is_file()
            or path.suffix.lower()
            not in {".avif", ".gif", ".jpeg", ".jpg", ".png", ".webp"}
        ):
            image_name = filedialog.askopenfilename(
                parent=self.root,
                title="Choose an image to edit",
                filetypes=(
                    ("Images", "*.avif *.gif *.jpeg *.jpg *.png *.webp"),
                    ("All files", "*.*"),
                ),
            )
            if not image_name:
                return
            path = Path(image_name)
            if path.suffix.lower() not in {
                ".avif", ".gif", ".jpeg", ".jpg", ".png", ".webp",
            }:
                messagebox.showerror(
                    "Unsupported image",
                    "Choose an AVIF, GIF, JPEG, PNG, or WebP image.",
                    parent=self.root,
                )
                return
        menu = tk.Menu(self.root, tearoff=False)
        self._style_context_menu(menu)
        self._add_image_tools(menu, path)
        menu.tk_popup(
            self.root.winfo_rootx() + 80,
            self.root.winfo_rooty() + 180,
        )

    def extract_selected_archive(self) -> None:
        selected = self.jobs.selection()
        if selected and not self._integrity_guard(selected[0]):
            return
        path = self._selected_output_path()
        if path is None or not path.is_file():
            messagebox.showinfo(
                "Select a downloaded archive",
                "Select a completed ZIP, RAR, or TAR archive in the queue.",
                parent=self.root,
            )
            return
        if path.suffix.lower() not in {
            ".zip", ".rar", ".tar", ".tgz", ".gz", ".bz2", ".xz",
        }:
            messagebox.showinfo(
                "Unsupported archive",
                "Supported archives are ZIP, RAR, TAR, TGZ, TAR.GZ, TAR.BZ2, and TAR.XZ.",
                parent=self.root,
            )
            return
        self._run_local_file_action(
            lambda: extract_archive(path),
            "Extract archive",
            parent=path.parent,
        )

    def extract_local_archive(self) -> None:
        archive_name = filedialog.askopenfilename(
            parent=self.root,
            title="Choose an archive to extract",
            filetypes=(
                (
                    "Supported archives",
                    "*.zip *.rar *.tar *.tgz *.tar.gz *.tar.bz2 *.tar.xz",
                ),
                ("All files", "*.*"),
            ),
        )
        if not archive_name:
            return
        archive_path = Path(archive_name)
        self._run_local_file_action(
            lambda: extract_archive(archive_path),
            "Extract archive",
            parent=archive_path.parent,
        )

    def create_zip_from_file(self) -> None:
        source_name = filedialog.askopenfilename(
            parent=self.root,
            title="Choose a file to add to a ZIP archive",
            filetypes=(("All files", "*.*"),),
        )
        if source_name:
            self._save_zip_archive(Path(source_name))

    def create_zip_from_folder(self) -> None:
        source_name = filedialog.askdirectory(
            parent=self.root,
            title="Choose a folder to add to a ZIP archive",
            mustexist=True,
        )
        if source_name:
            self._save_zip_archive(Path(source_name))

    def _save_zip_archive(self, source: Path) -> None:
        default_name = f"{source.stem if source.is_file() else source.name}.zip"
        destination_name = filedialog.asksaveasfilename(
            parent=self.root,
            title="Save ZIP archive",
            initialdir=str(source.parent),
            initialfile=default_name,
            defaultextension=".zip",
            filetypes=(("ZIP archives", "*.zip"),),
            confirmoverwrite=True,
        )
        if not destination_name:
            return
        destination = Path(destination_name)
        if destination.suffix.lower() != ".zip":
            messagebox.showerror(
                "Choose a ZIP filename",
                "The output filename must end in .zip.",
                parent=self.root,
            )
            return
        self._run_local_file_action(
            lambda: create_zip_archive(source, destination, overwrite=True),
            "Create ZIP archive",
            parent=destination.parent,
        )

    def _run_local_file_action(self, operation, title: str, parent: Path) -> None:
        future = self.executor.submit(operation)

        def check_result() -> None:
            if not future.done():
                self.root.after(100, check_result)
                return
            try:
                result = future.result()
            except (OSError, ValueError, RuntimeError) as error:
                messagebox.showerror(f"{title} failed", str(error), parent=self.root)
                return
            if result is None:
                messagebox.showinfo(
                    title,
                    "This file type is not a supported archive.",
                    parent=self.root,
                )
                return
            self.progress_summary.set(f"{title} complete: {result}")
            messagebox.showinfo(
                f"{title} complete",
                f"Saved to:\n{result}",
                parent=self.root,
            )
            self._open_path(Path(result))

        self.root.after(100, check_result)

    def play_selected_media(self) -> None:
        path = self._selected_media_path()
        if path is None:
            return
        current_path = getattr(self, "_in_app_media_path", None)
        player = getattr(self, "_in_app_player", None)
        if (
            player is not None
            and current_path is not None
            and Path(current_path) == path.resolve()
        ):
            self._toggle_in_app_playback()
            return
        try:
            self._play_media_in_app(path)
        except (AttributeError, ImportError, OSError, RuntimeError) as error:
            if messagebox.askyesno(
                self._t("In-app playback unavailable"),
                self._t("VLC is required for in-app playback. Open this file in your system player instead?")
                + f"\n\n{error}",
                parent=self.root,
            ):
                self.open_media_in_system_player(path)

    def play_selected_media_in_preview(self) -> None:
        selected = self.jobs.selection()
        choices = getattr(self, "_preview_video_choices", {})
        choice = getattr(self, "preview_video_choice", None)
        path = choices.get(choice.get()) if choice is not None else None
        if path is None:
            path = getattr(self, "_local_media_path", None)
        if path is None and selected:
            if not self._integrity_guard(selected[0]):
                return
            path = self._selected_output_path()
        if selected and (path is None or not path.is_file()):
            path = self._growing_file_for_job(selected[0]) or path
        if path is not None and path.name.casefold().endswith(".part") and path.is_file():
            self._watch_growing(path)
            return
        if path is None or not path.is_file():
            path = self._choose_local_video()
            if path is None:
                return
            self._local_media_path = path
        if path.suffix.lower() not in VIDEO_MEDIA_EXTENSIONS:
            messagebox.showinfo(
                self._t("Video preview only"),
                self._t("Choose a supported video file to play it in the preview."),
                parent=self.root,
            )
            return
        self._local_media_path = path
        self._show_video_preview(path)
        self._refresh_preview_video_choices()
        try:
            size_mb = path.stat().st_size / (1024 * 1024)
        except OSError as error:
            self._clear_thumbnail(f"Preview unavailable:\n{error}")
            return
        self.preview_details.configure(
            text=f"{path.name}\n{self._t('Video preview')}\n{size_mb:.1f} MB"
        )

    @staticmethod
    def _is_preview_video_path(path: Path) -> bool:
        name = path.name.casefold()
        return path.suffix.casefold() in VIDEO_MEDIA_EXTENSIONS or any(
            name.endswith(f"{extension}.part")
            for extension in VIDEO_MEDIA_EXTENSIONS
        )

    def _refresh_preview_video_choices(self) -> list[Path]:
        selected = self.jobs.selection()
        roots: set[Path] = set()
        paths: set[Path] = set()
        local_path = getattr(self, "_local_media_path", None)
        if local_path is not None and local_path.is_file():
            if local_path.suffix.lower() in VIDEO_MEDIA_EXTENSIONS:
                paths.add(local_path.resolve())
        if selected:
            job_id = selected[0]
            output_path = self._selected_output_path()
            job_paths = [
                output_path,
                getattr(self, "_download_paths", {}).get(job_id),
            ]
            options = getattr(self, "download_options", {}).get(job_id, {})
            job_paths.append(options.get("destination"))
            for candidate in job_paths:
                if not candidate:
                    continue
                candidate = Path(candidate).expanduser()
                if candidate.is_file() and self._is_preview_video_path(candidate):
                    paths.add(candidate.resolve())
                elif candidate.is_dir():
                    roots.add(candidate.resolve())
        for root in roots:
            for candidate in root.rglob("*"):
                if candidate.is_file() and self._is_preview_video_path(candidate):
                    paths.add(candidate.resolve())

        ordered_paths = sorted(
            paths,
            key=lambda path: (
                path.name.casefold().endswith(".part"),
                path.as_posix().casefold(),
            ),
        )
        labels: dict[str, Path] = {}
        for path in ordered_paths:
            try:
                display_path = next(
                    path.relative_to(root).as_posix()
                    for root in roots
                    if path.is_relative_to(root)
                )
            except StopIteration:
                display_path = str(path)
            label = display_path
            if path.name.casefold().endswith(".part"):
                label += f" ({self._t('Downloading')})"
            if label in labels:
                label = f"{display_path} — {path.parent.name}"
            labels[label] = path

        selector = getattr(self, "preview_video_selector", None)
        variable = getattr(self, "preview_video_choice", None)
        self._preview_video_choices = labels

        # A scheduled refresh can discover that the currently playing file
        # was deleted or moved. Clear it immediately; otherwise VLC keeps
        # showing stale media even though the selector has refreshed.
        preview_cleared = False
        active_path = getattr(self, "_preview_media_path", None)
        if active_path is not None and active_path.name.casefold().endswith(".part") and not active_path.is_file():
            from growing_media import final_path_for

            finished = final_path_for(active_path)
            if finished.is_file() and getattr(self, "_watch_server", None) is not None:
                # The download finished while we were watching: playback carries
                # on from the finished file, so just follow the rename.
                self._preview_media_path = finished
                if getattr(self, "_local_media_path", None) == active_path:
                    self._local_media_path = finished
                active_path = finished
        if active_path is not None and not active_path.is_file():
            preview_cleared = True
            self._clear_video_preview()
            self._local_media_path = None
            self.current_thumbnail = None
            details = getattr(self, "preview_details", None)
            if details is not None:
                details.configure(text="")
            status = getattr(self, "preview_video_status", None)
            if status is not None:
                status.set(
                    self._t("The selected video is no longer available. Choose another video.")
                )

        count_var = getattr(self, "preview_video_count", None)
        if count_var is not None:
            downloading = sum(path.name.casefold().endswith(".part") for path in labels.values())
            count_text = f"{len(labels)} item" if len(labels) == 1 else f"{len(labels)} items"
            if downloading:
                count_text += f" · {downloading} downloading"
            count_var.set(count_text)
        if selector is not None and variable is not None:
            values = tuple(labels)
            current_path = getattr(self, "_preview_media_path", None)
            current_label = next(
                (label for label, path in labels.items() if path == current_path),
                None,
            )
            previous_label = variable.get()
            if previous_label not in labels:
                previous_label = None
            selected_label = current_label or previous_label
            if selected_label is None and values:
                selected_label = values[0]
            selector.configure(
                values=values,
                state="readonly" if values else "disabled",
            )
            variable.set(selected_label or "")

        # When there is more than one video to choose from, the switcher that lets the
        # user go back or pick a different video is of immediate use, so reveal it
        # automatically instead of leaving it collapsed behind a header the user has to
        # notice and click.
        videos_section = getattr(self, "_preview_videos_section", None)
        if videos_section is not None and len(labels) > 1 and not videos_section.expanded:
            videos_section.toggle(expand=True)

        status = getattr(self, "preview_video_status", None)
        if status is not None:
            if preview_cleared:
                status.set(
                    self._t("The selected video is no longer available. Choose another video.")
                )
                return ordered_paths
            selected_path = (
                labels.get(variable.get())
                if variable is not None
                else None
            )
            if (
                selected_path is not None
                and selected_path.name.casefold().endswith(".part")
            ):
                status.set(
                    self._t(
                        "Still downloading. Press Play in preview to watch it "
                        "now (works best with Download speed set to \"In order\")."
                    )
                )
            elif labels:
                status.set("")
            elif selected and any(
                True for root in roots for _ in root.rglob("*.part.segment-*")
            ):
                status.set(self._t(
                    "This fast download is fetching the file in several pieces at once, "
                    "so it cannot be watched yet. Set Download speed to \"In order\" "
                    "to watch while downloading."
                ))
            elif selected:
                status.set(self._t("No videos found in this download."))
            elif local_path is not None:
                status.set(self._t("No videos found for this selection."))
            else:
                status.set(self._t("Select a download to list its videos."))
        return ordered_paths

    def _select_preview_video(self, _event=None) -> None:
        choice = getattr(self, "preview_video_choice", None)
        path = getattr(self, "_preview_video_choices", {}).get(
            choice.get() if choice is not None else ""
        )
        if path is None or not path.is_file():
            # The selected item may have been deleted or moved since the list
            # was populated. Never leave the previous file playing as though it
            # were the newly selected preview.
            self._clear_video_preview()
            self._local_media_path = None
            self.current_thumbnail = None
            self.preview_details.configure(text="")
            status = getattr(self, "preview_video_status", None)
            if status is not None:
                status.set(
                    self._t("The selected video is no longer available. Choose another video.")
                )
            self._refresh_preview_video_choices()
            return
        if path.suffix.lower() not in VIDEO_MEDIA_EXTENSIONS:
            # A .part file is still being written by the downloader. The player
            # reads it through a small local server (see growing_media).
            self._local_media_path = path
            self.current_thumbnail = None
            self.inspector_status.set(self._t("Downloading"))
            self._watch_growing(path)
            return
        self._local_media_path = path
        self.current_thumbnail = None
        self.inspector_status.set(
            self._t("Downloading")
            if path.name.casefold().endswith(".part")
            else self._t("Local file")
        )
        self._show_video_preview(path)
        try:
            size_mb = path.stat().st_size / (1024 * 1024)
        except OSError as error:
            self._clear_thumbnail(f"Preview unavailable:\n{error}")
            return
        self.preview_details.configure(
            text=f"{path}\n{self._t('Video preview')}\n{size_mb:.1f} MB"
        )

    def _schedule_preview_video_refresh(self, job_id: str) -> None:
        if not self.jobs.selection() or self.jobs.selection()[0] != job_id:
            return
        if getattr(self, "_preview_video_refresh_after", None) is not None:
            return
        self._preview_video_refresh_after = self.root.after(
            1500,
            self._refresh_scheduled_preview_video_choices,
        )

    def _refresh_scheduled_preview_video_choices(self) -> None:
        self._preview_video_refresh_after = None
        self._refresh_preview_video_choices()

    def _choose_local_video(self) -> Path | None:
        video_types = " ".join(
            f"*{suffix}" for suffix in sorted(VIDEO_MEDIA_EXTENSIONS)
        )
        selected = filedialog.askopenfilename(
            parent=self.root,
            title=self._t("Choose a video to preview"),
            filetypes=(
                (self._t("Video files"), video_types),
                (self._t("All files"), "*.*"),
            ),
        )
        if not selected:
            return None
        path = Path(selected).expanduser()
        if not path.is_file() or path.suffix.lower() not in VIDEO_MEDIA_EXTENSIONS:
            messagebox.showerror(
                self._t("Unsupported media"),
                self._t("Choose an existing supported video file."),
                parent=self.root,
            )
            return None
        return path

    def _show_video_preview(self, path: Path) -> None:
        self._clear_video_preview()
        self._preview_media_path = path
        self.preview_image_label.grid_remove()
        self.preview_video_surface.grid()
        self.preview_player_controls.grid()
        self.preview_player_current_time.set("00:00")
        self.preview_player_duration.set("00:00")
        self.preview_player_position.set(0)
        self._draw_video_preview_timeline()
        self.preview_video_placeholder.configure(
            text=f"{path.name}\n{self._t('Loading preview')}",
        )
        self.preview_video_placeholder.place(
            relx=0.5, rely=0.5, anchor="center",
        )
        self._toggle_video_preview()

    def _clear_video_preview(self, *, release_instance: bool = False) -> None:
        self._stop_video_preview(release_instance=release_instance)
        self._preview_media_path = None
        surface = getattr(self, "preview_video_surface", None)
        if surface is not None:
            surface.grid_remove()
        play_btn = getattr(self, "preview_player_play_button", None)
        if play_btn is not None:
            play_btn.configure(text=self._t("Play"))
        cur_time = getattr(self, "preview_player_current_time", None)
        if cur_time is not None:
            cur_time.set("00:00")
        dur_time = getattr(self, "preview_player_duration", None)
        if dur_time is not None:
            dur_time.set("00:00")
        pos = getattr(self, "preview_player_position", None)
        if pos is not None:
            pos.set(0)
        self._draw_video_preview_timeline()
        preview = getattr(self, "preview_image_label", None)
        if preview is not None:
            preview.configure(text=self._t("Select a video to preview"))
            preview.grid()

    def _focus_video_preview_surface(self) -> None:
        """So the B/V/arrow-key shortcuts work as soon as playback starts, not only after a click."""
        surface = getattr(self, "preview_video_surface", None)
        if surface is None:
            return
        try:
            surface.focus_set()
        except tk.TclError:
            pass

    def _choose_another_preview_video(self) -> None:
        """"Choose another video" button on the player bar: stop whatever is currently
        playing and point the person at the pickers, instead of leaving them stuck
        watching one video with no obvious way back. ``_clear_video_preview()`` keeps
        the libVLC instance warm (see ``_toggle_video_preview``) so starting the next
        video is still fast.
        """
        self._clear_video_preview()
        self._local_media_path = None
        self.current_thumbnail = None
        details = getattr(self, "preview_details", None)
        if details is not None:
            details.configure(text="")

        # Surface the "Available videos" picker so switching is obvious rather than
        # hidden behind a collapsed section the person has to notice and click.
        videos_section = getattr(self, "_preview_videos_section", None)
        if videos_section is not None and not videos_section.expanded:
            videos_section.toggle(expand=True)
        selector = getattr(self, "preview_video_selector", None)
        if selector is not None:
            try:
                if str(selector.cget("state")) != "disabled":
                    selector.focus_set()
            except tk.TclError:
                pass

        status = getattr(self, "preview_video_status", None)
        if status is not None:
            choices = getattr(self, "_preview_video_choices", {})
            if len(choices) > 1:
                status.set(self._t("Choose a video from the list above."))
            else:
                status.set(
                    self._t(
                        "Select a different download from the list on the left, "
                        "or use \"Browse local media\" to open another video."
                    )
                )

    def _toggle_video_preview(self) -> None:
        player = getattr(self, "_preview_vlc_player", None)
        if player is not None:
            status = getattr(self, "preview_video_status", None)
            try:
                playing = player.is_playing()
                if playing:
                    result = player.pause()
                    if result == -1:
                        raise RuntimeError("VLC could not pause preview")
                    self.preview_player_play_button.configure(text=self._t("Play"))
                else:
                    result = player.play()
                    if result == -1:
                        raise RuntimeError("VLC could not resume preview")
                    self.preview_player_play_button.configure(text=self._t("Pause"))
                    self._schedule_video_preview_poll()
                    switch = getattr(self, "_preview_audio_switch", None)
                    if isinstance(switch, dict) and switch.get("target") is not None:
                        self._choose_video_preview_audio_track(switch["target"])
                    # Playback keys (B, V, arrows) only act while a widget inside the preview
                    # has keyboard focus; without this the person has to click the video first.
                    self._focus_video_preview_surface()
                if status is not None:
                    status.set("")
            except Exception:
                if status is not None:
                    status.set(self._t("Preview playback command failed; try again"))
            return

        path = getattr(self, "_preview_media_path", None)
        if path is None:
            choices = getattr(self, "_preview_video_choices", {})
            choice = getattr(self, "preview_video_choice", None)
            candidate = choices.get(choice.get()) if choice is not None else None
            if candidate is None:
                candidate = getattr(self, "_local_media_path", None)
            if candidate is None and getattr(self, "jobs", None) and self.jobs.selection():
                candidate = self._selected_output_path()
            if candidate is not None:
                self._show_video_preview(candidate)
            return
        try:
            import importlib

            self._prepare_bundled_vlc_runtime()
            vlc = importlib.import_module("vlc")
            self._preview_vlc = vlc
            # Creating a vlc.Instance() is the slow part (it loads libvlc and scans its
            # plugin cache), and doing it on this (the Tk main) thread blocks the whole
            # window - no repaint, no clicks - until it finishes. _stop_video_preview()
            # deliberately keeps a previous Instance alive (unless the app is closing), so
            # reuse it here instead of paying that cost again on every video switch.
            instance = getattr(self, "_preview_vlc_instance", None)
            if instance is None:
                vlc_args = [
                    "--no-video-title-show",
                    "--vout=direct3d9",
                    "--avcodec-hw=none",
                ] if sys.platform == "win32" else ["--no-video-title-show"]
                instance = vlc.Instance(vlc_args)
                if instance is None:
                    raise RuntimeError(self._t("VLC could not initialize."))
                self._preview_vlc_instance = instance
            player = instance.media_player_new()
            self._preview_vlc_player = player
            media = instance.media_new(self._preview_media_target(path))
            for option in self._watch_media_options(path):
                media.add_option(option)
            player.set_media(media)
            surface = self.preview_video_surface
            surface.update()
            handle = surface.winfo_id()
            if sys.platform == "win32":
                player.set_hwnd(handle)
            elif sys.platform == "darwin":
                player.set_nsobject(handle)
            else:
                player.set_xwindow(handle)
            self.preview_video_placeholder.configure(
                text=f"{path.name}\n{self._t('Loading preview')}",
            )
            self.preview_video_placeholder.place(
                relx=0.5, rely=0.5, anchor="center",
            )
            saved_volume = self._track_preference_lookup_volume(path)
            if saved_volume is not None:
                self.preview_player_volume.set(saved_volume)
                volume_label = getattr(self, "preview_player_volume_label", None)
                if volume_label is not None:
                    volume_label.configure(text=f"{saved_volume}%")
            saved_speed = self._track_preference_lookup_speed(path)
            if saved_speed is not None and saved_speed in _IN_APP_PLAYBACK_RATES:
                self._preview_playback_rate.set(saved_speed)
            player.audio_set_mute(False)
            player.audio_set_volume(self.preview_player_volume.get())
            if player.play() == -1:
                raise RuntimeError(self._t("VLC could not start playback."))
            rate = float(self._preview_playback_rate.get().removesuffix("x"))
            if rate != 1.0 and player.set_rate(rate) == -1:
                self._preview_playback_rate.set("1.0x")
                messagebox.showerror(
                    self._t("Playback speed unavailable"),
                    self._t("VLC could not change the playback speed."),
                    parent=self.root,
                )
            self.preview_player_play_button.configure(text="Ⅱ")
            self._preview_duration_ms = 0
            self._preview_seeking = False
            self._preview_audio_switch = None
            self._preview_audio_memory_applied = False
            self._preview_subtitle_memory_applied = False
            self._preview_last_saved_audio_label = None
            self._preview_last_saved_subtitle_label = None
            self._schedule_video_preview_poll()
            # Same reason as above: give the preview keyboard focus as soon as it starts playing.
            self._focus_video_preview_surface()
        except (AttributeError, ImportError, OSError, RuntimeError) as error:
            self._stop_video_preview()
            failure_text = str(error)
            # extract_video_thumbnail runs ffmpeg (can take a few seconds): never on the UI thread.
            self.preview_image_label.configure(
                image="", text=f"{path.name}\n{self._t('Loading preview')}…",
            )
            self.preview_image_label.grid()
            thumbnail_future = self.executor.submit(extract_video_thumbnail, path)

            def show_thumbnail_when_ready() -> None:
                if not self.preview_image_label.winfo_exists():
                    return
                if not thumbnail_future.done():
                    self.root.after(150, show_thumbnail_when_ready)
                    return
                try:
                    thumb = thumbnail_future.result()
                except Exception:
                    thumb = None
                if thumb and thumb.is_file():
                    try:
                        from PIL import Image, ImageTk

                        with Image.open(thumb) as im:
                            im.thumbnail(self._preview_thumbnail_target_size(), Image.Resampling.LANCZOS)
                            photo = ImageTk.PhotoImage(im, master=self.root)
                        self.current_thumbnail = photo
                        self.preview_image_label.configure(image=photo, text="")
                        self.preview_image_label.grid()
                        return
                    except Exception:
                        pass
                self.preview_image_label.configure(
                    image="",
                    text=f"{path.name}\n{self._t('Preview unavailable')}:\n{failure_text}",
                )
                self.preview_image_label.grid()

            self.root.after(150, show_thumbnail_when_ready)

    # ---- watch while downloading -------------------------------------------
    def _growing_file_for_job(self, job_id: str) -> Path | None:
        """The .part file a running download is writing, if there is one."""
        folder = self._download_paths.get(job_id)
        if folder is None or not folder.is_dir():
            return None
        parts = [p for p in folder.rglob("*.part") if self._is_preview_video_path(p)]
        return max(parts, key=lambda p: p.stat().st_mtime) if parts else None

    def _watch_growing(self, part: Path) -> None:
        """Play a video that is still downloading, as soon as its start has arrived."""
        from growing_media import check_ready

        self._cancel_watch_retry()
        status = getattr(self, "preview_video_status", None)
        verdict, reason = check_ready(part)
        if verdict == "unsupported":
            self._clear_video_preview()
            if status is not None:
                status.set(self._t(reason))
            return
        if verdict == "not_yet":
            if not part.is_file():
                if status is not None:
                    status.set(self._t("This download has finished."))
                return
            if status is not None:
                status.set(self._t(reason or "Buffering the start of the video…"))
            self._watch_retry_after = self.root.after(1500, lambda: self._watch_growing(part))
            return
        self._local_media_path = part
        self._show_video_preview(part)
        if status is not None:
            status.set(self._t("Watching while it downloads. Seek within the downloaded part."))

    def _cancel_watch_retry(self) -> None:
        after_id = getattr(self, "_watch_retry_after", None)
        if after_id is not None:
            try:
                self.root.after_cancel(after_id)
            except tk.TclError:
                pass
        self._watch_retry_after = None

    def _preview_media_target(self, path: Path) -> str:
        """What VLC opens: the file itself, or a local stream for a growing .part file."""
        self._stop_watch_server()
        if not path.name.casefold().endswith(".part"):
            return str(path)
        from growing_media import GrowingServer

        self._watch_server = GrowingServer(path, active=path.is_file)
        return self._watch_server.url

    @staticmethod
    def _watch_media_options(path: Path) -> list[str]:
        """Player options for a growing file; attaches the finished audio of a split video."""
        if not path.name.casefold().endswith(".part"):
            return []
        from growing_media import companion_audio

        options = [":network-caching=1500"]
        audio = companion_audio(path)
        if audio is not None:
            options.append(":input-slave=" + audio.as_uri())
        return options

    def _handoff_watch(self, player, instance, server, ended: bool) -> bool:
        """Video+audio downloads end by merging into a new file.  Carry on there.

        Returns True when this poll tick was used up (waiting for, or switching to,
        the merged file) so the caller must not treat the stream as finished.
        """
        if server is None or player is None or instance is None:
            return False
        from growing_media import handoff_state

        verdict, merged = handoff_state(server.part, server.active, ended)
        if verdict == "none":
            return False
        if verdict == "wait":
            return True
        try:
            resume_ms = max(0, player.get_time())
            player.set_media(instance.media_new(str(merged)))
            player.play()
        except Exception:
            return False
        self._finish_handoff(merged, server)
        self._seek_after_handoff(player, resume_ms, 12)
        return True

    def _seek_after_handoff(self, player, resume_ms: int, tries: int) -> None:
        def attempt(left: int) -> None:
            try:
                if player.is_seekable() and player.get_length() > 0:
                    player.set_time(resume_ms)
                    return
            except Exception:
                pass
            if left > 0:
                self.root.after(400, lambda: attempt(left - 1))

        self.root.after(600, lambda: attempt(tries))

    def _finish_handoff(self, merged: Path, server) -> None:
        if server is getattr(self, "_watch_server", None):
            self._stop_watch_server()
            self._preview_media_path = merged
            self._local_media_path = merged
        elif server is getattr(self, "_in_app_watch_server", None):
            self._stop_in_app_watch_server()

    def _stop_watch_server(self) -> None:
        server = getattr(self, "_watch_server", None)
        self._watch_server = None
        if server is not None:
            try:
                threading.Thread(
                    target=server.stop,
                    name="preview-watch-server-stop",
                    daemon=True,
                ).start()
            except RuntimeError:
                server.stop()

    def _schedule_video_preview_poll(self) -> None:
        root = getattr(self, "root", None)
        if root is None or getattr(self, "_preview_playback_after", None) is not None:
            return
        self._preview_playback_after = root.after(
            250,
            self._poll_video_preview,
        )

    def _poll_video_preview(self) -> None:
        self._preview_playback_after = None
        player = getattr(self, "_preview_vlc_player", None)
        if player is None:
            return
        try:
            vlc = getattr(self, "_preview_vlc", None)
            state = player.get_state()
            ended = vlc is not None and state in {
                getattr(vlc.State, "Ended", None), getattr(vlc.State, "Error", None)}
            if self._handoff_watch(player, getattr(self, "_preview_vlc_instance", None),
                                   getattr(self, "_watch_server", None), ended):
                self._schedule_video_preview_poll()
                return
            # A completed preview must not keep polling VLC forever.
            # Reuse the normal teardown/reset path so controls and native
            # resources return to the same state as an explicit Stop.
            if vlc is not None and state == getattr(vlc.State, "Ended", None):
                self._stop_video_preview()
                return
            if vlc is not None and state == vlc.State.Error:
                self._stop_video_preview()
                placeholder = getattr(self, "preview_video_placeholder", None)
                if placeholder is not None:
                    placeholder.configure(
                        text=self._t(
                            "VLC could not play this video. Try another file or use "
                            "Open in system player."
                        ),
                    )
                    placeholder.place(relx=0.5, rely=0.5, anchor="center")
                return
            if vlc is not None and state in {vlc.State.Playing, vlc.State.Paused}:
                self.preview_video_placeholder.place_forget()
            duration = max(0, player.get_length())
            current_time = max(0, player.get_time())
            self._preview_duration_ms = duration
            self.preview_player_duration.set(self._format_in_app_time(duration))
            self.preview_player_current_time.set(
                self._format_in_app_time(current_time)
            )
            if duration > 0 and player.is_seekable() and not self._preview_seeking:
                self.preview_player_position.set(
                    min(100, current_time * 100 / duration)
                )
            self._draw_video_preview_timeline()
            self._preview_audio_refresh_ticks = (
                getattr(self, "_preview_audio_refresh_ticks", 0) + 1
            )
            if self._preview_audio_refresh_ticks % 4 == 0:
                self._refresh_video_preview_audio_tracks()
                self._refresh_video_preview_subtitle_tracks()
            # A paused preview has no changing playback position. Stop the
            # 250 ms polling loop while paused; _toggle_video_preview starts
            # it again when playback resumes.
            if vlc is None or state != getattr(vlc.State, "Paused", None):
                self._schedule_video_preview_poll()
    
        except Exception:
            # VLC native getters and track enumeration may fail temporarily.
            # Keep the last valid preview UI and restart polling instead of
            # letting this Tk callback permanently stop updating playback.
            self._schedule_video_preview_poll()
            return

    def _draw_video_preview_timeline(self) -> None:
        timeline = getattr(self, "preview_player_timeline", None)
        if timeline is None:
            return
        width = timeline.winfo_width()
        height = timeline.winfo_height()
        if width <= 1 or height <= 1:
            return
        timeline.delete("all")
        start = 5
        end = max(start + 1, width - 5)
        midpoint = height / 2
        active = (
            getattr(self, "_preview_timeline_hover", False)
            or getattr(self, "_preview_seeking", False)
        )
        line_width = 8 if active else 4
        position = max(0.0, min(100.0, self.preview_player_position.get()))
        played_end = start + (end - start) * position / 100
        timeline.create_line(
            start,
            midpoint,
            end,
            midpoint,
            fill=getattr(self, "_preview_timeline_colors", {}).get("track", "#777777"),
            width=line_width,
            capstyle="round",
        )
        timeline.create_line(
            start,
            midpoint,
            played_end,
            midpoint,
            fill=getattr(self, "_preview_timeline_colors", {}).get("played", "#FF3333"),
            width=line_width,
            capstyle="round",
        )
        if active:
            radius = 5
            timeline.create_oval(
                played_end - radius,
                midpoint - radius,
                played_end + radius,
                midpoint + radius,
                fill=getattr(self, "_preview_timeline_colors", {}).get("handle", "#FFFFFF"),
                outline=getattr(self, "_preview_timeline_colors", {}).get("handle", "#FFFFFF"),
            )

    def _set_video_preview_seek_from_event(self, event) -> None:
        timeline = self.preview_player_timeline
        width = max(1, timeline.winfo_width())
        usable_width = max(1, width - 10)
        position = max(0.0, min(100.0, (float(event.x) - 5) * 100 / usable_width))
        self.preview_player_position.set(position)
        if self._preview_duration_ms > 0:
            self.preview_player_current_time.set(
                self._format_in_app_time(
                    round(self._preview_duration_ms * position / 100)
                )
            )
        self._draw_video_preview_timeline()

    def _begin_video_preview_seek(self, event=None) -> None:
        player = getattr(self, "_preview_vlc_player", None)
        if (
            player is None
            or self._preview_duration_ms <= 0
            or not player.is_seekable()
        ):
            return
        self._preview_seeking = True
        if event is not None:
            self._set_video_preview_seek_from_event(event)

    def _update_video_preview_seek(self, event=None) -> None:
        if self._preview_seeking and event is not None:
            self._set_video_preview_seek_from_event(event)

    def _seek_video_preview(self, event=None) -> None:
        player = getattr(self, "_preview_vlc_player", None)
        try:
            if player is not None and self._preview_seeking:
                if event is not None:
                    self._set_video_preview_seek_from_event(event)
                duration = max(0, player.get_length())
                if duration > 0 and player.is_seekable():
                    position = max(
                        0.0,
                        min(100.0, float(self.preview_player_position.get())),
                    )
                    player.set_time(round(duration * position / 100))
        except Exception:
            # Native VLC seek/status calls can fail transiently. Always release
            # the drag state so the preview timeline remains usable.
            pass
        finally:
            self._preview_seeking = False
            try:
                self._draw_video_preview_timeline()
            except Exception:
                # A transient canvas error must not keep the seek interaction
                # latched after the mouse button is released.
                pass

    def _nudge_video_preview_seek(self, seconds: int) -> None:
        player = getattr(self, "_preview_vlc_player", None)
        if player is None:
            return
        try:
            if not player.is_seekable():
                return
            current_time = max(0, player.get_time())
            duration = max(0, player.get_length())
            target_time = max(0, current_time + seconds * 1000)
            if duration > 0:
                target_time = min(target_time, duration)
            result = player.set_time(target_time)
            if result == -1:
                status = getattr(self, "preview_video_status", None)
                if status is not None:
                    status.set(self._t("Preview seek failed; try again"))
        except Exception:
            status = getattr(self, "preview_video_status", None)
            if status is not None:
                status.set(self._t("Preview seek temporarily unavailable; try again"))

    def _adjust_video_preview_volume(self, delta: int) -> None:
        volume = max(
            0,
            min(100, round(float(self.preview_player_volume.get())) + delta),
        )
        self.preview_player_volume.set(volume)
        self._set_video_preview_volume(str(volume))

    @staticmethod
    def _widget_is_within(widget, ancestor) -> bool:
        if ancestor is None:
            return False
        while widget is not None:
            if widget is ancestor:
                return True
            widget = getattr(widget, "master", None)
        return False

    def _handle_playback_arrow_key(self, event=None) -> str | None:
        if event is None:
            return None
        key = getattr(event, "keysym", "")
        widget = getattr(event, "widget", None)
        try:
            top_level = widget.winfo_toplevel() if widget is not None else None
        except tk.TclError:
            return None

        player_window = getattr(self, "_in_app_player_window", None)
        overlay_windows = {
            getattr(self, "_in_app_controls_overlay_window", None),
            getattr(self, "_in_app_top_controls_overlay_window", None),
        }
        if top_level is player_window or top_level in overlay_windows:
            player = getattr(self, "_in_app_player", None)
            if player is None:
                return None
            if key == "Left":
                self._nudge_in_app_player_seek(-5)
            elif key == "Right":
                self._nudge_in_app_player_seek(5)
            elif key == "Up":
                self._adjust_in_app_volume(5)
            elif key == "Down":
                self._adjust_in_app_volume(-5)
            elif key in ("b", "B"):
                self._cycle_in_app_audio_track()
            elif key in ("v", "V"):
                self._toggle_in_app_subtitles()
            else:
                return None
            self._show_in_app_controls()
            return "break"

        preview = getattr(self, "preview_container", None)
        if (
            top_level is getattr(self, "root", None)
            and self._widget_is_within(widget, preview)
            and getattr(self, "_preview_vlc_player", None) is not None
        ):
            if key == "Left":
                self._nudge_video_preview_seek(-5)
            elif key == "Right":
                self._nudge_video_preview_seek(5)
            elif key == "Up":
                self._adjust_video_preview_volume(5)
            elif key == "Down":
                self._adjust_video_preview_volume(-5)
            elif key in ("b", "B"):
                self._cycle_video_preview_audio_track()
            elif key in ("v", "V"):
                self._toggle_video_preview_subtitles()
            else:
                return None
            return "break"
        return None

    @staticmethod
    def _next_track_id(tracks: dict, active) -> int | None:
        """Id of the track after `active` (wraps around); None if nothing to switch to."""
        ids = list(tracks.values())
        if len(ids) < 2:
            return None
        if active in ids:
            return ids[(ids.index(active) + 1) % len(ids)]
        return ids[0]

    def _cycle_in_app_audio_track(self) -> None:
        """B key: switch to the next audio track."""
        player = getattr(self, "_in_app_player", None)
        if player is None:
            return
        self._refresh_in_app_audio_tracks(force=True)
        tracks = getattr(self, "_in_app_audio_tracks", {}) or {}
        switch = getattr(self, "_in_app_audio_switch", None)
        pending = switch.get("target") if isinstance(switch, dict) else None
        try:
            active = pending if pending is not None else player.audio_get_track()
        except Exception:
            active = None
        target = self._next_track_id(tracks, active)
        if target is None:
            self._set_in_app_player_status(self._t("Only one audio track in this video"))
            return
        self._choose_in_app_audio_track(target)
        label = next((l for l, i in tracks.items() if i == target), "")
        self._set_in_app_player_status(f"{self._t('Audio')}: {label}")

    def _cycle_video_preview_audio_track(self) -> None:
        """B key in the preview pane: switch to the next audio track."""
        player = getattr(self, "_preview_vlc_player", None)
        if player is None:
            return
        self._refresh_video_preview_audio_tracks(force=True)
        tracks = getattr(self, "_preview_audio_tracks", {}) or {}
        switch = getattr(self, "_preview_audio_switch", None)
        pending = switch.get("target") if isinstance(switch, dict) else None
        try:
            active = pending if pending is not None else player.audio_get_track()
        except Exception:
            active = None
        target = self._next_track_id(tracks, active)
        status = getattr(self, "preview_video_status", None)
        if target is None:
            if status is not None:
                status.set(self._t("Only one audio track in this video"))
            return
        self._choose_video_preview_audio_track(target)
        if status is not None:
            label = next((l for l, i in tracks.items() if i == target), "")
            status.set(f"{self._t('Audio')}: {label}")

    def _resume_store(self):
        store = getattr(self, "_resume_positions", None)
        if store is None:
            from resume_positions import ResumeStore

            store = self._resume_positions = ResumeStore()
        return store

    def _resume_lookup(self, path) -> int | None:
        try:
            return self._resume_store().get(path)
        except Exception:
            return None   # remembering a position must never stop a video from playing

    def _resume_playback_tick(self, player, current_ms, duration_ms, seekable, ended) -> None:
        """Called by the playback poll: continue from the saved spot once, then keep saving."""
        path = getattr(self, "_in_app_media_path", None)
        if path is None or path.name.casefold().endswith(".part"):
            return
        try:
            pending = getattr(self, "_in_app_resume_pending", None)
            if pending is not None and seekable and duration_ms > 0:
                self._in_app_resume_pending = None
                target = min(pending, max(0, duration_ms - END_MARGIN_MS_FOR_RESUME))
                if player.set_time(target) != -1:
                    current_ms = target
                    self._set_in_app_player_status(
                        f"{self._t('Continuing from')} {self._format_in_app_time(target)}"
                    )
            elif pending is not None:
                return          # not seekable yet: wait, do not overwrite the saved spot
            self._in_app_last_time_ms = current_ms
            self._in_app_last_duration_ms = duration_ms
            if ended:
                self._resume_store().forget(path)
                return
            now = time.monotonic()
            if now - getattr(self, "_in_app_resume_saved_at", 0.0) >= 5.0:
                self._in_app_resume_saved_at = now
                self._resume_store().save(path, current_ms, duration_ms)
        except Exception:
            pass

    def _resume_save_now(self) -> None:
        path = getattr(self, "_in_app_media_path", None)
        if (
            path is None
            or path.name.casefold().endswith(".part")
            or getattr(self, "_in_app_resume_pending", None) is not None
        ):
            return
        try:
            self._resume_store().save(
                path,
                int(getattr(self, "_in_app_last_time_ms", 0) or 0),
                int(getattr(self, "_in_app_last_duration_ms", 0) or 0),
            )
        except Exception:
            pass

    def _track_preference_store(self):
        store = getattr(self, "_track_preferences", None)
        if store is None:
            from track_preferences import TrackPreferenceStore

            store = self._track_preferences = TrackPreferenceStore()
        return store

    def _track_preference_lookup_audio(self, path) -> str | None:
        if path is None:
            return None
        try:
            return self._track_preference_store().get_audio(path)
        except Exception:
            return None  # remembering a track must never stop a video from playing

    def _track_preference_lookup_subtitle(self, path) -> str | None:
        if path is None:
            return None
        try:
            return self._track_preference_store().get_subtitle(path)
        except Exception:
            return None

    def _save_preview_audio_preference(self, path, label: str) -> None:
        if path is None:
            return
        try:
            self._track_preference_store().save_audio(path, label)
        except Exception:
            pass

    def _save_preview_subtitle_preference(self, path, label) -> None:
        if path is None:
            return
        try:
            self._track_preference_store().save_subtitle(path, label)
        except Exception:
            pass

    def _track_preference_lookup_volume(self, path) -> int | None:
        if path is None:
            return None
        try:
            return self._track_preference_store().get_volume(path)
        except Exception:
            return None  # remembering a volume must never stop a video from playing

    def _track_preference_lookup_speed(self, path) -> str | None:
        if path is None:
            return None
        try:
            return self._track_preference_store().get_speed(path)
        except Exception:
            return None

    def _save_preview_volume_preference(self, path, volume: int) -> None:
        if path is None:
            return
        try:
            self._track_preference_store().save_volume(path, volume)
        except Exception:
            pass

    def _save_preview_speed_preference(self, path, speed: str) -> None:
        if path is None:
            return
        try:
            self._track_preference_store().save_speed(path, speed)
        except Exception:
            pass

    def _nudge_in_app_player_seek(self, seconds: int) -> None:
        player = getattr(self, "_in_app_player", None)
        if player is None:
            return
        try:
            if not player.is_seekable():
                return
            current_time = max(0, player.get_time())
            duration = max(0, player.get_length())
            target_time = max(0, current_time + seconds * 1000)
            if duration > 0:
                target_time = min(target_time, duration)
            result = player.set_time(target_time)
            if result == -1:
                self._set_in_app_player_status(
                    self._t("Seek failed; try again")
                )
        except Exception:
            self._set_in_app_player_status(
                self._t("Seek temporarily unavailable; try again")
            )

    def _adjust_in_app_volume(self, delta: int) -> None:
        player = getattr(self, "_in_app_player", None)
        if player is None:
            return
        volume = getattr(self, "_in_app_volume_var", None)
        if volume is not None:
            current = volume.get()
        else:
            try:
                current = player.audio_get_volume()
            except Exception:
                self._set_in_app_player_status(
                    self._t("Volume information temporarily unavailable")
                )
                return
        self._set_in_app_volume(str(max(0, min(100, round(float(current)) + delta))))

    def _set_video_preview_timeline_hover(self, active: bool) -> None:
        self._preview_timeline_hover = active
        self._draw_video_preview_timeline()

    def _set_video_preview_volume(self, value: str) -> None:
        try:
            volume = max(0, min(100, round(float(value))))
        except (TypeError, ValueError, OverflowError):
            status = getattr(self, "preview_video_status", None)
            if status is not None:
                status.set(self._t("Volume value is invalid"))
            return

        player = getattr(self, "_preview_vlc_player", None)
        if player is not None:
            try:
                result = player.audio_set_volume(volume)
                if result == -1:
                    raise RuntimeError("VLC rejected preview volume")
            except Exception:
                status = getattr(self, "preview_video_status", None)
                if status is not None:
                    status.set(self._t("Preview volume change failed; try again"))
                return

        # Reflect the requested value only after VLC accepts it, so a failed
        # native command cannot make the slider label claim the volume changed.
        label = getattr(self, "preview_player_volume_label", None)
        if label is not None:
            label.configure(text=f"{volume}%")
        status = getattr(self, "preview_video_status", None)
        if status is not None:
            status.set("")
        self._save_preview_volume_preference(
            getattr(self, "_preview_media_path", None), volume
        )

    def _refresh_video_preview_audio_tracks(self, force: bool = False) -> None:
        player = getattr(self, "_preview_vlc_player", None)
        variable = getattr(self, "_preview_audio_track", None)
        if player is None or variable is None:
            return
        try:
            tracks = {}
            for track_id, description in player.audio_get_track_description() or []:
                track_id = int(track_id)
                if track_id < 0:
                    continue
                label = (
                    description.decode("utf-8", errors="replace")
                    if isinstance(description, bytes)
                    else str(description)
                ) or self._t("Audio track")
                if label in tracks:
                    label = f"{label} ({track_id})"
                tracks[label] = track_id
            active = player.audio_get_track()
        except Exception:
            status = getattr(self, "preview_video_status", None)
            if status is not None:
                status.set(self._t("Audio track information temporarily unavailable"))
            return
        self._preview_audio_tracks = tracks
        selector = getattr(self, "preview_audio_selector", None)
        if not tracks:
            variable.set("")
            if selector is not None:
                selector.configure(values=[], state="disabled")
            return
        switch = getattr(self, "_preview_audio_switch", None)
        target = switch.get("target") if isinstance(switch, dict) else None
        if target is not None and not force:
            pending_label = next(
                (label for label, track_id in tracks.items() if track_id == target),
                None,
            )
            if pending_label is not None:
                variable.set(pending_label)
                if selector is not None:
                    selector.configure(
                        values=list(tracks.keys()),
                        state="readonly" if len(tracks) > 1 else "disabled",
                    )
                return
        selected_track = next(
            (label for label, track_id in tracks.items() if track_id == active),
            next(iter(tracks)),
        )
        if not getattr(self, "_preview_audio_memory_applied", False):
            self._preview_audio_memory_applied = True
            saved_label = self._track_preference_lookup_audio(
                getattr(self, "_preview_media_path", None)
            )
            if saved_label is not None and saved_label in tracks and tracks[saved_label] != active:
                self._preview_last_saved_audio_label = saved_label
                self._choose_video_preview_audio_track(tracks[saved_label])
                return
        if selected_track != getattr(self, "_preview_last_saved_audio_label", None):
            self._preview_last_saved_audio_label = selected_track
            self._save_preview_audio_preference(
                getattr(self, "_preview_media_path", None), selected_track
            )
        variable.set(selected_track)
        if selector is not None:
            selector.configure(
                values=list(tracks.keys()),
                state="readonly" if len(tracks) > 1 else "disabled",
            )

    def _refresh_video_preview_subtitle_tracks(self) -> None:
        player = getattr(self, "_preview_vlc_player", None)
        variable = getattr(self, "_preview_subtitle_track", None)
        if player is None or variable is None:
            return
        try:
            tracks = {}
            for track_id, description in player.video_get_spu_description() or []:
                track_id = int(track_id)
                if track_id < 0:
                    continue
                label = (
                    description.decode("utf-8", errors="replace")
                    if isinstance(description, bytes)
                    else str(description)
                ) or self._t("Subtitles")
                if label.strip().lower() in {"disable", "off", "none"}:
                    continue
                if label in tracks:
                    label = f"{label} ({track_id})"
                tracks[label] = track_id
            active = player.video_get_spu()
        except Exception:
            status = getattr(self, "preview_video_status", None)
            if status is not None:
                status.set(self._t("Subtitle information temporarily unavailable"))
            return
        self._preview_subtitle_tracks = tracks
        if not getattr(self, "_preview_subtitle_memory_applied", False):
            self._preview_subtitle_memory_applied = True
            saved_label = self._track_preference_lookup_subtitle(
                getattr(self, "_preview_media_path", None)
            )
            if saved_label == "" and active != -1:
                try:
                    if player.video_set_spu(-1) != -1:
                        active = -1
                        self._preview_last_saved_subtitle_label = ""
                except Exception:
                    pass
            elif saved_label and saved_label in tracks and tracks[saved_label] != active:
                try:
                    if player.video_set_spu(tracks[saved_label]) != -1:
                        active = tracks[saved_label]
                        self._preview_last_saved_subtitle_label = saved_label
                except Exception:
                    pass
        if not tracks:
            current_label = self._t("Off")
        else:
            current_label = next(
                (label for label, track_id in tracks.items() if track_id == active),
                self._t("Off"),
            )
        stored_label = "" if current_label == self._t("Off") else current_label
        if stored_label != getattr(self, "_preview_last_saved_subtitle_label", None):
            self._preview_last_saved_subtitle_label = stored_label
            self._save_preview_subtitle_preference(
                getattr(self, "_preview_media_path", None), stored_label
            )
        variable.set(current_label)

    def _set_video_preview_playback_rate(self, _event=None) -> None:
        variable = getattr(self, "_preview_playback_rate", None)
        if variable is None:
            return
        selected = variable.get()
        if selected not in _IN_APP_PLAYBACK_RATES:
            messagebox.showerror(
                self._t("Invalid playback speed"),
                self._t("Choose one of the available playback speeds."),
                parent=self.root,
            )
            return
        player = getattr(self, "_preview_vlc_player", None)
        if player is None:
            return

        try:
            result = player.set_rate(float(selected.removesuffix("x")))
        except Exception:
            result = -1
        if result == -1:
            current_rate = None
            try:
                current_rate = float(player.get_rate())
            except Exception:
                # Restore the last confirmed rate if VLC's getter also fails.
                pass
            restored_rate = getattr(self, "_preview_last_playback_rate", "1.0x")
            if current_rate is not None:
                restored_rate = next(
                    (
                        option
                        for option in _IN_APP_PLAYBACK_RATES
                        if float(option.removesuffix("x")) == current_rate
                    ),
                    f"{current_rate:g}x",
                )
            if restored_rate not in _IN_APP_PLAYBACK_RATES:
                restored_rate = "1.0x"
            variable.set(restored_rate)
            status = getattr(self, "preview_video_status", None)
            if status is not None:
                status.set(self._t("Preview playback speed change failed; try again"))
            return

        self._preview_last_playback_rate = selected
        status = getattr(self, "preview_video_status", None)
        if status is not None:
            status.set("")
        self._save_preview_speed_preference(
            getattr(self, "_preview_media_path", None), selected
        )

    def _choose_video_preview_audio_track(self, track_id: int) -> None:
        player = getattr(self, "_preview_vlc_player", None)
        if player is None:
            return
        self._apply_vlc_audio_track(
            player,
            track_id,
            player_attribute="_preview_vlc_player",
            state_attribute="_preview_audio_switch",
            refresh=self._refresh_video_preview_audio_tracks,
            error_parent=self.root,
        )

    def _select_video_preview_audio_track(self) -> None:
        player = getattr(self, "_preview_vlc_player", None)
        variable = getattr(self, "_preview_audio_track", None)
        if player is None or variable is None:
            return
        track_id = self._preview_audio_tracks.get(variable.get())
        if track_id is None:
            return
        self._choose_video_preview_audio_track(track_id)

    def _set_video_preview_subtitle_track(self) -> None:
        player = getattr(self, "_preview_vlc_player", None)
        variable = getattr(self, "_preview_subtitle_track", None)
        if player is None or variable is None:
            return
        label = variable.get()
        if label == self._t("Off"):
            self._disable_video_preview_subtitles()
            return
        track_id = getattr(self, "_preview_subtitle_tracks", {}).get(label)
        if track_id is None:
            return
        try:
            result = player.video_set_spu(track_id)
            if result == -1:
                raise RuntimeError("VLC rejected subtitle selection")
        except Exception:
            messagebox.showerror(
                self._t("Subtitle track unavailable"),
                self._t("VLC could not select this subtitle track."),
                parent=self.root,
            )
            self._refresh_video_preview_subtitle_tracks()
            return
        self._refresh_video_preview_subtitle_tracks()

    def _disable_video_preview_subtitles(self) -> None:
        player = getattr(self, "_preview_vlc_player", None)
        if player is None:
            return
        try:
            result = player.video_set_spu(-1)
            if result == -1:
                raise RuntimeError("VLC rejected subtitle disable")
            # Verify the native state before changing the selector. If VLC
            # still reports an enabled stream, keep the previous language
            # selected and show the failure rather than displaying a false Off.
        except Exception:
            messagebox.showerror(
                self._t("Subtitle track unavailable"),
                self._t("VLC could not change subtitle visibility."),
                parent=self.root,
            )
            self._refresh_video_preview_subtitle_tracks()
            return
        # Keep the last selected language so turning subtitles off and back
        # on does not unexpectedly switch to the first available track.
        # Keep the UI's selected language; the native query immediately
        # after video_set_spu(-1) can still report VLC's stale prior track.
        selected = self._preview_subtitle_track.get()
        if selected != self._t("Off"):
            self._preview_last_subtitle_track = selected
        self._preview_subtitle_track.set(self._t("Off"))

    def _toggle_video_preview_subtitles(self) -> None:
        player = getattr(self, "_preview_vlc_player", None)
        if player is None:
            return
        self._refresh_video_preview_subtitle_tracks()
        tracks = getattr(self, "_preview_subtitle_tracks", {})
        if not tracks:
            return
        try:
            active = player.video_get_spu()
        except Exception:
            status = getattr(self, "preview_video_status", None)
            if status is not None:
                status.set(self._t("Subtitle information temporarily unavailable"))
            return
        if active >= 0:
            self._disable_video_preview_subtitles()
            return
        selected = self._preview_subtitle_track.get()
        if selected not in tracks:
            selected = getattr(self, "_preview_last_subtitle_track", None)
        if selected not in tracks:
            selected = next(iter(tracks))
        self._preview_subtitle_track.set(selected)
        self._set_video_preview_subtitle_track()

    def _finish_video_preview_settings_menu(self, menu) -> None:
        if getattr(self, "_preview_settings_menu", None) is not menu:
            return
        self._preview_settings_menu = None
        try:
            menu.grab_release()
        except Exception:
            pass
        try:
            menu.destroy()
        except Exception:
            pass

    def _cleanup_video_preview_settings_menu(self) -> None:
        menu = getattr(self, "_preview_settings_menu", None)
        if menu is not None:
            self._finish_video_preview_settings_menu(menu)

    def _show_video_preview_settings(self, button=None) -> None:
        if button is None:
            return
        self._cleanup_video_preview_settings_menu()
        self._refresh_video_preview_audio_tracks(force=True)
        self._refresh_video_preview_subtitle_tracks()
        menu_options = {
            "tearoff": False,
            "background": "#202020",
            "foreground": "#FFFFFF",
            "activebackground": "#333333",
            "activeforeground": "#FFFFFF",
        }
        menu = tk.Menu(
            self.root,
            **menu_options,
        )
        self._preview_settings_menu = menu
        speed_menu = tk.Menu(menu, **menu_options)
        for rate in _IN_APP_PLAYBACK_RATES:
            speed_menu.add_radiobutton(
                label=rate,
                variable=self._preview_playback_rate,
                value=rate,
                command=self._set_video_preview_playback_rate,
            )
        menu.add_cascade(label=self._t("Playback speed"), menu=speed_menu)
        audio_menu = tk.Menu(menu, **menu_options)
        if self._preview_audio_tracks:
            for label, track_id in self._preview_audio_tracks.items():
                audio_menu.add_radiobutton(
                    label=label,
                    variable=self._preview_audio_track,
                    value=label,
                    command=lambda bound_id=track_id: self._choose_video_preview_audio_track(
                        bound_id
                    ),
                )
        else:
            audio_menu.add_command(
                label=self._t("No audio tracks available"),
                state="disabled",
            )
        menu.add_cascade(label=self._t("Audio track"), menu=audio_menu)
        subtitle_menu = tk.Menu(menu, **menu_options)
        if self._preview_subtitle_tracks:
            subtitle_menu.add_radiobutton(
                label=self._t("Off"),
                variable=self._preview_subtitle_track,
                value=self._t("Off"),
                command=self._disable_video_preview_subtitles,
            )
            for label in self._preview_subtitle_tracks:
                subtitle_menu.add_radiobutton(
                    label=label,
                    variable=self._preview_subtitle_track,
                    value=label,
                    command=self._set_video_preview_subtitle_track,
                )
        else:
            subtitle_menu.add_command(
                label=self._t("No subtitles available"),
                state="disabled",
            )
        menu.add_cascade(label=self._t("Subtitles"), menu=subtitle_menu)
        menu.bind(
            "<Unmap>",
            lambda _event: self._finish_video_preview_settings_menu(menu),
            add="+",
        )
        try:
            # Keep the popup alive until the user dismisses it or chooses an item.
            menu.tk_popup(
                button.winfo_rootx(),
                max(0, button.winfo_rooty() - menu.winfo_reqheight()),
            )
        except Exception:
            self._finish_video_preview_settings_menu(menu)
            raise

    def _stop_video_preview(self, *, release_instance: bool = False) -> None:
        self._cleanup_video_preview_settings_menu()
        after_id = getattr(self, "_preview_playback_after", None)
        root = getattr(self, "root", None)
        if root is not None and after_id is not None:
            try:
                root.after_cancel(after_id)
            except tk.TclError:
                pass
        self._preview_playback_after = None
        preview_switch = getattr(self, "_preview_audio_switch", None)
        if isinstance(preview_switch, dict) and preview_switch.get("after") is not None:
            try:
                root.after_cancel(preview_switch["after"])
            except tk.TclError:
                pass
        self._preview_audio_switch = None
        self._preview_audio_tracks = {}
        self._preview_subtitle_tracks = {}
        self._cancel_watch_retry()
        player = getattr(self, "_preview_vlc_player", None)
        # The libVLC Instance itself (not the per-video MediaPlayer) is what is slow to create -
        # it loads libvlc and scans its plugin cache the first time. Keep it alive across videos
        # so switching to a different video, or replaying after it ends, is fast and does not
        # freeze the window the way recreating it from scratch every time did. It is only
        # actually torn down when the whole app is closing (release_instance=True).
        instance = getattr(self, "_preview_vlc_instance", None) if release_instance else None
        self._preview_vlc_player = None
        if release_instance:
            self._preview_vlc_instance = None
        self._preview_vlc = None

        def release_preview_resources() -> None:
            if player is not None:
                for cleanup in (player.stop, player.release):
                    try:
                        cleanup()
                    except Exception:
                        pass
            if instance is not None:
                try:
                    instance.release()
                except Exception:
                    pass

        if player is not None or instance is not None:
            try:
                threading.Thread(
                    target=release_preview_resources,
                    name="preview-vlc-release",
                    daemon=True,
                ).start()
            except RuntimeError:
                release_preview_resources()
        self._stop_watch_server()
        status = getattr(self, "preview_video_status", None)
        if status is not None:
            status.set("")
        button = getattr(self, "preview_player_play_button", None)
        if button is not None:
            button.configure(text="▶")
        volume_label = getattr(self, "preview_player_volume_label", None)
        if volume_label is not None:
            volume = max(
                0,
                min(100, round(float(self.preview_player_volume.get()))),
            )
            volume_label.configure(text=f"{volume}%")
        placeholder = getattr(self, "preview_video_placeholder", None)
        if placeholder is not None:
            stopped_path = getattr(self, "_preview_media_path", None)
            if stopped_path is not None:
                # Do not leave "Loading preview" up once the preview has stopped.
                placeholder.configure(
                    text=f"{Path(stopped_path).name}\n{self._t('Press play to preview')}",
                )
            placeholder.place(relx=0.5, rely=0.5, anchor="center")
        self._preview_duration_ms = 0
        cc_button = getattr(self, "preview_player_cc_button", None)
        if cc_button is not None:
            cc_button.configure(state="disabled")
        audio_variable = getattr(self, "_preview_audio_track", None)
        if audio_variable is not None:
            audio_variable.set("")
        audio_selector = getattr(self, "preview_audio_selector", None)
        if audio_selector is not None:
            audio_selector.configure(values=[], state="disabled")
        subtitle_variable = getattr(self, "_preview_subtitle_track", None)
        if subtitle_variable is not None:
            subtitle_variable.set(self._t("Off"))
        if hasattr(self, "preview_player_position"):
            self.preview_player_position.set(0)
        if hasattr(self, "preview_player_current_time"):
            self.preview_player_current_time.set("00:00")
        if hasattr(self, "preview_player_duration"):
            self.preview_player_duration.set("00:00")

    def _open_preview_fullscreen(self) -> None:
        path = getattr(self, "_preview_media_path", None)
        if path is None:
            choices = getattr(self, "_preview_video_choices", {})
            choice = getattr(self, "preview_video_choice", None)
            path = choices.get(choice.get()) if choice is not None else None
            if path is None:
                path = getattr(self, "_local_media_path", None)
            if path is None and getattr(self, "jobs", None) and self.jobs.selection():
                path = self._selected_output_path()
        if path is None:
            return
        preview_player = getattr(self, "_preview_vlc_player", None)
        if preview_player is not None:
            status = getattr(self, "preview_video_status", None)
            try:
                if preview_player.is_playing():
                    pause_result = preview_player.pause()
                    if pause_result == -1:
                        raise RuntimeError("VLC could not pause dashboard preview")
                    button = getattr(self, "preview_player_play_button", None)
                    if button is not None:
                        button.configure(text="▶")
            except Exception:
                # Avoid launching a second player while the dashboard preview
                # may still be playing; let the user retry the transition.
                if status is not None:
                    status.set(self._t("Preview could not pause; fullscreen was not opened"))
                return
            if status is not None:
                status.set("")
        selected = getattr(self, "jobs", None)
        selection = selected.selection() if selected is not None else ()
        if selection and self._selected_output_path() == path:
            if not self._integrity_guard(selection[0]):
                return
        self._preserve_video_preview = True
        try:
            self._play_media_in_app(path)
        except (AttributeError, ImportError, OSError, RuntimeError) as error:
            if messagebox.askyesno(
                self._t("In-app playback unavailable"),
                self._t(
                    "VLC is required for in-app playback. Open this file in your system player instead?"
                )
                + f"\n\n{error}",
                parent=self.root,
            ):
                self.open_media_in_system_player(path)
        finally:
            self._preserve_video_preview = False
        if getattr(self, "_in_app_player", None) is not None:
            self._toggle_in_app_fullscreen()

    def _open_another_in_app_video(self) -> None:
        """Replace the current media in Smart VLC without restarting the app."""
        current_window = getattr(self, "_in_app_player_window", None)
        chosen = filedialog.askopenfilename(
            parent=current_window or self.root,
            title=self._t("Open another video or audio file"),
            filetypes=(
                (
                    self._t("Playable media"),
                    " ".join(f"*{extension}" for extension in sorted(PLAYABLE_MEDIA_EXTENSIONS)),
                ),
                (self._t("All files"), "*.*"),
            ),
        )
        if not chosen:
            return
        path = Path(chosen).expanduser()
        if not path.is_file() or path.suffix.lower() not in PLAYABLE_MEDIA_EXTENSIONS:
            messagebox.showinfo(
                self._t("Unsupported media"),
                self._t("Choose a supported audio or video file."),
                parent=current_window or self.root,
            )
            return
        try:
            self._play_media_in_app(path)
        except (AttributeError, ImportError, OSError, RuntimeError) as error:
            messagebox.showerror(
                self._t("Could not open media"),
                f"{path.name}\n\n{error}",
                parent=self.root,
            )

    def _selected_media_path(self) -> Path | None:
        path = getattr(self, "_local_media_path", None)
        selected = self.jobs.selection()
        if path is None and selected:
            if not self._integrity_guard(selected[0]):
                return None
            path = self._selected_output_path()
        if selected and (path is None or not path.is_file()):
            path = self._growing_file_for_job(selected[0]) or path
        if path is not None and path.name.casefold().endswith(".part") and path.is_file():
            from growing_media import check_ready

            verdict, reason = check_ready(path)
            if verdict != "ready":
                messagebox.showinfo(
                    self._t("Not ready to watch yet"),
                    self._t(reason or "Buffering the start of the video…")
                    + ("\n\n" + self._t("Try again in a moment.") if verdict == "not_yet" else ""),
                    parent=self.root,
                )
                return None
            return path
        if path is None or not path.is_file():
            path = self._choose_local_media()
            if path is None:
                return None
        if path.suffix.lower() not in PLAYABLE_MEDIA_EXTENSIONS:
            messagebox.showinfo(
                self._t("Unsupported media"),
                self._t("The selected file is not a recognized audio or video format."),
                parent=self.root,
            )
            return None
        return path

    def _in_app_media_for(self, instance, path: Path):
        """VLC media for the Smart Player: the file, or a local stream while it downloads."""
        self._stop_in_app_watch_server()
        if not path.name.casefold().endswith(".part"):
            return instance.media_new(str(path))
        from growing_media import GrowingServer

        self._in_app_watch_server = GrowingServer(path, active=path.is_file)
        media = instance.media_new(self._in_app_watch_server.url)
        for option in self._watch_media_options(path):
            media.add_option(option)
        return media

    def _stop_in_app_watch_server(self) -> None:
        server = getattr(self, "_in_app_watch_server", None)
        self._in_app_watch_server = None
        if server is not None:
            try:
                threading.Thread(
                    target=server.stop,
                    name="smart-vlc-watch-server-stop",
                    daemon=True,
                ).start()
            except RuntimeError:
                server.stop()

    def _play_media_in_app(self, path: Path) -> None:
        import importlib

        if not getattr(self, "_preserve_video_preview", False):
            self._stop_video_preview()
        self._prepare_bundled_vlc_runtime()
        vlc = importlib.import_module("vlc")
        if getattr(self, "_in_app_player_window", None) is not None:
            self._close_in_app_player()

        window = tk.Toplevel(self.root)
        window.title(f"Smart VLC — {path.name}")
        window.geometry("1120x700")
        window.minsize(800, 500)
        window.configure(background="#101318")
        window.columnconfigure(0, weight=1)
        window.rowconfigure(0, weight=1)
        window.protocol("WM_DELETE_WINDOW", self._close_in_app_player)
        window.bind("<F11>", self._toggle_in_app_fullscreen, add="+")
        window.bind("<Escape>", self._exit_in_app_fullscreen, add="+")
        window.bind("<space>", self._toggle_in_app_playback_from_key, add="+")
        # Bind media navigation/volume directly to the player toplevel too.
        # bind_all alone can be bypassed by VLC/Tk focus and menu grabs.
        for sequence in _PLAYBACK_KEY_SEQUENCES:
            window.bind(sequence, self._handle_playback_arrow_key, add="+")
        window.bind("<KeyPress>", self._show_in_app_controls, add="+")
        window.bind("<Motion>", self._show_in_app_controls, add="+")
        window.bind("<ButtonPress-1>", self._begin_in_app_control_interaction, add="+")
        window.bind("<ButtonRelease-1>", self._end_in_app_control_interaction, add="+")
        self._in_app_player_window = window
        self._in_app_media_title = path.name
        self._in_app_media_path = path.resolve()
        self._in_app_resume_pending = (
            None if path.name.casefold().endswith(".part") else self._resume_lookup(path)
        )
        self._in_app_last_time_ms = 0
        self._in_app_last_duration_ms = 0
        self._in_app_resume_saved_at = 0.0

        self._in_app_player_status = tk.StringVar(value=self._t("Playback started"))
        self._in_app_controls_visible = False
        self._in_app_controls_after = None
        self._in_app_controls_fade_after = None
        self._in_app_controls_opacity = 0.0
        self._in_app_pointer_after = None
        self._in_app_control_interaction = False
        self._in_app_pointer_down = False
        self._in_app_last_pointer = None
        self._in_app_timeline_hover = False
        self._in_app_duration_ms = 0
        self._in_app_seeking = False

        video_surface = tk.Frame(window, background="#101820")
        video_surface.grid(row=0, column=0, sticky="nsew")
        self._in_app_video_surface = video_surface
        for sequence in _PLAYBACK_KEY_SEQUENCES:
            video_surface.bind(sequence, self._handle_playback_arrow_key, add="+")
        video_surface.focus_set()
        video_surface.bind("<Configure>", self._raise_in_app_controls_overlay, add="+")
        video_surface.bind("<Motion>", self._show_in_app_controls, add="+")
        video_surface.bind("<ButtonPress-1>", self._show_in_app_controls, add="+")
        video_surface.bind("<Double-Button-1>", self._toggle_in_app_fullscreen, add="+")

        controls_window = tk.Toplevel(window)
        controls_window.withdraw()
        controls_window.overrideredirect(True)
        controls_window.transient(window)
        controls_window.attributes("-alpha", 0.0)
        controls_window.bind("<F11>", self._toggle_in_app_fullscreen, add="+")
        controls_window.bind("<Escape>", self._exit_in_app_fullscreen, add="+")
        controls_window.bind("<space>", self._toggle_in_app_playback_from_key, add="+")
        for sequence in _PLAYBACK_KEY_SEQUENCES:
            controls_window.bind(sequence, self._handle_playback_arrow_key, add="+")
        controls_window.bind("<KeyPress>", self._show_in_app_controls, add="+")
        self._in_app_controls_overlay_window = controls_window
        top_controls_window = tk.Toplevel(window)
        top_controls_window.withdraw()
        top_controls_window.overrideredirect(True)
        top_controls_window.transient(window)
        top_controls_window.attributes("-alpha", 0.0)
        top_controls_window.bind("<F11>", self._toggle_in_app_fullscreen, add="+")
        top_controls_window.bind("<Escape>", self._exit_in_app_fullscreen, add="+")
        top_controls_window.bind("<space>", self._toggle_in_app_playback_from_key, add="+")
        for sequence in _PLAYBACK_KEY_SEQUENCES:
            top_controls_window.bind(sequence, self._handle_playback_arrow_key, add="+")
        top_controls_window.bind("<KeyPress>", self._show_in_app_controls, add="+")
        self._in_app_top_controls_overlay_window = top_controls_window
        top_controls = tk.Frame(
            top_controls_window,
            background="#101820",
            padx=12,
            pady=5,
            highlightthickness=0,
        )
        top_controls.pack(fill="both", expand=True)
        top_controls.columnconfigure(1, weight=1)
        # Keep the title visually centered after removing the duplicate top
        # settings button; the single settings entry remains in the bottom bar.
        top_controls.columnconfigure(2, minsize=40)
        self._in_app_top_controls_overlay = top_controls
        self._in_app_top_back_button = tk.Button(
            top_controls,
            text="← Back",
            command=self._close_in_app_player,
            width=7,
            cursor="hand2",
            font=("Segoe UI", 10, "bold"),
            background="#101820",
            foreground="#FFFFFF",
            activebackground="#263746",
            activeforeground="#FFFFFF",
            relief="flat",
            borderwidth=0,
            highlightthickness=0,
        )
        self._in_app_top_back_button.grid(row=0, column=0, sticky="w")
        self._in_app_open_video_button = tk.Button(
            top_controls,
            text="＋ Open",
            command=self._open_another_in_app_video,
            width=8,
            cursor="hand2",
            font=("Segoe UI", 10, "bold"),
            background="#101820",
            foreground="#FFFFFF",
            activebackground="#263746",
            activeforeground="#FFFFFF",
            relief="flat",
            borderwidth=0,
            highlightthickness=0,
        )
        self._in_app_open_video_button.grid(row=0, column=2, sticky="e")
        self._in_app_top_title_label = tk.Label(
            top_controls,
            text=self._in_app_media_title,
            background="#101820",
            foreground="#FFFFFF",
            font=("Segoe UI", 11, "bold"),
            anchor="center",
        )
        self._in_app_top_title_label.grid(row=0, column=1, sticky="ew")
        controls_overlay = tk.Frame(
            controls_window,
            background="#101820",
            padx=8,
            pady=4,
            highlightthickness=0,
        )
        controls_overlay.pack(fill="both", expand=True)
        self._in_app_controls_overlay = controls_overlay
        controls_overlay.columnconfigure(5, weight=1, minsize=100)

        def make_button(parent, text: str, command, font_size: int = 13, width: int | None = 3):
            kwargs = {
                "text": text,
                "command": command,
                "takefocus": True,
                "cursor": "hand2",
                "font": ("Segoe UI Symbol", font_size),
                "background": "#000000",
                "foreground": "#FFFFFF",
                "activebackground": "#202020",
                "activeforeground": "#FFFFFF",
                "relief": "flat",
                "borderwidth": 0,
                "highlightthickness": 0,
                "padx": 5,
                "pady": 3,
            }
            if width is not None:
                kwargs["width"] = width
            button = tk.Button(parent, **kwargs)
            return button

        playback_button = make_button(
            controls_overlay, "Ⅱ", self._toggle_in_app_playback, 12
        )
        playback_button.grid(row=0, column=0, padx=(0, 2))
        self._in_app_playback_button = playback_button

        self._in_app_current_time = tk.StringVar(value="00:00")
        self._in_app_duration = tk.StringVar(value="00:00")
        self._in_app_position_var = tk.DoubleVar(value=0)
        current_time_label = tk.Label(
            controls_overlay,
            textvariable=self._in_app_current_time,
            width=6,
            anchor="e",
            background="#101820",
            foreground="#FFFFFF",
            font=("Segoe UI", 9),
        )
        current_time_label.grid(row=0, column=4, padx=(8, 6))
        self._in_app_timeline = tk.Canvas(
            controls_overlay,
            height=20,
            background="#101820",
            highlightthickness=0,
            cursor="hand2",
        )
        self._in_app_timeline.grid(row=0, column=5, sticky="ew", padx=4)
        self._in_app_timeline.bind("<ButtonPress-1>", self._begin_in_app_seek, add="+")
        self._in_app_timeline.bind("<B1-Motion>", self._update_in_app_seek, add="+")
        self._in_app_timeline.bind("<ButtonRelease-1>", self._seek_in_app_player, add="+")
        self._in_app_timeline.bind(
            "<Enter>", lambda _event: self._set_in_app_timeline_hover(True), add="+"
        )
        self._in_app_timeline.bind(
            "<Leave>", lambda _event: self._set_in_app_timeline_hover(False), add="+"
        )
        duration_label = tk.Label(
            controls_overlay,
            textvariable=self._in_app_duration,
            width=6,
            anchor="w",
            background="#101820",
            foreground="#D0D0D0",
            font=("Segoe UI", 9),
        )
        duration_label.grid(row=0, column=6, padx=(6, 8))
        self._in_app_audio_track = tk.StringVar(value="")
        self._in_app_audio_tracks: dict[str, int] = {}
        self._in_app_audio_tracks_loaded = False
        self._in_app_audio_switch = None
        self._in_app_playback_rate = tk.StringVar(value="1.0x")
        self._in_app_subtitle_track = tk.StringVar(value="")
        self._in_app_subtitle_tracks: dict[str, int] = {}
        self._in_app_subtitle_tracks_loaded = False

        self._in_app_audio_button = make_button(
            controls_overlay,
            "🎧 Audio",
            lambda: self._show_in_app_audio_menu(self._in_app_audio_button),
            9,
            width=None,
        )
        self._in_app_audio_button.grid(row=0, column=7, padx=(0, 4))
        self._in_app_audio_button.grid_remove()

        self._in_app_cc_button = make_button(
            controls_overlay,
            "CC",
            self._toggle_in_app_subtitles,
            10,
        )
        self._in_app_cc_button.grid(row=0, column=8, padx=(0, 4))
        self._in_app_cc_button.grid_remove()

        self._in_app_snapshot_button = make_button(
            controls_overlay,
            "📷",
            self._take_in_app_snapshot,
            11,
        )
        self._in_app_snapshot_button.grid(row=0, column=9, padx=(0, 2))

        self._in_app_ab_loop_button = make_button(
            controls_overlay,
            "A-B",
            self._toggle_in_app_ab_loop,
            9,
        )
        self._in_app_ab_loop_button.grid(row=0, column=10, padx=(0, 2))

        self._in_app_settings_button = make_button(
            controls_overlay,
            "⚙",
            lambda: self._show_in_app_settings_menu(
                self._in_app_settings_button
            ),
            14,
        )
        self._in_app_settings_button.grid(row=0, column=11, padx=(2, 2))

        volume_icon = tk.Label(
            controls_overlay,
            text="◖))",
            background="#101820",
            foreground="#FFFFFF",
            font=("Segoe UI", 9),
        )
        volume_icon.grid(row=0, column=1, padx=(2, 3))
        volume = tk.IntVar(value=80)
        self._in_app_volume_var = volume
        self._in_app_volume_label = tk.StringVar(value="80%")
        volume_value_label = tk.Label(
            controls_overlay,
            textvariable=self._in_app_volume_label,
            width=4,
            anchor="e",
            background="#101820",
            foreground="#D0D0D0",
            font=("Segoe UI", 9),
        )
        volume_value_label.grid(row=0, column=2, padx=(0, 2))
        volume_scale = tk.Scale(
            controls_overlay,
            from_=0,
            to=100,
            orient="horizontal",
            variable=volume,
            command=lambda value: self._set_in_app_volume(value),
            length=76,
            showvalue=False,
            sliderlength=10,
            troughcolor="#707070",
            background="#101820",
            foreground="#FFFFFF",
            activebackground="#FF3333",
            highlightthickness=0,
            borderwidth=0,
            relief="flat",
            takefocus=True,
        )
        volume_scale.grid(row=0, column=3, padx=(0, 4))

        fullscreen_button = make_button(
            controls_overlay,
            "⛶",
            self._toggle_in_app_fullscreen,
            14,
        )
        fullscreen_button.grid(row=0, column=12, padx=(0, 2))
        self._in_app_fullscreen_button = fullscreen_button

        top_widgets = (
            self._in_app_top_back_button,
            self._in_app_top_title_label,
            self._in_app_open_video_button,
        )
        for widget in top_widgets:
            widget.bind("<Enter>", self._show_in_app_controls, add="+")
            widget.bind("<Motion>", self._show_in_app_controls, add="+")
            widget.bind(
                "<ButtonPress-1>",
                self._begin_in_app_control_interaction,
                add="+",
            )
            widget.bind(
                "<ButtonRelease-1>",
                self._end_in_app_control_interaction,
                add="+",
            )

        self._in_app_vlc = vlc
        self._in_app_player_status_text = self._t("Playback started")
        self._in_app_audio_refresh_ticks = 0
        self._in_app_playback_after = None
        self._in_app_fullscreen = False
        for widget in (
            playback_button,
            current_time_label,
            self._in_app_timeline,
            duration_label,
            self._in_app_audio_button,
            self._in_app_cc_button,
            self._in_app_snapshot_button,
            self._in_app_ab_loop_button,
            self._in_app_settings_button,
            volume_icon,
            volume_value_label,
            volume_scale,
            fullscreen_button,
        ):
            widget.bind("<Enter>", self._show_in_app_controls, add="+")
            widget.bind("<Motion>", self._show_in_app_controls, add="+")
            widget.bind(
                "<ButtonPress-1>",
                self._begin_in_app_control_interaction,
                add="+",
            )
            widget.bind(
                "<ButtonRelease-1>",
                self._end_in_app_control_interaction,
                add="+",
            )

        window.update_idletasks()
        # Capture Tk-owned values before starting native VLC work. Creating a
        # libVLC instance, opening media, and starting a decoder can block on
        # Windows device/plugin initialization, so none of those calls may run
        # on the Tk event-loop thread.
        native_handle = video_surface.winfo_id()
        initial_volume = volume.get()
        startup_cancelled = threading.Event()
        startup_result = Future()
        self._in_app_start_cancel = startup_cancelled
        self._in_app_start_future = startup_result
        self._in_app_player_status.set(self._t("Starting playback…"))

        def initialize_native_player() -> None:
            instance = None
            player = None
            try:
                vlc_args = [
                    "--no-video-title-show",
                    "--vout=direct3d9",
                    "--avcodec-hw=none",
                ] if sys.platform == "win32" else ["--no-video-title-show"]
                instance = vlc.Instance(vlc_args)
                player = instance.media_player_new()
                player.set_media(self._in_app_media_for(instance, path))
                if sys.platform == "win32":
                    player.set_hwnd(native_handle)
                elif sys.platform == "darwin":
                    player.set_nsobject(native_handle)
                else:
                    player.set_xwindow(native_handle)
                player.audio_set_mute(False)
                player.audio_set_volume(initial_volume)
                if player.play() == -1:
                    raise RuntimeError("VLC could not start playback.")
                if startup_cancelled.is_set():
                    raise RuntimeError("Smart Player was closed during startup.")
                startup_result.set_result((instance, player))
            except BaseException as error:
                if player is not None:
                    for cleanup in (player.stop, player.release):
                        try:
                            cleanup()
                        except Exception:
                            pass
                if instance is not None:
                    try:
                        instance.release()
                    except Exception:
                        pass
                try:
                    self._stop_in_app_watch_server()
                except Exception:
                    pass
                startup_result.set_exception(error)

        def finish_native_startup() -> None:
            if not startup_result.done():
                if self._in_app_player_window is window:
                    self.root.after(50, finish_native_startup)
                return
            try:
                instance, player = startup_result.result()
            except Exception as error:
                if self._in_app_player_window is window:
                    self._close_in_app_player()
                    messagebox.showerror(
                        self._t("Could not start Smart Player"),
                        str(error),
                        parent=self.root,
                    )
                return

            if self._in_app_player_window is not window or startup_cancelled.is_set():
                # The user closed the player while VLC was initializing.
                def release_late_player() -> None:
                    for cleanup in (player.stop, player.release):
                        try:
                            cleanup()
                        except Exception:
                            pass
                    try:
                        instance.release()
                    except Exception:
                        pass
                threading.Thread(
                    target=release_late_player,
                    name="smart-vlc-late-release",
                    daemon=True,
                ).start()
                self._stop_in_app_watch_server()
                return

            self._in_app_vlc_instance = instance
            self._in_app_player = player
            window.lift()
            window.focus_set()
            self._in_app_player_status.set(self._t("Playback started"))
            self._set_in_app_launcher_buttons(True)
            self._refresh_in_app_audio_tracks()
            self._refresh_in_app_subtitle_tracks()
            self._draw_in_app_timeline()
            self._poll_in_app_playback()
            self._show_in_app_controls()
            self._in_app_pointer_after = self.root.after(
                150,
                self._poll_in_app_pointer,
            )

        # Show the player controls immediately while VLC initializes in
        # the background. This also positions the overlay using the current
        # video-surface geometry instead of leaving the startup window bare.
        self._show_in_app_controls()
        threading.Thread(
            target=initialize_native_player,
            name="smart-vlc-startup",
            daemon=True,
        ).start()
        self.root.after(50, finish_native_startup)

    def _prepare_bundled_vlc_runtime(self) -> None:
        global _VLC_DLL_DIRECTORY

        if sys.platform != "win32":
            return
        app_directory = (
            Path(sys.executable).resolve().parent
            if getattr(sys, "frozen", False)
            else Path(__file__).resolve().parent
        )
        candidates = [app_directory / "VLC"]
        for program_files in (
            os.environ.get("ProgramFiles", "C:/Program Files"),
            os.environ.get("ProgramFiles(x86)", "C:/Program Files (x86)"),
        ):
            candidates.append(Path(program_files) / "VideoLAN" / "VLC")
        vlc_executable = shutil.which("vlc")
        if vlc_executable:
            candidates.append(Path(vlc_executable).resolve().parent)

        vlc_directory = next(
            (
                candidate for candidate in candidates
                if (candidate / "libvlc.dll").is_file()
                and (candidate / "plugins").is_dir()
            ),
            None,
        )
        if vlc_directory is None:
            return

        plugin_directory = vlc_directory / "plugins"
        libvlc_path = vlc_directory / "libvlc.dll"
        os.environ["PYTHON_VLC_LIB_PATH"] = str(libvlc_path)
        os.environ["PYTHON_VLC_MODULE_PATH"] = str(plugin_directory)
        os.environ["VLC_PLUGIN_PATH"] = str(plugin_directory)
        path_entries = os.environ.get("PATH", "").split(os.pathsep)
        normalized_vlc_directory = os.path.normcase(str(vlc_directory))
        if normalized_vlc_directory not in {
            os.path.normcase(entry) for entry in path_entries
        }:
            os.environ["PATH"] = str(vlc_directory) + os.pathsep + os.environ.get(
                "PATH", ""
            )
        if _VLC_DLL_DIRECTORY is None and hasattr(os, "add_dll_directory"):
            _VLC_DLL_DIRECTORY = os.add_dll_directory(str(vlc_directory))

    @staticmethod
    def _compact_in_app_title(title: str, max_length: int = 72) -> str:
        if len(title) <= max_length:
            return title
        return f"{title[:max_length - 3]}..."

    def _poll_in_app_playback(self) -> None:
        # Clear the timer ID after its callback fires; replay can restart polling.
        self._in_app_playback_after = None
        player = getattr(self, "_in_app_player", None)
        window = getattr(self, "_in_app_player_window", None)
        if player is None or window is None:
            return
        vlc = self._in_app_vlc
        try:
            state = player.get_state()
            duration = max(0, player.get_length())
            current_time = max(0, player.get_time())
        except Exception:
            # Native VLC status queries can fail transiently. Keep the
            # monitoring loop alive instead of letting Tk abandon this timer.
            self._set_in_app_player_status(
                self._t("Playback status temporarily unavailable")
            )
            self._in_app_playback_after = self.root.after(
                500, self._poll_in_app_playback
            )
            return
        ended = state in {getattr(vlc.State, "Ended", None), getattr(vlc.State, "Error", None)}
        if self._handoff_watch(player, getattr(self, "_in_app_vlc_instance", None),
                               getattr(self, "_in_app_watch_server", None), ended):
            self._in_app_playback_after = self.root.after(300, self._poll_in_app_playback)
            return
        ab_loop = getattr(self, "_in_app_ab_loop", None)
        if ab_loop and ab_loop.get("A") is not None and ab_loop.get("B") is not None:
            if current_time >= ab_loop["B"]:
                try:
                    boundary_seek_failed = player.set_time(ab_loop["A"]) == -1
                except Exception:
                    # VLC native bindings may raise instead of returning -1.
                    boundary_seek_failed = True
                if boundary_seek_failed:
                    ab_loop["A"] = None
                    ab_loop["B"] = None
                    loop_button = getattr(self, "_in_app_ab_loop_button", None)
                    if loop_button is not None:
                        loop_button.configure(text="A-B", foreground="#FFFFFF")
                    self._set_in_app_player_status(
                        self._t("A-B loop seek failed; loop cleared")
                    )
                else:
                    current_time = ab_loop["A"]
        self._in_app_duration_ms = duration
        self._in_app_duration.set(self._format_in_app_time(duration))
        self._in_app_current_time.set(self._format_in_app_time(current_time))
        try:
            seekable = duration > 0 and player.is_seekable()
        except Exception:
            # Some VLC backends can temporarily fail seekability queries.
            # Preserve the current UI and retry instead of killing polling.
            self._set_in_app_player_status(
                self._t("Playback seek status temporarily unavailable")
            )
            self._in_app_playback_after = self.root.after(
                500, self._poll_in_app_playback
            )
            return
        self._resume_playback_tick(player, current_time, duration, seekable, state == vlc.State.Ended)
        if seekable and not self._in_app_seeking:
            self._in_app_position_var.set(min(100, current_time * 100 / duration))
        self._draw_in_app_timeline()
        # Track enumeration invokes native VLC APIs and can block the Tk
        # event loop on large files or slow decoders. Track lists are loaded
        # when playback opens and refreshed on demand from the track menus.
        if state == vlc.State.Ended:
            if ab_loop and ab_loop.get("A") is not None and ab_loop.get("B") is not None:
                try:
                    restart_play_failed = player.play() == -1
                except Exception:
                    # A native VLC exception must follow the same cleanup path
                    # as its documented -1 playback-start failure.
                    restart_play_failed = True
                if restart_play_failed:
                    self._in_app_playback_button.configure(text="▶")
                    self._set_in_app_launcher_buttons(False)
                    self._set_in_app_player_status(self._t("Could not restart playback"))
                    self._show_in_app_controls()
                    messagebox.showerror(
                        self._t("Could not restart playback"),
                        self._t("VLC could not restart playback for the A-B loop."),
                        parent=window,
                    )
                    return
                try:
                    restart_seek_failed = player.set_time(ab_loop["A"]) == -1
                except Exception:
                    # A failed native seek must not abort playback polling.
                    restart_seek_failed = True
                if restart_seek_failed:
                    ab_loop["A"] = None
                    ab_loop["B"] = None
                    loop_button = getattr(self, "_in_app_ab_loop_button", None)
                    if loop_button is not None:
                        loop_button.configure(text="A-B", foreground="#FFFFFF")
                    self._set_in_app_player_status(
                        self._t("A-B loop restart seek failed; loop cleared")
                    )
                self._in_app_playback_after = self.root.after(500, self._poll_in_app_playback)
                return
            self._in_app_playback_button.configure(text="▶")
            self._set_in_app_launcher_buttons(False)
            self._set_in_app_player_status(self._t("Playback finished"))
            self._show_in_app_controls()
            return
        if state == vlc.State.Error:
            self._in_app_playback_button.configure(text="▶")
            self._set_in_app_launcher_buttons(False)
            self._set_in_app_player_status(self._t("Playback failed"))
            self._show_in_app_controls()
            messagebox.showerror(
                self._t("Could not play media"),
                self._t("VLC could not play this media file."),
                parent=window,
            )
            return
        self._in_app_playback_after = self.root.after(250, self._poll_in_app_playback)

    @staticmethod
    def _format_in_app_time(milliseconds: int) -> str:
        total_seconds = max(0, milliseconds // 1000)
        hours, remainder = divmod(total_seconds, 3600)
        minutes, seconds = divmod(remainder, 60)
        if hours:
            return f"{hours}:{minutes:02}:{seconds:02}"
        return f"{minutes:02}:{seconds:02}"

    def _draw_in_app_timeline(self) -> None:
        timeline = getattr(self, "_in_app_timeline", None)
        if timeline is None:
            return
        width = max(1, timeline.winfo_width())
        height = max(1, timeline.winfo_height())
        start = 5
        end = max(start + 1, width - 5)
        center_y = height / 2
        active = (
            getattr(self, "_in_app_timeline_hover", False)
            or getattr(self, "_in_app_seeking", False)
        )
        thickness = 8 if active else 4
        timeline.delete("all")
        timeline.create_line(
            start,
            center_y,
            end,
            center_y,
            fill="#707070",
            width=thickness,
            capstyle="round",
        )
        position_var = getattr(self, "_in_app_position_var", None)
        progress = (
            max(0.0, min(100.0, float(position_var.get())))
            if position_var is not None
            else 0.0
        )
        played_end = start + (end - start) * progress / 100
        if played_end > start:
            timeline.create_line(
                start,
                center_y,
                played_end,
                center_y,
                fill="#FF3333",
                width=thickness,
                capstyle="butt",
            )
        if active:
            radius = 6
            timeline.create_oval(
                played_end - radius,
                center_y - radius,
                played_end + radius,
                center_y + radius,
                fill="#FFFFFF",
                outline="#FFFFFF",
            )

    def _set_in_app_timeline_hover(self, hovering: bool) -> None:
        self._in_app_timeline_hover = hovering
        self._draw_in_app_timeline()
        if hovering:
            self._cancel_in_app_controls_hide()
        else:
            self._show_in_app_controls()

    def _set_in_app_seek_from_event(self, event) -> None:
        timeline = getattr(self, "_in_app_timeline", None)
        if timeline is None:
            return
        width = max(1, timeline.winfo_width())
        usable_width = max(1, width - 10)
        position = (float(event.x) - 5) * 100 / usable_width
        position = max(0.0, min(100.0, position))
        self._in_app_position_var.set(position)
        current_time = getattr(self, "_in_app_current_time", None)
        duration_ms = getattr(self, "_in_app_duration_ms", 0)
        if current_time is not None and duration_ms > 0:
            current_time.set(
                self._format_in_app_time(round(duration_ms * position / 100))
            )
        self._draw_in_app_timeline()

    def _begin_in_app_seek(self, event=None) -> None:
        player = getattr(self, "_in_app_player", None)
        if player is None or self._in_app_duration_ms <= 0:
            return
        try:
            if not player.is_seekable():
                return
        except Exception:
            self._set_in_app_player_status(
                self._t("Seek temporarily unavailable; try again")
            )
            return
        self._in_app_seeking = True
        self._in_app_control_interaction = True
        self._cancel_in_app_controls_hide()
        if event is not None:
            self._set_in_app_seek_from_event(event)

    def _update_in_app_seek(self, event=None) -> None:
        if not self._in_app_seeking:
            return
        if event is not None:
            self._set_in_app_seek_from_event(event)

    def _seek_in_app_player(self, event=None) -> None:
        player = getattr(self, "_in_app_player", None)
        seek_failed = False
        if player is not None and self._in_app_seeking:
            try:
                if event is not None:
                    self._set_in_app_seek_from_event(event)
                duration = max(0, player.get_length())
                if duration > 0 and player.is_seekable():
                    position = max(
                        0.0, min(100.0, float(self._in_app_position_var.get()))
                    )
                    requested_time = round(duration * position / 100)
                    try:
                        seek_failed = player.set_time(requested_time) == -1
                    except Exception:
                        # VLC bindings can raise as well as return -1 on failure.
                        seek_failed = True
                    if seek_failed:
                        try:
                            actual_time = max(0, player.get_time())
                            self._in_app_position_var.set(
                                min(100, actual_time * 100 / duration)
                            )
                            current_time = getattr(
                                self, "_in_app_current_time", None
                            )
                            if current_time is not None:
                                current_time.set(
                                    self._format_in_app_time(actual_time)
                                )
                        except Exception:
                            # Keep the control state recoverable even if VLC's
                            # position query also fails.
                            pass
                        self._set_in_app_player_status(
                            self._t("Could not seek to selected position")
                        )
            finally:
                # A native VLC exception must not leave dragging mode stuck.
                self._in_app_seeking = False
                self._in_app_control_interaction = False
                self._draw_in_app_timeline()
                self._show_in_app_controls()
        else:
            self._in_app_seeking = False
            self._in_app_control_interaction = False
            self._draw_in_app_timeline()
            self._show_in_app_controls()

    def _begin_in_app_control_interaction(self, _event=None) -> None:
        self._in_app_control_interaction = True
        self._cancel_in_app_controls_hide()
        self._show_in_app_controls()

    def _end_in_app_control_interaction(self, _event=None) -> None:
        self._in_app_control_interaction = False
        self._show_in_app_controls()

    def _show_in_app_controls(self, _event=None) -> None:
        overlay = getattr(self, "_in_app_controls_overlay", None)
        overlay_window = getattr(self, "_in_app_controls_overlay_window", None)
        if overlay is None or overlay_window is None:
            return
        top_window = getattr(self, "_in_app_top_controls_overlay_window", None)
        if not getattr(self, "_in_app_controls_visible", False):
            self._in_app_controls_opacity = 0.0
            for control_window in (overlay_window, top_window):
                if control_window is not None:
                    control_window.attributes("-alpha", 0.0)
            self._in_app_controls_visible = True
        overlay_window.deiconify()
        if top_window is not None:
            if getattr(self, "_in_app_fullscreen", False):
                top_window.deiconify()
            else:
                top_window.withdraw()
        self._raise_in_app_controls_overlay()
        if getattr(self, "_in_app_controls_opacity", 0.0) < 0.78:
            self._start_in_app_controls_fade(0.78)
        self._schedule_in_app_controls_hide()

    def _cancel_in_app_controls_hide(self) -> None:
        after_id = getattr(self, "_in_app_controls_after", None)
        if after_id is not None:
            try:
                self.root.after_cancel(after_id)
            except tk.TclError:
                pass
        self._in_app_controls_after = None

    def _cancel_in_app_controls_fade(self) -> None:
        after_id = getattr(self, "_in_app_controls_fade_after", None)
        if after_id is not None:
            try:
                self.root.after_cancel(after_id)
            except tk.TclError:
                pass
        self._in_app_controls_fade_after = None

    def _start_in_app_controls_fade(self, target: float) -> None:
        self._cancel_in_app_controls_fade()
        self._in_app_controls_fade_target = target
        self._in_app_controls_fade_remaining = 4
        self._advance_in_app_controls_fade()

    def _advance_in_app_controls_fade(self) -> None:
        overlay_window = getattr(self, "_in_app_controls_overlay_window", None)
        if overlay_window is None:
            self._in_app_controls_fade_after = None
            return
        top_window = getattr(self, "_in_app_top_controls_overlay_window", None)
        remaining = self._in_app_controls_fade_remaining
        target = self._in_app_controls_fade_target
        current = self._in_app_controls_opacity
        self._in_app_controls_opacity = current + (target - current) / remaining
        for control_window in (overlay_window, top_window):
            if control_window is not None:
                control_window.attributes("-alpha", self._in_app_controls_opacity)
        self._in_app_controls_fade_remaining = remaining - 1
        if self._in_app_controls_fade_remaining == 0:
            self._in_app_controls_fade_after = None
            if target == 0.0:
                for control_window in (overlay_window, top_window):
                    if control_window is not None:
                        control_window.withdraw()
                self._in_app_controls_visible = False
            return
        self._in_app_controls_fade_after = self.root.after(
            40,
            self._advance_in_app_controls_fade,
        )

    def _schedule_in_app_controls_hide(self) -> None:
        self._cancel_in_app_controls_hide()
        player = getattr(self, "_in_app_player", None)
        if player is None:
            return
        try:
            playing = player.is_playing()
        except Exception:
            # Native VLC status queries can raise while a stream changes state.
            # Leave controls visible; a later interaction can schedule hiding.
            return
        if (
            not playing
            or self._in_app_seeking
            or self._in_app_control_interaction
            or getattr(self, "_in_app_timeline_hover", False)
        ):
            return
        self._in_app_controls_after = self.root.after(
            3500,
            self._hide_in_app_controls,
        )

    def _hide_in_app_controls(self) -> None:
        self._in_app_controls_after = None
        player = getattr(self, "_in_app_player", None)
        if player is None:
            self._show_in_app_controls()
            return
        try:
            playing = player.is_playing()
        except Exception:
            # Do not let a transient VLC exception escape a Tk timer callback
            # and leave the playback controls hidden or the UI unresponsive.
            self._show_in_app_controls()
            return
        if not playing:
            self._show_in_app_controls()
            return
        if (
            self._in_app_seeking
            or self._in_app_control_interaction
            or getattr(self, "_in_app_timeline_hover", False)
        ):
            return
        self._start_in_app_controls_fade(0.0)

    def _left_mouse_button_down(self) -> bool:
        if sys.platform != "win32":
            return False
        import ctypes

        return bool(ctypes.windll.user32.GetAsyncKeyState(0x01) & 0x8000)

    def _poll_in_app_pointer(self) -> None:
        window = getattr(self, "_in_app_player_window", None)
        if window is None:
            return
        try:
            if not window.winfo_exists():
                return
            pointer = (window.winfo_pointerx(), window.winfo_pointery())
            left = window.winfo_rootx()
            top = window.winfo_rooty()
            inside = (
                left <= pointer[0] < left + window.winfo_width()
                and top <= pointer[1] < top + window.winfo_height()
            )
            pressed = self._left_mouse_button_down()
            moved = pointer != self._in_app_last_pointer
            if inside and (moved or (pressed and not self._in_app_pointer_down)):
                self._show_in_app_controls()
            if inside and pressed:
                self._in_app_control_interaction = True
                self._cancel_in_app_controls_hide()
            if self._in_app_pointer_down and not pressed:
                self._in_app_control_interaction = False
                self._show_in_app_controls()
            self._in_app_last_pointer = pointer
            self._in_app_pointer_down = pressed
            self._in_app_pointer_after = self.root.after(
                150,
                self._poll_in_app_pointer,
            )
        except tk.TclError:
            return

    def _raise_in_app_controls_overlay(self, _event=None) -> None:
        overlay = getattr(self, "_in_app_controls_overlay", None)
        overlay_window = getattr(self, "_in_app_controls_overlay_window", None)
        top_overlay = getattr(self, "_in_app_top_controls_overlay", None)
        top_window = getattr(self, "_in_app_top_controls_overlay_window", None)
        surface = getattr(self, "_in_app_video_surface", None)
        if (
            overlay is None
            or overlay_window is None
            or surface is None
            or not getattr(self, "_in_app_controls_visible", False)
        ):
            return
        width = max(1, surface.winfo_width())
        height = max(1, overlay.winfo_reqheight())
        x = surface.winfo_rootx()
        surface_y = surface.winfo_rooty()
        surface_height = surface.winfo_height()
        bottom_y = surface_y + surface_height - height
        overlay_window.geometry(f"{width}x{height}{x:+d}{bottom_y:+d}")
        overlay_window.lift()
        if top_overlay is not None and top_window is not None:
            if getattr(self, "_in_app_fullscreen", False):
                top_height = max(1, top_overlay.winfo_reqheight())
                top_window.geometry(f"{width}x{top_height}{x:+d}{surface_y:+d}")
                top_window.lift()
            else:
                top_window.withdraw()

    def _toggle_in_app_playback(self) -> None:
        player = getattr(self, "_in_app_player", None)
        if player is None:
            return
        try:
            playing = player.is_playing()
            if playing:
                player.pause()
            else:
                play_result = player.play()
        except Exception:
            # python-vlc can raise while the native player is transitioning.
            # Preserve button/timer state and let the polling loop retry.
            self._set_in_app_player_status(self._t("Playback command failed"))
            self._show_in_app_controls()
            return

        if playing:
            label = self._t("Play")
            status = self._t("Playback paused")
            self._set_in_app_launcher_buttons(False)
        else:
            # VLC reports an immediate start failure with -1. Do not update
            # controls or schedule polling as though playback had begun.
            if play_result == -1:
                self._set_in_app_launcher_buttons(False)
                button = getattr(self, "_in_app_playback_button", None)
                if button is not None:
                    button.configure(text="▶")
                self._set_in_app_player_status(self._t("Could not start playback"))
                messagebox.showerror(
                    self._t("Could not play media"),
                    self._t("VLC could not start playback."),
                    parent=getattr(self, "_in_app_player_window", None),
                )
                self._show_in_app_controls()
                return
            label = self._t("Pause")
            status = self._t("Playback started")
            self._set_in_app_launcher_buttons(True)
            # Playback may have ended and stopped the polling loop.
            if getattr(self, "_in_app_playback_after", None) is None:
                self._in_app_playback_after = self.root.after(
                    250, self._poll_in_app_playback
                )
            switch = getattr(self, "_in_app_audio_switch", None)
            if isinstance(switch, dict) and switch.get("target") is not None:
                self._choose_in_app_audio_track(switch["target"])
        button = getattr(self, "_in_app_playback_button", None)
        if button is not None:
            button.configure(text="▶" if label == self._t("Play") else "Ⅱ")
        self._set_in_app_player_status(status)
        self._show_in_app_controls()

    def _take_in_app_snapshot(self) -> None:
        player = getattr(self, "_in_app_player", None)
        window = getattr(self, "_in_app_player_window", None)
        if player is None or window is None:
            return
        dest_folder = Path(self.destination.get().strip() or Path.home() / "Downloads")
        snapshot_dir = dest_folder / "Screenshots"
        try:
            snapshot_dir.mkdir(parents=True, exist_ok=True)
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
            # Reserve the path atomically so concurrent snapshots never overwrite.
            suffix = 0
            while True:
                suffix_text = f"_{suffix}" if suffix else ""
                target_file = snapshot_dir / f"snapshot_{timestamp}{suffix_text}.png"
                try:
                    with target_file.open("xb"):
                        pass
                    break
                except FileExistsError:
                    suffix += 1

            try:
                result = player.video_take_snapshot(0, str(target_file), 0, 0)
                if result == 0:
                    self._set_in_app_player_status(f"Snapshot saved: {target_file.name}")
                else:
                    target_file.unlink(missing_ok=True)
                    self._set_in_app_player_status("Could not take snapshot (no active video)")
            except Exception:
                target_file.unlink(missing_ok=True)
                raise
        except Exception as error:
            self._set_in_app_player_status(f"Snapshot error: {error}")

    def _toggle_in_app_ab_loop(self) -> None:
        player = getattr(self, "_in_app_player", None)
        window = getattr(self, "_in_app_player_window", None)
        if player is None or window is None:
            return
        if not hasattr(self, "_in_app_ab_loop") or self._in_app_ab_loop is None:
            self._in_app_ab_loop = {"A": None, "B": None}

        loop = self._in_app_ab_loop
        btn = getattr(self, "_in_app_ab_loop_button", None)

        # Clearing an established loop does not require querying VLC.
        if loop["A"] is not None and loop["B"] is not None:
            loop["A"] = None
            loop["B"] = None
            if btn:
                btn.configure(text="A-B", foreground="#FFFFFF")
            self._set_in_app_player_status("A-B loop cleared")
            return

        try:
            if not player.is_seekable():
                self._set_in_app_player_status(
                    "A-B loop is unavailable for non-seekable media."
                )
                return
            current_time = max(0, player.get_time())
        except Exception:
            self._set_in_app_player_status(
                "Could not read playback position; A-B loop unchanged"
            )
            return

        if loop["A"] is None:
            loop["A"] = current_time
            loop["B"] = None
            if btn:
                btn.configure(
                    text=f"A:[{self._format_in_app_time(current_time)}]",
                    foreground="#3b82f6",
                )
            self._set_in_app_player_status(
                f"Loop point A set at {self._format_in_app_time(current_time)}"
            )
            return

        try:
            duration = max(0, player.get_length())
        except Exception:
            self._set_in_app_player_status(
                "Could not read media duration; A-B loop unchanged"
            )
            return

        if current_time <= loop["A"]:
            next_b = loop["A"] + 2000
        else:
            next_b = current_time

        # Keep the B marker inside the media duration. If A is already
        # at the end, there is no valid interval to loop.
        if duration > 0:
            next_b = min(next_b, duration)
            if next_b <= loop["A"]:
                self._set_in_app_player_status(
                    "Loop point B must be after A; move A earlier."
                )
                return

        loop["B"] = next_b
        if btn:
            btn.configure(text="🔁 A-B", foreground="#22c55e")
        try:
            seek_result = player.set_time(loop["A"])
        except Exception:
            seek_result = -1
        if seek_result == -1:
            loop["A"] = None
            loop["B"] = None
            if btn:
                btn.configure(text="A-B", foreground="#FFFFFF")
            self._set_in_app_player_status(
                self._t("Could not seek to loop point; A-B loop cleared")
            )
            return
        self._set_in_app_player_status(
            f"Looping A-B ({self._format_in_app_time(loop['A'])} - {self._format_in_app_time(loop['B'])})"
        )

    def _set_in_app_launcher_buttons(self, playing: bool) -> None:
        label = self._t("Pause in app") if playing else self._t("Play in app")
        for name in ("_play_in_app_button", "_open_smart_vlc_button"):
            button = getattr(self, name, None)
            if button is not None:
                button.configure(text=label)

    def _toggle_in_app_playback_from_key(self, event=None) -> str:
        widget = getattr(event, "widget", None)
        if widget is not None:
            try:
                widget_class = widget.winfo_class()
            except tk.TclError:
                widget_class = ""
            if widget_class in {
                "Button", "TButton", "Scale", "TScale", "Entry", "TEntry",
                "TCombobox", "Spinbox", "TSpinbox", "Text",
            }:
                return None
        if getattr(self, "_in_app_player", None) is not None:
            self._toggle_in_app_playback()
            return "break"
        return None

    def _set_in_app_playback_rate(self, _event=None) -> None:
        player = getattr(self, "_in_app_player", None)
        rate_var = getattr(self, "_in_app_playback_rate", None)
        if player is None or rate_var is None:
            return
        self._show_in_app_controls()
        selected_rate = rate_var.get()
        try:
            rate = float(selected_rate.removesuffix("x"))
        except ValueError:
            messagebox.showerror(
                self._t("Invalid playback speed"),
                self._t("Choose one of the available playback speeds."),
                parent=self._in_app_player_window,
            )
            return
        if selected_rate not in _IN_APP_PLAYBACK_RATES:
            messagebox.showerror(
                self._t("Invalid playback speed"),
                self._t("Choose one of the available playback speeds."),
                parent=self._in_app_player_window,
            )
            return
        native_exception = False
        try:
            result = player.set_rate(rate)
        except Exception:
            native_exception = True
            result = -1
        if result == -1:
            current_rate = None
            try:
                current_rate = float(player.get_rate())
            except Exception:
                # A failed native query must not escape the UI callback.
                pass
            restored_rate = getattr(self, "_in_app_last_playback_rate", None)
            if current_rate is not None:
                restored_rate = next(
                    (
                        option
                        for option in _IN_APP_PLAYBACK_RATES
                        if float(option.removesuffix("x")) == current_rate
                    ),
                    f"{current_rate:g}x",
                )
            if restored_rate not in _IN_APP_PLAYBACK_RATES:
                restored_rate = "1.0x"
            rate_var.set(restored_rate)
            if native_exception:
                self._set_in_app_player_status(
                    self._t("Playback speed change failed; try again")
                )
            else:
                messagebox.showerror(
                    self._t("Playback speed unavailable"),
                    self._t("VLC could not change the playback speed."),
                    parent=getattr(self, "_in_app_player_window", None),
                )
            return
        self._in_app_last_playback_rate = selected_rate

    def _set_in_app_player_status(self, text: str) -> None:
        self._in_app_player_status_text = text
        status = getattr(self, "_in_app_player_status", None)
        if status is not None:
            status.set(text)

    def _bind_in_app_control_hint(self, widget, text: str) -> None:
        widget.bind(
            "<Enter>",
            lambda _event: self._show_in_app_control_hint(text),
            add="+",
        )
        widget.bind(
            "<Leave>",
            lambda _event: self._restore_in_app_player_status(),
            add="+",
        )
        widget.bind(
            "<FocusIn>",
            lambda _event: self._show_in_app_control_hint(text),
            add="+",
        )
        widget.bind(
            "<FocusOut>",
            lambda _event: self._restore_in_app_player_status(),
            add="+",
        )

    def _show_in_app_control_hint(self, text: str) -> None:
        status = getattr(self, "_in_app_player_status", None)
        if status is not None:
            status.set(text)

    def _restore_in_app_player_status(self) -> None:
        status = getattr(self, "_in_app_player_status", None)
        if status is not None:
            status_text = getattr(self, "_in_app_player_status_text", None)
            if status_text is None:
                status_text = self._t("Playback started")
            status.set(status_text)

    def _set_in_app_video_target(self, surface) -> None:
        player = getattr(self, "_in_app_player", None)
        if player is None:
            return
        try:
            surface.update()
            handle = surface.winfo_id()
            if sys.platform == "win32":
                player.set_hwnd(handle)
            elif sys.platform == "darwin":
                player.set_nsobject(handle)
            else:
                player.set_xwindow(handle)
        except Exception:
            # Tk surface operations and VLC's native window binding can fail
            # transiently while the player window is being created/replaced.
            self._set_in_app_player_status(
                self._t("Video surface unavailable; playback can be retried")
            )

    def _set_in_app_volume(self, value: str) -> None:
        player = getattr(self, "_in_app_player", None)
        volume = max(0, min(100, round(float(value))))
        volume_var = getattr(self, "_in_app_volume_var", None)
        if player is not None:
            try:
                result = player.audio_set_volume(volume)
            except Exception:
                result = -1
            if result == -1:
                previous = getattr(self, "_in_app_last_volume", None)
                if previous is not None:
                    if volume_var is not None:
                        volume_var.set(previous)
                    volume_label = getattr(self, "_in_app_volume_label", None)
                    if volume_label is not None:
                        volume_label.set(f"{previous}%")
                self._set_in_app_player_status(
                    self._t("Volume change failed; try again")
                )
                return
        self._in_app_last_volume = volume
        # Keep the slider variable synchronized after every accepted command.
        # Arrow-key changes otherwise read the stale slider value on the next key.
        if volume_var is not None:
            volume_var.set(volume)
        volume_label = getattr(self, "_in_app_volume_label", None)
        if volume_label is not None:
            volume_label.set(f"{volume}%")

    def _apply_vlc_audio_track(
        self,
        player,
        track_id: int,
        *,
        player_attribute: str,
        state_attribute: str,
        refresh,
        error_parent,
    ) -> None:
        """Switch the audio track and verify that VLC applied it.

        VLC applies track changes asynchronously. We issue the switch once to
        let VLC transition without restarting the decoder, then poll
        audio_get_track() to verify success.
        """
        previous = getattr(self, state_attribute, None)
        if isinstance(previous, dict) and previous.get("after") is not None:
            try:
                self.root.after_cancel(previous["after"])
            except tk.TclError:
                pass
        target_id = int(track_id)
        state = {"target": target_id, "after": None}
        setattr(self, state_attribute, state)

        # Update the UI selection immediately so the user gets instant visual confirmation
        refresh(force=False)

        def fail_switch() -> None:
            state["target"] = None
            state["after"] = None
            refresh(force=True)
            self._set_in_app_player_status(
                self._t("Audio track switch failed; VLC rejected the selected track.")
            )
            messagebox.showerror(
                self._t("Audio track unavailable"),
                self._t("VLC could not select this audio track."),
                parent=error_parent,
            )

        # libVLC returns -1 when the selected stream cannot be activated.
        # Do not silently treat that as a pending asynchronous switch.
        try:
            result = player.audio_set_track(target_id)
        except Exception:
            fail_switch()
            return
        if result == -1:
            fail_switch()
            return

        def step(remaining: int) -> None:
            if getattr(self, state_attribute, None) is not state:
                return
            if getattr(self, player_attribute, None) is not player:
                state["target"] = None
                state["after"] = None
                return
            target = state.get("target")
            if target is None:
                return
            active = None
            try:
                active = player.audio_get_track()
            except Exception:
                active = None
            if active == target:
                state["target"] = None
                state["after"] = None
                refresh(force=True)
                return
            is_playing = True
            try:
                is_playing = bool(player.is_playing())
            except Exception:
                pass
            if not is_playing:
                # When player is paused, VLC queues track changes until resumed.
                # Keep the requested track pending; resume retries the switch.
                refresh(force=False)
                if remaining > _AUDIO_SWITCH_MAX_ATTEMPTS - 2:
                    state["after"] = self.root.after(
                        _AUDIO_SWITCH_VERIFY_DELAY_MS,
                        lambda: step(remaining - 1),
                    )
                else:
                    state["after"] = None
                return

            try:
                result = player.audio_set_track(target)
            except Exception:
                fail_switch()
                return
            if result == -1:
                fail_switch()
                return

            try:
                active = player.audio_get_track()
            except Exception:
                active = None
            if active == target:
                state["target"] = None
                state["after"] = None
                refresh(force=True)
                return

            if remaining > 0:
                state["after"] = self.root.after(
                    _AUDIO_SWITCH_VERIFY_DELAY_MS,
                    lambda: step(remaining - 1),
                )
                return
            fail_switch()

        state["after"] = self.root.after(
            _AUDIO_SWITCH_VERIFY_DELAY_MS,
            lambda: step(_AUDIO_SWITCH_MAX_ATTEMPTS),
        )

    def _refresh_in_app_audio_tracks(self, force: bool = False) -> None:
        player = getattr(self, "_in_app_player", None)
        variable = getattr(self, "_in_app_audio_track", None)
        if player is None or variable is None:
            return

        descriptions = player.audio_get_track_description() or []
        track_labels: dict[str, int] = {}
        for track_id, description in descriptions:
            track_id = int(track_id)
            if track_id < 0:
                continue
            if isinstance(description, bytes):
                name = description.decode("utf-8", errors="replace")
            else:
                name = str(description)
            label = name or self._t("Audio track")
            if label in track_labels:
                label = f"{label} ({track_id})"
            track_labels[label] = track_id

        self._in_app_audio_tracks = track_labels
        self._in_app_audio_tracks_loaded = bool(track_labels)
        if not track_labels:
            variable.set("")
            button = getattr(self, "_in_app_audio_button", None)
            if button is not None:
                button.grid_remove()
            return

        switch = getattr(self, "_in_app_audio_switch", None)
        target = switch.get("target") if isinstance(switch, dict) else None
        if target is not None and not force:
            pending_label = next(
                (
                    label
                    for label, track_id in track_labels.items()
                    if track_id == target
                ),
                None,
            )
            if pending_label is not None:
                variable.set(pending_label)
                button = getattr(self, "_in_app_audio_button", None)
                if button is not None and len(track_labels) > 1:
                    short = pending_label
                    if len(short) > 14:
                        short = short[:12] + "…"
                    button.configure(text=f"🎧 {short}")
                    button.grid()
                return

        active_track = player.audio_get_track()
        selected = next(
            (
                label
                for label, track_id in track_labels.items()
                if track_id == active_track
            ),
            next(iter(track_labels)),
        )
        variable.set(selected)

        button = getattr(self, "_in_app_audio_button", None)
        if button is not None:
            if len(track_labels) > 1:
                short = selected
                if len(short) > 14:
                    short = short[:12] + "…"
                button.configure(text=f"🎧 {short}")
                button.grid()
            elif len(track_labels) == 1:
                button.configure(text="🎧 Audio")
                button.grid()
            else:
                button.grid_remove()

    def _refresh_in_app_subtitle_tracks(self) -> None:
        player = getattr(self, "_in_app_player", None)
        variable = getattr(self, "_in_app_subtitle_track", None)
        button = getattr(self, "_in_app_cc_button", None)
        if player is None or variable is None or button is None:
            return

        try:
            descriptions = player.video_get_spu_description() or []
            active_track = player.video_get_spu()
        except Exception:
            # Keep the last known subtitle choices when VLC's native query
            # briefly fails; polling or the next user action can retry.
            self._set_in_app_player_status(
                self._t("Subtitle information temporarily unavailable")
            )
            return

        subtitle_tracks: dict[str, int] = {}
        for track_id, description in descriptions:
            track_id = int(track_id)
            if track_id < 0:
                continue
            if isinstance(description, bytes):
                name = description.decode("utf-8", errors="replace")
            else:
                name = str(description)
            label = name or self._t("Subtitles")
            if label.strip().lower() in {"disable", "off", "none"}:
                continue
            if label in subtitle_tracks:
                label = f"{label} ({track_id})"
            subtitle_tracks[label] = track_id

        self._in_app_subtitle_tracks = subtitle_tracks
        self._in_app_subtitle_tracks_loaded = True
        if not subtitle_tracks:
            variable.set(self._t("Off"))
            button.grid_remove()
            return

        button.grid()
        pending = getattr(self, "_in_app_subtitle_switch", None)
        if isinstance(pending, dict) and pending.get("target") is not None:
            pending_label = next(
                (label for label, track_id in subtitle_tracks.items()
                 if track_id == pending["target"]),
                None,
            )
            if pending_label is not None:
                variable.set(pending_label)
                button.configure(foreground="#FF3333")
                return
        selected = next(
            (
                label
                for label, track_id in subtitle_tracks.items()
                if track_id == active_track
            ),
            self._t("Off"),
        )
        variable.set(selected)
        button.configure(
            foreground="#FF3333" if active_track >= 0 else "#FFFFFF"
        )

    def _choose_in_app_audio_track(self, track_id: int) -> None:
        player = getattr(self, "_in_app_player", None)
        if player is None:
            return
        self._show_in_app_controls()
        self._apply_vlc_audio_track(
            player,
            track_id,
            player_attribute="_in_app_player",
            state_attribute="_in_app_audio_switch",
            refresh=self._refresh_in_app_audio_tracks,
            error_parent=getattr(self, "_in_app_player_window", None),
        )

    def _select_in_app_audio_track(self, _event=None) -> None:
        player = getattr(self, "_in_app_player", None)
        variable = getattr(self, "_in_app_audio_track", None)
        if player is None or variable is None:
            return
        self._show_in_app_controls()
        track_id = (getattr(self, "_in_app_audio_tracks", None) or {}).get(
            variable.get()
        )
        if track_id is None:
            return
        self._choose_in_app_audio_track(track_id)

    def _set_in_app_subtitle_track(self, _event=None) -> None:
        """Apply the track selected in the subtitle menu and verify VLC's state."""
        variable = getattr(self, "_in_app_subtitle_track", None)
        if variable is None:
            return
        if variable.get() == self._t("Off"):
            self._disable_in_app_subtitles()
            return
        track_id = (getattr(self, "_in_app_subtitle_tracks", None) or {}).get(
            variable.get()
        )
        if track_id is not None:
            self._choose_in_app_subtitle_track(track_id, variable.get())

    def _choose_in_app_subtitle_track(self, track_id: int, label: str | None = None) -> None:
        player = getattr(self, "_in_app_player", None)
        variable = getattr(self, "_in_app_subtitle_track", None)
        if player is None or variable is None:
            return
        self._show_in_app_controls()
        target_id = int(track_id)
        if label is None:
            label = next(
                (name for name, value in (getattr(self, "_in_app_subtitle_tracks", {}) or {}).items()
                 if value == target_id),
                variable.get(),
            )
        # Prefer the player window; it owns this callback and exists in tests too.
        scheduler = getattr(self, "_in_app_player_window", None)
        if scheduler is None:
            scheduler = getattr(self, "root", None)
        previous = getattr(self, "_in_app_subtitle_switch", None)
        if isinstance(previous, dict) and previous.get("after") is not None:
            cancel = getattr(scheduler, "after_cancel", None)
            if callable(cancel):
                try:
                    cancel(previous["after"])
                except (tk.TclError, RuntimeError):
                    pass
        state = {"target": target_id, "label": label, "after": None}
        self._in_app_subtitle_switch = state
        # Show requested track immediately; VLC can report the old active id
        # while libVLC is still switching the subtitle stream.
        variable.set(label)
        button = getattr(self, "_in_app_cc_button", None)
        if button is not None:
            button.configure(foreground="#FF3333")
        try:
            result = player.video_set_spu(target_id)
        except Exception:
            self._fail_in_app_subtitle_switch(
                player, state, self._t("Subtitle selection failed; try again")
            )
            return
        if result == -1:
            self._fail_in_app_subtitle_switch(player, state)
            return

        def verify(remaining: int) -> None:
            if getattr(self, "_in_app_subtitle_switch", None) is not state:
                return
            if getattr(self, "_in_app_player", None) is not player:
                state["target"] = None
                state["after"] = None
                return
            try:
                active = player.video_get_spu()
            except Exception:
                active = None
            if active == target_id:
                state["target"] = None
                state["after"] = None
                self._refresh_in_app_subtitle_tracks()
                return
            if remaining <= 0:
                self._fail_in_app_subtitle_switch(player, state)
                return
            # VLC can defer track changes while paused; retry and verify.
            try:
                result = player.video_set_spu(target_id)
            except Exception:
                result = -1
            if result == -1:
                self._fail_in_app_subtitle_switch(player, state)
                return
            schedule = getattr(scheduler, "after", None)
            if not callable(schedule):
                self._fail_in_app_subtitle_switch(player, state)
                return
            state["after"] = schedule(250, lambda: verify(remaining - 1))

        schedule = getattr(scheduler, "after", None)
        if not callable(schedule):
            self._fail_in_app_subtitle_switch(player, state)
            return
        state["after"] = schedule(250, lambda: verify(8))

    def _fail_in_app_subtitle_switch(
        self, player, state: dict, status_text: str | None = None
    ) -> None:
        if getattr(self, "_in_app_subtitle_switch", None) is not state:
            return
        state["target"] = None
        state["after"] = None
        self._set_in_app_player_status(
            status_text or self._t(
                "Subtitle selection failed; VLC did not activate the selected track."
            )
        )
        self._refresh_in_app_subtitle_tracks()

    def _disable_in_app_subtitles(self) -> None:
        player = getattr(self, "_in_app_player", None)
        variable = getattr(self, "_in_app_subtitle_track", None)
        button = getattr(self, "_in_app_cc_button", None)
        if player is None or variable is None:
            return
        self._show_in_app_controls()
        try:
            # VLC accepts the command before its active-track query catches up.
            # Do not treat the old SPU id as rejection: that made the CC
            # button leave the UI on the previous language after turning off.
            result = player.video_set_spu(-1)
            if result == -1:
                raise RuntimeError("VLC rejected subtitle disable")
        except Exception:
            self._set_in_app_player_status(
                self._t("Subtitle toggle failed; try again")
            )
            return

        variable.set(self._t("Off"))
        if button is not None:
            button.configure(foreground="#FFFFFF")

    def _toggle_in_app_subtitles(self) -> None:
        player = getattr(self, "_in_app_player", None)
        variable = getattr(self, "_in_app_subtitle_track", None)
        tracks = getattr(self, "_in_app_subtitle_tracks", {})
        if player is None or variable is None or not tracks:
            return
        self._show_in_app_controls()
        try:
            active_track = player.video_get_spu()
        except Exception:
            self._set_in_app_player_status(
                self._t("Subtitle information temporarily unavailable")
            )
            return
        if active_track >= 0:
            self._disable_in_app_subtitles()
            return
        selected = variable.get()
        if selected not in tracks:
            selected = next(iter(tracks))
        variable.set(selected)
        # Use the selected label and its mapped stream id directly. Calling
        # the generic menu handler re-reads Tk's variable after the toggle,
        # which can be stale while the popup is closing.
        track_id = tracks.get(selected)
        if track_id is not None:
            self._choose_in_app_subtitle_track(track_id, selected)

    def _finish_in_app_settings_menu(self, menu) -> None:
        """Release and destroy the settings menu only after Tk has unmapped it."""
        if getattr(self, "_in_app_settings_menu", None) is not menu:
            return
        self._in_app_settings_menu = None
        try:
            menu.grab_release()
        except Exception:
            pass
        try:
            menu.destroy()
        except Exception:
            pass
        self._end_in_app_control_interaction()

    def _cleanup_in_app_settings_menu(self) -> None:
        menu = getattr(self, "_in_app_settings_menu", None)
        if menu is not None:
            self._finish_in_app_settings_menu(menu)

    def _show_in_app_audio_menu(self, button=None) -> None:
        if button is None or not getattr(self, "_in_app_player_window", None):
            return
        self._cleanup_in_app_settings_menu()
        self._begin_in_app_control_interaction()
        self._refresh_in_app_audio_tracks(force=True)
        menu = tk.Menu(
            self._in_app_player_window,
            tearoff=False,
            background="#202020",
            foreground="#FFFFFF",
            activebackground="#333333",
            activeforeground="#FFFFFF",
        )
        self._in_app_settings_menu = menu
        audio_tracks = getattr(self, "_in_app_audio_tracks", {})
        if audio_tracks:
            for label, track_id in audio_tracks.items():
                menu.add_radiobutton(
                    label=label,
                    variable=self._in_app_audio_track,
                    value=label,
                    command=lambda bound_id=track_id: self._choose_in_app_audio_track(
                        bound_id
                    ),
                )
        else:
            menu.add_command(
                label=self._t("No audio tracks available"),
                state="disabled",
            )
        menu.bind(
            "<Unmap>",
            lambda _event: self._finish_in_app_settings_menu(menu),
            add="+",
        )
        x = button.winfo_rootx()
        y = button.winfo_rooty() - menu.winfo_reqheight() - 4
        try:
            # tk_popup returns immediately. Keep the menu alive and grabbed
            # until Tk emits Unmap after the user selects an item or dismisses it.
            menu.tk_popup(x, max(0, y))
        except Exception:
            self._finish_in_app_settings_menu(menu)
            raise

    def _show_in_app_settings_menu(self, button=None) -> None:
        if button is None or not getattr(self, "_in_app_player_window", None):
            return
        self._cleanup_in_app_settings_menu()
        self._begin_in_app_control_interaction()
        self._refresh_in_app_audio_tracks(force=True)
        self._refresh_in_app_subtitle_tracks()
        menu = tk.Menu(
            self._in_app_player_window,
            tearoff=False,
            background="#202020",
            foreground="#FFFFFF",
            activebackground="#333333",
            activeforeground="#FFFFFF",
        )
        self._in_app_settings_menu = menu
        speed_menu = tk.Menu(
            menu,
            tearoff=False,
            background="#202020",
            foreground="#FFFFFF",
            activebackground="#333333",
            activeforeground="#FFFFFF",
        )
        for rate in _IN_APP_PLAYBACK_RATES:
            speed_menu.add_radiobutton(
                label=rate,
                variable=self._in_app_playback_rate,
                value=rate,
                command=self._set_in_app_playback_rate,
            )
        menu.add_cascade(
            label=self._t("Playback speed"),
            menu=speed_menu,
        )

        audio_menu = tk.Menu(
            menu,
            tearoff=False,
            background="#202020",
            foreground="#FFFFFF",
            activebackground="#333333",
            activeforeground="#FFFFFF",
        )
        audio_tracks = getattr(self, "_in_app_audio_tracks", {})
        if audio_tracks:
            for label, track_id in audio_tracks.items():
                audio_menu.add_radiobutton(
                    label=label,
                    variable=self._in_app_audio_track,
                    value=label,
                    command=lambda bound_id=track_id: self._choose_in_app_audio_track(
                        bound_id
                    ),
                )
        else:
            audio_menu.add_command(
                label=self._t("No audio tracks available"),
                state="disabled",
            )
        menu.add_cascade(
            label=self._t("Audio track"),
            menu=audio_menu,
        )

        subtitle_menu = tk.Menu(
            menu,
            tearoff=False,
            background="#202020",
            foreground="#FFFFFF",
            activebackground="#333333",
            activeforeground="#FFFFFF",
        )
        subtitle_menu.add_radiobutton(
            label=self._t("Off"),
            variable=self._in_app_subtitle_track,
            value=self._t("Off"),
            command=self._disable_in_app_subtitles,
        )
        subtitle_tracks = getattr(self, "_in_app_subtitle_tracks", {})
        for label, track_id in subtitle_tracks.items():
            subtitle_menu.add_radiobutton(
                label=label,
                variable=self._in_app_subtitle_track,
                value=label,
                command=lambda bound_id=track_id, bound_label=label:
                    self._choose_in_app_subtitle_track(bound_id, bound_label),
            )
        menu.add_cascade(
            label=self._t("Subtitles"),
            menu=subtitle_menu,
        )

        menu.bind(
            "<Unmap>",
            lambda _event: self._finish_in_app_settings_menu(menu),
            add="+",
        )
        try:
            # Do not destroy the menu when tk_popup returns: the popup is
            # still waiting for the user's selection in Tk's event loop.
            menu.tk_popup(
                button.winfo_rootx(),
                max(0, button.winfo_rooty() - menu.winfo_reqheight()),
            )
        except Exception:
            self._finish_in_app_settings_menu(menu)
            raise

    def _toggle_in_app_fullscreen(self, _event=None) -> str:
        window = getattr(self, "_in_app_player_window", None)
        if window is None:
            return "break"
        if getattr(self, "_in_app_fullscreen", False):
            self._exit_in_app_fullscreen()
            return "break"

        try:
            window.attributes("-fullscreen", True)
        except Exception:
            self._set_in_app_player_status(
                self._t("Could not enter full screen; try again")
            )
            return "break"

        self._in_app_fullscreen = True
        try:
            window.lift()
            self._in_app_fullscreen_button.configure(text="⛶")
            self._show_in_app_controls()
            window.after(150, self._refresh_in_app_video_target)
        except Exception:
            # The fullscreen state was accepted by Tk; a delayed refresh or
            # overlay update must not make the keyboard callback fail.
            pass
        return "break"

    def _exit_in_app_fullscreen(self, _event=None) -> str:
        if not getattr(self, "_in_app_fullscreen", False):
            return "break"
        window = getattr(self, "_in_app_player_window", None)
        if window is not None:
            try:
                window.attributes("-fullscreen", False)
            except Exception:
                self._set_in_app_player_status(
                    self._t("Could not exit full screen; try again")
                )
                return "break"

        self._in_app_fullscreen = False
        try:
            if window is not None:
                window.after(150, self._refresh_in_app_video_target)
                self._show_in_app_controls()
            button = getattr(self, "_in_app_fullscreen_button", None)
            if button is not None:
                button.configure(text="⛶")
        except Exception:
            # The window is already back in windowed mode.
            pass
        return "break"

    def _refresh_in_app_video_target(self) -> None:
        window = getattr(self, "_in_app_player_window", None)
        surface = getattr(self, "_in_app_video_surface", None)
        player = getattr(self, "_in_app_player", None)
        if window is None or surface is None or player is None:
            return
        try:
            if not window.winfo_exists() or not surface.winfo_exists():
                return
        except tk.TclError:
            return
        window.update_idletasks()
        self._set_in_app_video_target(surface)
        self._raise_in_app_controls_overlay()

    def _show_in_app_player_help(self) -> None:
        messagebox.showinfo(
            self._t("Media player help"),
            self._t(
                "Playback opens in a separate Smart VLC window, so the downloader "
                "preview remains available. Use Full screen or F11 to expand the "
                "player without changing the main app window. Press Escape or F11 "
                "to return to windowed playback. Use the timeline to seek, and "
                "the controls to pause, stop, or change volume. Select playback "
                "speed, audio tracks, and subtitles from Settings. Close player "
                "to stop playback and close the player window."
            ),
            parent=self.root,
        )

    def _stop_in_app_player(self) -> None:
        # Stop the periodic UI poll as well; a stopped player must not keep
        # scheduling callbacks until the window is closed.
        after_id = getattr(self, "_in_app_playback_after", None)
        if after_id is not None:
            try:
                self.root.after_cancel(after_id)
            except tk.TclError:
                pass
        self._in_app_playback_after = None

        # Stop is different from Pause: discard a queued audio-track change so
        # it cannot be replayed unexpectedly by the next Play action.
        switch = getattr(self, "_in_app_audio_switch", None)
        if isinstance(switch, dict):
            switch_after = switch.get("after")
            if switch_after is not None:
                try:
                    self.root.after_cancel(switch_after)
                except tk.TclError:
                    pass
        self._in_app_audio_switch = None

        player = getattr(self, "_in_app_player", None)
        if player is not None:
            # Restore the selector to VLC's actual active track. A transient
            # track-query error must not prevent the Stop command itself.
            try:
                self._refresh_in_app_audio_tracks(force=True)
            except Exception:
                pass
            try:
                player.stop()
            except Exception:
                # Native VLC can raise while transitioning. Keep the controls
                # honest and resume polling so the user can retry Stop.
                self._in_app_playback_after = self.root.after(
                    250, self._poll_in_app_playback
                )
                self._set_in_app_player_status(
                    self._t("Could not stop playback")
                )
                self._show_in_app_controls()
                return
        self._set_in_app_launcher_buttons(False)
        playback_button = getattr(self, "_in_app_playback_button", None)
        if playback_button is not None:
            playback_button.configure(text="▶")
        status = getattr(self, "_in_app_player_status", None)
        if status is not None:
            self._set_in_app_player_status(self._t("Playback stopped"))
        self._show_in_app_controls()

    def _close_in_app_player(self) -> None:
        self._cleanup_in_app_settings_menu()
        startup_cancel = getattr(self, "_in_app_start_cancel", None)
        if startup_cancel is not None:
            startup_cancel.set()
        self._in_app_start_cancel = None
        window = getattr(self, "_in_app_player_window", None)
        if window is not None:
            if getattr(self, "_in_app_fullscreen", False):
                self._exit_in_app_fullscreen()
        for attribute in (
            "_in_app_playback_after",
            "_in_app_controls_after",
            "_in_app_controls_fade_after",
            "_in_app_pointer_after",
        ):
            after_id = getattr(self, attribute, None)
            if after_id is not None:
                try:
                    self.root.after_cancel(after_id)
                except tk.TclError:
                    pass
            setattr(self, attribute, None)
        switch = getattr(self, "_in_app_audio_switch", None)
        if isinstance(switch, dict) and switch.get("after") is not None:
            try:
                self.root.after_cancel(switch["after"])
            except tk.TclError:
                pass
        self._in_app_audio_switch = None
        self._resume_save_now()
        player = getattr(self, "_in_app_player", None)
        instance = getattr(self, "_in_app_vlc_instance", None)
        # VLC stop/release are native calls and can block while a decoder,
        # device, or network stream is shutting down. Detach the player from
        # the UI immediately, then release native resources on a daemon thread
        # so closing Smart Player never freezes the Tk event loop.
        self._in_app_player = None
        self._in_app_vlc_instance = None

        def release_native_resources() -> None:
            if player is not None:
                for cleanup in (player.stop, player.release):
                    try:
                        cleanup()
                    except Exception:
                        pass
            if instance is not None:
                try:
                    instance.release()
                except Exception:
                    pass

        if player is not None or instance is not None:
            try:
                threading.Thread(
                    target=release_native_resources,
                    name="smart-vlc-release",
                    daemon=True,
                ).start()
            except RuntimeError:
                # Thread creation can fail during interpreter shutdown; make
                # one best-effort synchronous cleanup rather than leak VLC.
                release_native_resources()
        self._in_app_player_window = None
        self._in_app_media_path = None
        self._stop_in_app_watch_server()
        self._set_in_app_launcher_buttons(False)
        controls_window = getattr(self, "_in_app_controls_overlay_window", None)
        if controls_window is not None:
            try:
                controls_window.destroy()
            except tk.TclError:
                pass
        self._in_app_controls_overlay_window = None
        top_window = getattr(self, "_in_app_top_controls_overlay_window", None)
        if top_window is not None:
            try:
                top_window.destroy()
            except tk.TclError:
                pass
        self._in_app_top_controls_overlay_window = None
        self._in_app_vlc = None
        self._in_app_playback_after = None
        self._in_app_audio_tracks = {}
        self._in_app_audio_tracks_loaded = False
        self._in_app_audio_track = None
        self._in_app_subtitle_tracks = {}
        self._in_app_subtitle_tracks_loaded = False
        self._in_app_subtitle_track = None
        self._in_app_audio_button = None
        self._in_app_cc_button = None
        self._in_app_snapshot_button = None
        self._in_app_ab_loop_button = None
        self._in_app_ab_loop = {"A": None, "B": None}
        self._in_app_fullscreen = False
        self._in_app_playback_button = None
        self._in_app_player_status = None
        self._in_app_player_status_text = None
        self._in_app_fullscreen_button = None
        self._in_app_video_surface = None
        self._in_app_controls_overlay = None
        self._in_app_top_controls_overlay = None
        self._in_app_top_back_button = None
        self._in_app_top_title_label = None
        self._in_app_top_settings_button = None
        self._in_app_settings_button = None
        self._in_app_timeline = None
        self._in_app_controls_visible = False
        self._in_app_volume_var = None
        self._in_app_position_var = None
        self._in_app_seeking = False
        self._in_app_control_interaction = False
        if window is not None:
            window.destroy()

    def open_selected_media_in_system_player(self) -> None:
        path = self._selected_media_path()
        if path is not None:
            self.open_media_in_system_player(path)

    def open_media_in_system_player(self, path: Path) -> None:
        try:
            if sys.platform == "win32":
                vlc = shutil.which("vlc")
                if vlc is None:
                    for candidate in (
                        Path(os.environ.get("ProgramFiles", "C:/Program Files"))
                        / "VideoLAN" / "VLC" / "vlc.exe",
                        Path(os.environ.get("ProgramFiles(x86)", "C:/Program Files (x86)"))
                        / "VideoLAN" / "VLC" / "vlc.exe",
                    ):
                        if candidate.is_file():
                            vlc = str(candidate)
                            break
                if vlc:
                    subprocess.Popen([vlc, str(path)])
                else:
                    os.startfile(path)
            elif sys.platform == "darwin":
                subprocess.Popen(["open", str(path)])
            else:
                opener = shutil.which("xdg-open")
                if opener is None:
                    raise OSError("Could not find a media player or xdg-open.")
                subprocess.Popen([opener, str(path)])
        except OSError as error:
            messagebox.showerror(
                self._t("Could not play media"), str(error), parent=self.root
            )

    def browse_local_media(self) -> None:
        path = self._choose_local_media()
        if path is None:
            return
        self._local_media_path = path
        self._show_local_media_details(path)

    def _choose_local_media(self) -> Path | None:
        media_types = " ".join(f"*{suffix}" for suffix in sorted(PLAYABLE_MEDIA_EXTENSIONS))
        selected = filedialog.askopenfilename(
            parent=self.root,
            title=self._t("Choose an existing audio or video file"),
            filetypes=(
                (self._t("Audio and video files"), media_types),
                (self._t("All files"), "*.*"),
            ),
        )
        if not selected:
            return None
        path = Path(selected).expanduser()
        if not path.is_file() or path.suffix.lower() not in PLAYABLE_MEDIA_EXTENSIONS:
            messagebox.showerror(
                self._t("Unsupported media"),
                self._t("Choose an existing supported audio or video file."),
                parent=self.root,
            )
            return None
        return path

    def _show_local_media_details(self, path: Path) -> None:
        self.inspector_status.set(self._t("Local file"))
        self._refresh_preview_video_choices()
        media_kind = (
            "VIDEO"
            if path.suffix.lower() in VIDEO_MEDIA_EXTENSIONS
            else "AUDIO"
        )
        try:
            size_mb = path.stat().st_size / (1024 * 1024)
        except OSError as error:
            self._clear_thumbnail(f"Preview unavailable:\n{error}")
            return
        self.current_thumbnail = None
        if media_kind == "VIDEO":
            self._show_video_preview(path)
        else:
            self._clear_video_preview()
            self.preview_image_label.configure(
                image="",
                text=f"{media_kind}\n{path.suffix.lstrip('.').upper()}",
            )
        self.preview_details.configure(
            text=f"{path.name}\n{self._t('Existing local file')}\n{size_mb:.1f} MB"
        )

    def _select_image_gallery_mode(self) -> None:
        self.mode.set("Image gallery")
        self.url_entry.focus_set()
        self.progress_summary.set(
            "Paste a public webpage link, then click Add download to find its images."
        )

    def _open_clicked_row_action(self, event) -> None:
        row_id = self.jobs.identify_row(event.y)
        if not row_id:
            return
        self.jobs.selection_set(row_id)
        if self.jobs.identify_column(event.x) == "#4":
            if not self._integrity_guard(row_id):
                return
            location = self.jobs.set(row_id, "location").strip()
            if location and not location.startswith(
                ("Amazon S3 /", "Google Drive /", "Dropbox /")
            ):
                self._open_path(Path(location))
            else:
                self.open_selected_location()
            return
        path = self._selected_output_path()
        if (
            self.jobs.set(row_id, "status") == "Complete"
            and path is not None
            and path.suffix.lower() in PLAYABLE_MEDIA_EXTENSIONS
        ):
            self.play_selected_media()

    def _show_selected_thumbnail(self, _event=None) -> None:
        selected = self.jobs.selection()
        self._local_media_path = None
        self._clear_video_preview()
        if not selected:
            self._refresh_preview_video_choices()
            self.inspector_status.set(self._t("No item selected"))
            self._clear_thumbnail(
                "Select a video task or choose Browse local media to preview a video."
            )
            return
        job_id = selected[0]
        path = self._selected_output_path()
        if path is None:
            path = self._download_paths.get(job_id)
        values = self.jobs.item(job_id, "values")
        status = values[0] if values else "Unknown"
        progress = values[1] if len(values) > 1 else "—"
        self.inspector_status.set(status)
        video_paths = self._refresh_preview_video_choices()
        if path is None or not path.is_file():
            completed_videos = [
                candidate
                for candidate in video_paths
                if candidate.suffix.lower() in VIDEO_MEDIA_EXTENSIONS
            ]
            if completed_videos:
                path = completed_videos[0]
            elif video_paths:
                candidate = video_paths[0]
                label = next(
                    (
                        label for label, choice_path
                        in self._preview_video_choices.items()
                        if choice_path == candidate
                    ),
                    "",
                )
                self.preview_video_choice.set(label)
                self.preview_image_label.configure(
                    image="",
                    text=(
                        f"{status}\n"
                        f"{candidate.name}\n"
                        f"{self._t('Video is still downloading')}"
                    ),
                )
                self.preview_details.configure(text=str(candidate))
                return
        if path is None or not path.is_file():
            self._clear_thumbnail(f"{status}\n{progress}\nFile is not available locally.")
            return
        if path.suffix.lower() not in {
            ".avif", ".gif", ".jpeg", ".jpg", ".png", ".webp",
        }:
            media_kind = (
                "VIDEO"
                if path.suffix.lower() in VIDEO_MEDIA_EXTENSIONS
                else "AUDIO"
                if path.suffix.lower() in AUDIO_MEDIA_EXTENSIONS
                else "FILE"
            )
            self.current_thumbnail = None
            if media_kind == "VIDEO":
                self._show_video_preview(path)
            else:
                self.preview_image_label.configure(
                    image="",
                    text=f"{media_kind}\n{path.suffix.lstrip('.').upper()}",
                )
            try:
                size_mb = path.stat().st_size / (1024 * 1024)
            except OSError as error:
                self._clear_thumbnail(f"Preview unavailable:\n{error}")
                return
            self.preview_details.configure(
                text=f"{path.name}\n{status} · {progress}\n{size_mb:.1f} MB"
            )
            return
        try:
            from PIL import Image, ImageTk

            try:
                with Image.open(path) as image:
                    image.thumbnail(self._preview_thumbnail_target_size(), Image.Resampling.LANCZOS)
                    thumbnail = image.copy()
            except Image.DecompressionBombError as error:
                raise ValueError(
                    "Image dimensions exceed the safe preview limit."
                ) from error
            photo = ImageTk.PhotoImage(thumbnail, master=self.root)
        except (OSError, ValueError, RuntimeError, tk.TclError) as error:
            self._clear_thumbnail(f"Preview unavailable:\n{error}")
            return
        self.current_thumbnail = photo
        self.preview_image_label.configure(image=photo, text="")
        try:
            size_mb = path.stat().st_size / (1024 * 1024)
        except OSError as error:
            self._clear_thumbnail(f"Preview unavailable:\n{error}")
            return
        self.preview_details.configure(
            text=f"{path.name}\n{status} · {progress}\n{size_mb:.1f} MB"
        )

    def _clear_thumbnail(self, message: str) -> None:
        self._clear_video_preview()
        self.current_thumbnail = None
        self.preview_image_label.configure(image="", text=message)
        self.preview_details.configure(text="")

    def _resize_selected_image(self, path: Path) -> None:
        dialog = tk.Toplevel(self.root)
        dialog.title("Resize image")
        dialog.transient(self.root)
        width = tk.StringVar(value="1920")
        height = tk.StringVar(value="1080")
        ttk.Label(dialog, text="Maximum width").grid(row=0, column=0, padx=12, pady=8, sticky="w")
        ttk.Entry(dialog, textvariable=width, width=12).grid(row=0, column=1, padx=12, pady=8)
        ttk.Label(dialog, text="Maximum height").grid(row=1, column=0, padx=12, pady=8, sticky="w")
        ttk.Entry(dialog, textvariable=height, width=12).grid(row=1, column=1, padx=12, pady=8)

        def resize() -> None:
            try:
                max_width, max_height = int(width.get()), int(height.get())
            except ValueError:
                messagebox.showerror("Invalid size", "Enter whole-number width and height values.", parent=dialog)
                return
            self._process_image(
                lambda: resize_image(path, max_width, max_height),
                "Resize image",
            )
            dialog.destroy()

        ttk.Button(dialog, text="Resize", command=resize, style="Accent.TButton").grid(
            row=2, column=0, columnspan=2, padx=12, pady=12, sticky="e"
        )
        dialog.grab_set()

    def _process_image(self, operation, description: str) -> None:
        future = self.executor.submit(operation)

        def check_result() -> None:
            if not future.done():
                self.root.after(100, check_result)
                return
            try:
                result = future.result()
            except (OSError, ValueError, RuntimeError, KeyError) as error:
                messagebox.showerror(f"{description} failed", str(error))
                return
            messagebox.showinfo(description, f"Saved image:\n{result}")

        self.root.after(100, check_result)
