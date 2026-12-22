"""The dashboard Smart VLC Player card: drawn icons, glow card, and the widgets that replace
the old text buttons. Widget tests need a display and skip themselves without one."""
import gc
import sys
import unittest
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

import preview_skin

ICONS = ("play", "pause", "volume", "mute", "gear", "fullscreen", "film", "chevron_down", "chevron_up")


def _tk():
    try:
        import tkinter as tk
        if not hasattr(tk.Label, "configure"):      # a stub tkinter (headless test runs)
            raise unittest.SkipTest("tkinter is stubbed")
        root = tk.Tk()
        root.withdraw()
        return tk, root
    except Exception as error:  # no tkinter / no display
        raise unittest.SkipTest(f"Tk display unavailable: {error}")


class DrawingTests(unittest.TestCase):
    def test_every_icon_is_drawn_and_icons_differ(self):
        masks = {}
        for name in ICONS:
            mask = preview_skin._glyph(name, 24)
            self.assertEqual(mask.size, (24, 24))
            self.assertGreater(mask.getbbox() is not None and sum(mask.histogram()[128:]), 20, name)
            masks[name] = mask.tobytes()
        self.assertEqual(len(set(masks.values())), len(ICONS), "two icons look identical")

    def test_big_pictures_have_the_asked_size_and_are_not_blank(self):
        palette = preview_skin.make_palette()
        self.assertEqual(preview_skin.render_round_button("play", 28, palette, False).size[0], 28 + 2 * 6)
        self.assertEqual(preview_skin.render_logo(28, palette).size, (28, 28))
        art = preview_skin.render_illustration(180, 120, palette)
        self.assertEqual(art.size, (180, 120))
        self.assertIsNotNone(art.getchannel("A").getbbox())
        card = preview_skin.render_card(300, 200, palette, "#ffffff", 12, 16)
        self.assertEqual(card.size, (300, 200))
        self.assertEqual(card.getpixel((0, 0)), (255, 255, 255))       # outside corner = page colour
        self.assertEqual(card.getpixel((150, 100))[:3], preview_skin._rgb(palette["fill"]))
        self.assertEqual(preview_skin.render_pill(90, 24, palette["pill"], palette["pill_border"], "#0a1731").size, (90, 24))

    def test_high_contrast_palette_has_no_glow_and_same_keys(self):
        normal, contrast = preview_skin.make_palette(False), preview_skin.make_palette(True)
        self.assertEqual(set(normal), set(contrast))
        self.assertEqual(contrast["glow_alpha"], "0")
        self.assertEqual(contrast["fill"], "#000000")


