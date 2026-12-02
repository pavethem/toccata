"""GTK smoke test: "Show the playing track" right after a touchpad fling on the queue.
The kinetic glide set the scroll value every frame and the centring loop set it back,
so the queue flickered between both and ended where the glide wanted (user report
2026-12-02). Real touchpad input (mutter_input), so: sh tests/gtk/run_headless_mutter.sh
tests/gtk/gtk_smoke_qfling.py; exits 1 on failure."""
import argparse, os, sys, tempfile, threading, time
PROJECT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_TMP = tempfile.mkdtemp(prefix="toccata-smoke-")
os.environ["XDG_CONFIG_HOME"] = os.path.join(_TMP, "cfg")
os.environ["XDG_CACHE_HOME"] = os.path.join(_TMP, "cache")
sys.path.insert(0, PROJECT)
from tests import search_mock
from tests.lazy_mock import render

# 4 albums of 20 tracks, entry 38 playing (the list can scroll past it both ways)
QUEUE = [dict(file=f"q/{a}/{t:02d}.flac", Title=f"Track {t}", Artist=f"Artist {a}", AlbumArtist=f"Artist {a}",
              Album=f"Album {a}", Track=str(t), Time="200") for a in range(4) for t in range(1, 21)]
PLAYING = 38


class H(search_mock.Handler):
    def respond(self, a):
        cmd = a[0]
        if cmd == "idle":
            return ""
        if cmd in ("noidle", "replay_gain_status", "outputs"):
            return "OK\n"
        if cmd == "status":
            return (f"state: play\nsong: {PLAYING - 1}\nsongid: {PLAYING}\nplaylistlength: {len(QUEUE)}\n"
                    "volume: 50\nOK\n")
        if cmd == "currentsong":
            return render(dict(QUEUE[PLAYING - 1], Id=str(PLAYING), Pos=str(PLAYING - 1))) + "OK\n"
        if cmd == "playlistinfo":
            return "".join(render(dict(s, Id=str(p + 1), Pos=str(p))) for p, s in enumerate(QUEUE)) + "OK\n"
        return super().respond(a)


def main():
    search_mock.start()
    srv = search_mock.Server(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
    import gi
    gi.require_version("Gtk", "4.0"); gi.require_version("Adw", "1")
    from gi.repository import GLib, Graphene
    from toccata import app as appmod
    from tests.gtk.mutter_input import Input, start
    appmod.APP_ID = "io.github.toccata.smoke"
    application = appmod.App(argparse.Namespace(host="127.0.0.1", port=srv.server_address[1], password=None,
                                                music_dir=None, no_covers=True, no_highlight=False))
    failures = []

    def check(name, ok, detail):
        print("ok  " if ok else "FAIL", name, detail, flush=True)
        if not ok:
            failures.append(name)

    def steps():
        win = application.props.active_window
        win.fullscreen()  # surface at (0, 0): pointer coordinates are the window's
        yield 1500
        if not win.lookup_action("queue-grouped").get_state().get_boolean():
            win.activate_action("win.queue-grouped", None)
            yield 600
        adj = win.queue_view.get_vadjustment()
        inp = [None]
        t = start(lambda: inp.__setitem__(0, Input()))
        while t.is_alive():
            yield 50
        inp = inp[0]
        ok, p = win.queue_view.compute_point(win, Graphene.Point().init(win.queue_view.get_width() / 2,
                                                                        win.queue_view.get_height() / 2))
        sx, sy = win.get_surface_transform()
        scale = win.get_surface().get_scale()  # input takes the monitor's pixels
        qx, qy = (p.x + sx) * scale, (p.y + sy) * scale
        # where centring puts the list, without a fling
        adj.set_value(0)
        yield 400
        win.activate_action("win.queue-center", None)
        yield 800
        target = adj.get_value()
        check("centring scrolls at all", target > 0, f"scroll {target:.0f} of {adj.get_upper():.0f}")
        values = []  # (fails without _stop_kinetic: the glide wins and the list ends elsewhere)
        adj.connect("value-changed", lambda a: values.append(round(a.get_value())))

        def fling():
            inp.move(qx, qy)
            for _ in range(8):  # finger scroll upwards, then lift: GTK glides on (kinetic)
                inp._session("NotifyPointerAxis", GLib.Variant("(ddu)", (0.0, -40.0, 4)))
                time.sleep(0.008)
            inp._session("NotifyPointerAxis", GLib.Variant("(ddu)", (0.0, 0.0, 4 | 1)))
        for n in range(4):
            adj.set_value(adj.get_upper())
            yield 400
            del values[:]
            t = start(fling)
            while t.is_alive():
                yield 10
            yield 30  # the glide is running
            win.activate_action("win.queue-center", None)
            yield 2500
            check(f"fling {n + 1}: ends on the playing track", abs(adj.get_value() - target) < 1,
                  f"scroll {adj.get_value():.0f}, want {target:.0f}")
            check(f"fling {n + 1}: the fling scrolled", len(values) > 2, f"{len(values)} moves")
        print("FAILED" if failures else "ALL OK", flush=True)
        application.quit()

    gen = None

    def tick():
        try:
            GLib.timeout_add(next(gen), tick)
        except StopIteration:
            pass
        except Exception:
            import traceback
            traceback.print_exc(); failures.append("exception"); application.quit()
        return False

    def act(_a):
        nonlocal gen
        if gen is None:
            gen = steps(); GLib.timeout_add(10, tick)
    application.connect("activate", act)
    application.run([sys.argv[0]])
    sys.stdout.flush()
    os._exit(1 if failures else 0)


main()
