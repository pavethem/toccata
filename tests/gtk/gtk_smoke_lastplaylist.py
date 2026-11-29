"""GTK smoke test: the Playlists view shows the playlist of the last run again, centred.
Argument --start-in-playlists: the app starts with that view open."""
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
START_IN_PLAYLISTS = "--start-in-playlists" in sys.argv  # the view is open from the start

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
    import json
    cfg = os.path.join(os.environ["XDG_CONFIG_HOME"], "toccata")
    os.makedirs(cfg, exist_ok=True)
    with open(os.path.join(cfg, "settings.json"), "w") as f:
        json.dump({"last_playlist": "List 30", "view": "playlists" if START_IN_PLAYLISTS else "library"}, f)  # left by the previous run
    search_mock.start()  # resets the shared state on search_mock.Handler
    search_mock.Handler.playlists.update({"Evening": ["jazz/b1.flac"], "Mix": ["rock/a1.flac"],
                                          "Party": ["many/001.flac"]})
    for i in range(60):  # enough to scroll: "List 30" is in the middle
        search_mock.Handler.playlists[f"List {i:02d}"] = ["jazz/b1.flac"]
    search_mock.Handler.queue[:] = ["rock/a2.flac"]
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
    report = []

    def steps():
        win = application.props.active_window
        yield 1500
        win.views.set_visible_child_name("playlists")
        yield 800
        def current():
            item = win.pl_sel.get_selected_item()
            return item.get_string() if item else None
        def middle():
            """The playlist drawn in the middle of the list, and how far (px) its row's
            centre is from the view's centre."""
            v = win.pl_view
            w = v.pick(v.get_width() / 2, v.get_height() / 2, 0)
            while w is not None and not isinstance(w, Gtk.Label):
                w = w.get_first_child()
            if w is None:
                return None, None
            ok, b = w.compute_bounds(v)
            return w.get_text(), round(b.get_y() + b.get_height() / 2 - v.get_height() / 2)
        names = [win.pl_names.get_string(i) for i in range(win.pl_names.get_n_items())]
        adj = win.pl_view.get_vadjustment()
        report.append(("on start", current(), "shown", win._pl_name, "expect List 30"))
        report.append(("centred on start", *middle(), "scroll", round(adj.get_value()), "of", round(adj.get_upper()),
                       "expect List 30, |offset| < row height"))
        win.pl_sel.set_selected(names.index("List 45"))
        yield 1600  # settings are written 1 s after the change
        with open(os.path.join(cfg, "settings.json")) as f:
            report.append(("after picking List 45, saved", json.load(f).get("last_playlist"), "expect List 45"))
        win.pl_view.scroll_to(0, Gtk.ListScrollFlags.NONE, None)  # scrolled away
        yield 300
        win.reset_playlists()  # like a reconnect, list visible
        win.refresh_playlists()
        yield 400
        report.append(("after reconnect", current(), "expect List 45"))
        report.append(("centred after reconnect", *middle(), "expect List 45"))
        win.pl_view.scroll_to(0, Gtk.ListScrollFlags.NONE, None)
        yield 300
        win.refresh_playlists()  # a playlist changed elsewhere: the list stays put
        yield 400
        report.append(("plain refresh keeps scroll", round(adj.get_value()), "expect 0"))
        for line in report: print(*line, sep=" | ")
        application.quit()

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
            application.quit()
            return False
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