class WidgetTests(unittest.TestCase):
    def setUp(self):
        self.tk, self.root = _tk()
        self.addCleanup(self.root.destroy)
        self.art = preview_skin.Art(self.root)

    def test_card_accepts_named_system_colours(self):
        # Windows reports theme colours as names such as "SystemButtonFace".
        card = preview_skin.GlowCard(self.root, self.art, "#ffffff")
        card.restyle("white")
        self.assertEqual(card.outer, "#ffffff")
        card.restyle("not-a-colour")
        self.assertEqual(card.outer, "#ffffff")

    def test_play_button_understands_the_old_text_values(self):
        button = preview_skin.IconButton(self.root, self.art, "play", 26, round_button=True)
        for text, kind in (("Pause", "pause"), ("Play", "play"), ("Ⅱ", "pause"), ("▶", "play"), ("Resume?", "play")):
            button.configure(text=text)
            self.assertEqual(button.kind, kind, text)
        self.assertTrue(str(button.cget("image")))

    def test_icon_button_click_disabled_and_keyboard(self):
        calls = []
        button = preview_skin.IconButton(self.root, self.art, "gear", 20, command=lambda: calls.append(1))
        button.invoke()
        button.configure(state="disabled")
        button.invoke()
        self.assertEqual(calls, [1])
        self.assertEqual(button.cget("state"), "disabled")
        button.configure(state="normal")
        button.invoke()
        self.assertEqual(calls, [1, 1])

    def test_pill_text_follows_configure_and_variable(self):
        pill = preview_skin.Pill(self.root, self.art, text="80%")
        pill.configure(text="55%")
        self.assertEqual(pill.cget("text"), "55%")
        var = self.tk.StringVar(value="No item selected")
        bound = preview_skin.Pill(self.root, self.art, textvariable=var, dot=True, max_text=10)
        var.set("Downloading now, please wait")
        self.assertEqual(bound.cget("text"), "Downloading now, please wait")   # full text kept, drawn shortened

    def test_slider_drag_wheel_and_limits(self):
        var = self.tk.IntVar(value=80)
        seen = []
        slider = preview_skin.GlowSlider(self.root, self.art, var, command=seen.append)
        slider.place(x=0, y=0, width=200, height=26)
        self.root.update_idletasks()
        self.root.deiconify()
        self.root.update()
        slider._step(5)
        self.assertEqual((var.get(), seen[-1]), (85, "85"))
        for _ in range(10):
            slider._step(5)
        self.assertEqual(var.get(), 100)
        for _ in range(30):
            slider._step(-5)
        self.assertEqual(var.get(), 0)
        slider._set_from_x(slider.winfo_width() / 2)
        self.assertIn(var.get(), range(45, 56))

    def test_stage_shows_empty_state_messages_and_thumbnail(self):
        stage = preview_skin.StageView(self.root, self.art)
        stage.place(x=0, y=0, width=320, height=220)
        self.root.deiconify()
        self.root.update()
        self.assertEqual(stage._title.cget("text"), "Select a file to preview")
        self.assertIn("Choose a video", stage._subtitle.cget("text"))
        stage.configure(image="", text="Preview unavailable:\nlibvlc not found")
        self.assertEqual(stage._title.cget("text"), "Preview unavailable:")
        self.assertEqual(stage._subtitle.cget("text"), "libvlc not found")
        stage.configure(wraplength=200)
        photo = self.art.icon("play", 40, "#ffffff")
        stage.configure(image=photo, text="")
        self.assertTrue(stage._picture.winfo_manager())
        self.assertFalse(stage._title.winfo_manager())

    def test_changing_palette_keeps_old_images_alive(self):
        label = self.tk.Label(self.root, image=self.art.icon("film", 20, "#3a9bff"))
        self.art.set_palette(preview_skin.make_palette(True))
        label.configure(background="#000000")           # used to raise: image "pyimageN" doesn't exist
        label.configure(image=self.art.icon("film", 20, "#ffff00"))

    def test_collapsible_toggles_body(self):
        count = self.tk.StringVar(value="0 items")
        section = preview_skin.Collapsible(self.root, self.art, "Available videos", count, "#0a1731")
        section.header.grid(row=0, column=0)
        section.attach_body(1)
        self.root.deiconify()
        self.root.update()
        self.assertFalse(section.body.winfo_ismapped())
        section.toggle()
        self.root.update()
        self.assertTrue(section.expanded and section.body.winfo_ismapped())
        section.toggle(False)
        self.root.update()
        self.assertFalse(section.body.winfo_ismapped())


class WholeAppTests(unittest.TestCase):
    """Build the real window and drive the same calls the player logic makes."""

    def test_preview_card_in_the_real_app(self):
        import os
        import tempfile
        tk, root = _tk()
        root.destroy()
        os.environ["XDG_DATA_HOME"] = tempfile.mkdtemp()
        import app as appmod
        root = tk.Tk()

        def close() -> None:
            try:
                for after_id in root.tk.call("after", "info"):   # stop the app's polling timers
                    root.tk.call("after", "cancel", after_id)
                root.destroy()
            except tk.TclError:
                pass

        self.addCleanup(close)
        window = appmod.DownloaderApp(root)
        root.update()
        # icons, not font symbols
        self.assertEqual(window.preview_player_play_button.kind, "play")
        window.preview_player_play_button.configure(text="Ⅱ")
        self.assertEqual(window.preview_player_play_button.kind, "pause")
        # "Choose another video" sits on the player bar itself and invokes the
        # handler that stops playback and surfaces the video pickers.
        self.assertEqual(window.preview_player_back_button.kind, "back")
        self.assertEqual(window.preview_player_back_button._command, window._choose_another_preview_video)
        # volume logic keeps label, slider variable and speaker icon in step
        window._adjust_video_preview_volume(-30)
        self.assertEqual((window.preview_player_volume.get(), window.preview_player_volume_label.cget("text")), (50, "50%"))
        window._toggle_video_preview_mute()
        self.assertEqual(window.preview_player_volume.get(), 0)
        window._toggle_video_preview_mute()
        self.assertEqual(window.preview_player_volume.get(), 50)
        # time pill follows the two time variables
        window.preview_player_current_time.set("01:05")
        window.preview_player_duration.set("12:30")
        self.assertEqual(window._preview_time_text.get(), "01:05 / 12:30")
        # status pill follows the inspector status
        window.inspector_status.set("Complete")
        self.assertEqual(window._preview_status_pill.cget("text"), "Complete")
        # messages and clearing go through the stage view
        window._clear_thumbnail("File is not available locally.")
        self.assertEqual(window.preview_image_label.cget("text"), "File is not available locally.")
        # the title always fits next to the status pill, even in a narrow panel
        import tkinter.font as tkfont
        window._fit_preview_title()
        root.update()
        room = (window._preview_header.winfo_width() - window._preview_logo.winfo_reqwidth()
                - window._preview_status_pill.winfo_reqwidth() - 24)
        title_font = tkfont.Font(root=root, font=window._preview_title.cget("font"))
        self.assertTrue(title_font.measure("Smart VLC Player") <= room or title_font.actual("size") <= 8,
                        f"title {title_font.measure('Smart VLC Player')}px does not fit in {room}px")
        # several videos open the list automatically
        window.preview_video_count.set("3 items")
        self.assertTrue(window._preview_videos_section.expanded)
        # every theme switch works (used to be able to raise on dropped images)
        for dark, contrast, large in ((True, False, False), (False, True, False), (False, False, True), (False, False, False)):
            window.dark_mode.set(dark)
            window.high_contrast.set(contrast)
            window.large_text.set(large)
            window._apply_theme()
            root.update()
        # controls stay inside the card at a small laptop window size
        root.geometry("1326x688")
        root.update()
        card = window.preview_container
        bottom = window.preview_player_controls.winfo_rooty() + window.preview_player_controls.winfo_height()
        if root.winfo_width() < 1240:
            # This machine's screen is too small for the side-by-side layout (a 1024x768 CI
            # screen clamps the window): the stacked layout must still keep a usable card.
            self.assertGreaterEqual(card.winfo_height(), window._preview_art.px(250))
        else:
            self.assertLessEqual(bottom, card.winfo_rooty() + card.winfo_height())


