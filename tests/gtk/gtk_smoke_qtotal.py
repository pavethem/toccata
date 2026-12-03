"""GTK smoke test of the queue's total ("9 Tracks (15:00)") next to its title, like
Cantata's: after loading, after adding, grouped, after Clear (empty), and that the
label is drawn (on screen, not clipped). Exit code 1 on a failed check.

Based on gtk_smoke.py: drives the real window against an in-process mock MPD and
prints what happened, plus screenshots (dialogs do not render in them).

Not part of `unittest discover` (needs a display). Run headless with:

    gtk4-broadwayd :7 &
    GDK_BACKEND=broadway BROADWAY_DISPLAY=:7 python3 tests/gtk/gtk_smoke.py

Uses a temporary config dir and its own application id, so it neither touches
your settings nor talks to a running toccata."""
import argparse
import os
import sys

import tempfile

PROJECT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_TMP = tempfile.mkdtemp(prefix="toccata-smoke-")
OUT = os.path.join(_TMP, "shots")
os.makedirs(OUT, exist_ok=True)
os.environ["XDG_CONFIG_HOME"] = os.path.join(_TMP, "cfg")
sys.path.insert(0, PROJECT)

from tests import search_mock  # noqa: E402
from tests.lazy_mock import render  # noqa: E402


class H(search_mock.Handler):
    def respond(self, a):
        cmd, rest = a[0], a[1:]
        if cmd == "idle":
            return ""  # never answer: nothing happens on the mock
        if cmd == "noidle":
            return "OK\n"
        if cmd in ("currentsong", "replay_gain_status", "outputs", "clear", "play"):
            if cmd == "clear":
                search_mock.Handler.queue[:] = []
            return "OK\n"
        if cmd == "playlistinfo":
            by = {s["file"]: s for s in self.db}
            return "".join(render(dict(by.get(u, {"file": u}), Id=str(i + 1), Pos=str(i)))
                           for i, u in enumerate(search_mock.Handler.queue)) + "OK\n"
        if cmd == "add":
            search_mock.Handler.queue.append(rest[0])
            return "OK\n"
        if cmd == "list" and rest and rest[0].lower() == "albumartist" and len(rest) == 1:
            vals = sorted({s.get("AlbumArtist") or s.get("Artist") for s in self.db})
            return "".join(f"AlbumArtist: {v}\n" for v in vals) + "OK\n"
        if cmd == "find" and rest and rest[0].lower() == "albumartist":
            songs = [s for s in self.db if (s.get("AlbumArtist") or s.get("Artist")) == rest[1]]
            if len(rest) >= 4 and rest[2] == "window":
                lo, hi = rest[3].split(":")
                songs = songs[int(lo):int(hi)]
            return "".join(render(s) for s in songs) + "OK\n"
        return super().respond(a)


def main():
    search_mock.start()
    search_mock.Handler.queue[:] = ["rock/a1.flac", "rock/a2.flac", "jazz/b1.flac"] + \
        [f"many/{i:03d}.flac" for i in range(5)] + ["rock/a1.flac"]
    srv = search_mock.Server(("127.0.0.1", 0), H)
    import threading
    threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
    port = srv.server_address[1]

    import gi
    gi.require_version("Gtk", "4.0")
    gi.require_version("Adw", "1")
    from gi.repository import GLib, Gtk
    from toccata import app as appmod
    appmod.APP_ID = "io.github.toccata.smoke"
    args = argparse.Namespace(host="127.0.0.1", port=port, password=None, music_dir=None,
                              no_covers=True, no_highlight=False)
    application = appmod.App(args)
    failed = []

    def check(name, ok, *info):
        print("OK  " if ok else "FAIL", name, *info, flush=True)
        if not ok:
            failed.append(name)

    def shot(win, name):
        paintable = Gtk.WidgetPaintable.new(win)
        snap = Gtk.Snapshot()
        paintable.snapshot(snap, win.get_width(), win.get_height())
        node = snap.to_node()
        if node is not None:
            win.get_native().get_renderer().render_texture(node, None).save_to_png(f"{OUT}/{name}.png")

    def steps():
        win = application.props.active_window
        yield 1500
        label = win.queue_info
        check("loaded", label.get_text() == "9 Tracks (15:00)", repr(label.get_text()))
        ok, b = label.compute_bounds(win)
        # not ellipsized: the whole text fits (default window, 960x600 logical)
        layout = label.get_layout()
        check("not ellipsized", not layout.is_ellipsized(), layout.get_pixel_size())
        check("drawn inside the window", ok and label.get_mapped() and b.get_width() > 40
              and b.get_x() + b.get_width() <= win.get_width() and b.get_y() + b.get_height() <= win.get_height(),
              ok and (b.get_x(), b.get_y(), b.get_width(), b.get_height()), (win.get_width(), win.get_height()))
        shot(win, "qtotal-loaded")
        search_mock.Handler.queue.append("jazz/b1.flac")
        win.refresh_queue()
        yield 300
        check("after adding", label.get_text() == "10 Tracks (16:40)", repr(label.get_text()))
        if not win.settings.queue_grouped:
            win.activate_action("win.queue-grouped", None)
        yield 500
        check("grouped: same total", label.get_text() == "10 Tracks (16:40)", repr(label.get_text()))
        shot(win, "qtotal-grouped")
        win.change_queue(win.client.clear)
        win.refresh_queue()  # (the mock sends no idle events)
        yield 600
        check("cleared: empty", label.get_text() == "", repr(label.get_text()))
        print("screenshots in", OUT)
        application.quit()
        if failed:
            sys.stdout.flush()
            os._exit(1)

    gen = None

    def tick():
        nonlocal gen
        try:
            delay = next(gen)
        except StopIteration:
            return False
        except Exception:
            import traceback
            traceback.print_exc()
            failed.append("exception")
            application.quit()
            sys.stdout.flush()
            os._exit(1)
        GLib.timeout_add(delay, tick)
        return False

    def on_activate(_app):
        nonlocal gen
        if gen is None:
            gen = steps()
            GLib.timeout_add(10, tick)
    application.connect("activate", on_activate)
    application.run([sys.argv[0]])


if __name__ == "__main__":
    main()