class DisplayScaleTests(unittest.TestCase):
    """Windows laptops run at 100-150% display scale; the controls must stay inside the card."""

    def test_controls_stay_inside_the_card_at_common_scales_and_sizes(self):
        import os
        import tempfile
        tk, probe = _tk()
        probe.destroy()
        os.environ["XDG_DATA_HOME"] = tempfile.mkdtemp()
        import app as appmod
        for scale in (1.0, 1.25, 1.5):
            for geometry in ("1326x688", "1366x768"):
                root = tk.Tk()
                original_scaling = root.tk.call("tk", "scaling")
                try:
                    root.tk.call("tk", "scaling", scale * 96 / 72)
                    window = appmod.DownloaderApp(root)
                    root.geometry(geometry)
                    root.update()
                    root.update()
                    card, controls = window.preview_container, window.preview_player_controls
                    bottom = controls.winfo_rooty() + controls.winfo_height()
                    limit = card.winfo_rooty() + card.winfo_height()
                    if root.winfo_width() < 1240:      # small screen: stacked layout
                        self.assertGreaterEqual(
                            card.winfo_height(), window._preview_art.px(250),
                            f"scale {scale}, window {geometry}: card collapsed to {card.winfo_height()}px")
                    else:
                        self.assertLessEqual(bottom, limit, f"scale {scale}, window {geometry}: controls {bottom - limit}px outside the card")
                finally:
                    try:
                        root.tk.call("tk", "scaling", original_scaling)
                        for after_id in root.tk.call("after", "info"):
                            root.tk.call("after", "cancel", after_id)
                        root.destroy()
                    except tk.TclError:
                        pass
                    window = card = controls = root = None
                    gc.collect()     # free Tk objects on this thread, not later from a worker thread

    def test_controls_fit_their_bar_on_high_dpi_windows(self):
        import os
        import tempfile
        tk, probe = _tk()
        probe.destroy()
        os.environ["XDG_DATA_HOME"] = tempfile.mkdtemp()
        import app as appmod
        root = tk.Tk()
        original_scaling = root.tk.call("tk", "scaling")
        try:
            root.tk.call("tk", "scaling", 1.5 * 96 / 72)
            window = appmod.DownloaderApp(root)
            window.preview_player_controls.grid()
            root.geometry("1366x768")
            root.update()
            root.update_idletasks()
            controls = window.preview_player_controls
            card = window.preview_container
            widgets = (
                window.preview_player_back_button,
                window.preview_player_play_button,
                window._preview_volume_icon,
                window.preview_player_volume_slider,
                window.preview_player_volume_label,
                window.preview_player_settings_button,
                window.preview_player_fullscreen_button,
            )
            controls_right = controls.winfo_rootx() + controls.winfo_width()
            card_right = card.winfo_rootx() + card.winfo_width()
            content_right = max(widget.winfo_rootx() + widget.winfo_width() for widget in widgets)
            content_bottom = max(widget.winfo_rooty() + widget.winfo_height() for widget in widgets)
            card_bottom = card.winfo_rooty() + card.winfo_height()
            self.assertLessEqual(content_right, controls_right, "a preview control extends beyond its bar")
            self.assertLessEqual(content_right, card_right, "a preview control extends beyond its card")
            self.assertLessEqual(content_bottom, card_bottom, "a preview control extends below its card")
        finally:
            try:
                root.tk.call("tk", "scaling", original_scaling)
                for after_id in root.tk.call("after", "info"):
                    root.tk.call("after", "cancel", after_id)
                root.destroy()
            except tk.TclError:
                pass
            window = controls = card = root = None
            gc.collect()


class VideoStageSizeTests(unittest.TestCase):
    """The card as a whole could already pass its "did not collapse" check (WholeAppTests /
    DisplayScaleTests above) while the video stage *inside* it was still tiny, because the
    stage's own row only reserved 36px - everything else in the card (header, seek bar,
    controls, "Available videos") was free to squeeze it down to almost nothing. These check
    the stage itself, not just the card around it."""

    def test_video_stage_keeps_a_watchable_minimum_height_in_a_narrow_window(self):
        # These check the configured floors directly (grid rowconfigure minsize) rather than the
        # rendered pixel size of a live window: the real end-to-end size also depends on ambient
        # Tk display scaling, which a *different* test elsewhere in this same file (and process)
        # deliberately changes with `tk scaling` and does not always restore, making a raw
        # on-screen pixel assertion order-dependent and flaky. The configured minsize is exactly
        # what this fix changed, and comparing it against what the very same Art instance computes
        # (art.px(...)) is correct regardless of what the ambient scaling happens to be.
        import os
        import tempfile
        tk, probe = _tk()
        probe.destroy()
        os.environ["XDG_DATA_HOME"] = tempfile.mkdtemp()
        import app as appmod
        root = tk.Tk()

        def close() -> None:
            try:
                for after_id in root.tk.call("after", "info"):
                    root.tk.call("after", "cancel", after_id)
                root.destroy()
            except tk.TclError:
                pass

        self.addCleanup(close)
        window = appmod.DownloaderApp(root)
        art = window._preview_art

        # The stage's own row, inside the "Smart VLC Player" card: used to be a 36px floor.
        stage_row = window._preview_body.grid_rowconfigure(1)
        self.assertEqual(stage_row["minsize"], art.px(160))

        # The row (inside the scrollable inspector area) that holds the whole card: used to be 256.
        card_row = window._media_inspector_body.grid_rowconfigure(2)
        self.assertEqual(card_row["minsize"], art.px(340))

        # Force the narrow/stacked layout, where the splitter row holding the whole inspector pane
        # (card + file attributes + buttons) used to be floored at 330px total.
        root.geometry("900x700")
        root.update()
        root.update()
        window._adapt_responsive_layout()
        self.assertTrue(window._main_splitter_stacked, "expected the narrow/stacked layout to engage")
        inspector_row = window._main_splitter.grid_rowconfigure(1)
        self.assertEqual(inspector_row["minsize"], art.px(430))

    def test_thumbnail_target_size_fits_the_actual_stage_not_a_fixed_small_cap(self):
        from app_media import MediaMixin

        class _FakeStageHolder:
            def winfo_exists(self):
                return True

            def winfo_width(self):
                return 900   # a stage with plenty of room - the old caps (260x180 / 200x200)

            def winfo_height(self):               # would have wasted almost all of this.
                return 600

        mixin = MediaMixin.__new__(MediaMixin)
        mixin._preview_stage_holder = _FakeStageHolder()

        width, height = mixin._preview_thumbnail_target_size()

        # Comfortably bigger than the old fixed caps once there is real room for it.
        self.assertGreater(width, 260)
        self.assertGreater(height, 180)
        self.assertEqual((width, height), (888, 588))

    def test_thumbnail_target_size_falls_back_to_a_sane_default_before_layout(self):
        from app_media import MediaMixin

        mixin = MediaMixin.__new__(MediaMixin)
        mixin._preview_stage_holder = None   # not built yet (e.g. a bare mixin in a unit test)

        width, height = mixin._preview_thumbnail_target_size()

        self.assertGreaterEqual(width, 160)
        self.assertGreaterEqual(height, 120)


if __name__ == "__main__":
    unittest.main()
