"""1.17: quiet in full-screen apps, Copy on finished cards, favourites."""
from pathlib import Path

import pytest
from PIL import Image

from satsuma import favourites, winutil
from satsuma.actions import actions_for
from satsuma.config import settings

SHARE = {"id": "share", "name": "WhatsApp", "category": "image", "steps": [
    {"action": "img-resize", "params": {"fit": 400}}, {"action": "img-jpg", "params": {}},
    {"action": "img-clean", "params": {}}]}


@pytest.fixture(autouse=True)
def _no_favourites():
    keys = ("favourites", "output_mode", "output_custom", "quiet_fullscreen")
    settings.reset(keys)
    yield
    settings.reset(keys)


# ----------------------------------------------------------------------------- full screen
SCREEN = (0, 0, 1920, 1080)
POPUP, NORMAL = 0x94000000, 0x14CF0000


@pytest.mark.parametrize("window, style, kind, expected", [
    (SCREEN, POPUP, "UnityWndClass", True),                          # a borderless or exclusive game
    (SCREEN, POPUP, "Chrome_WidgetWin_1", True),                     # a video in full screen
    ((-8, -8, 1928, 1088), NORMAL, "Chrome_WidgetWin_1", False),     # maximised, taskbar hidden
    ((0, 0, 1920, 1040), POPUP, "Game", False),                      # the taskbar still shows
    (SCREEN, POPUP, "WorkerW", False),                               # the desktop
    (SCREEN, POPUP, "CabinetWClass", False),                         # Explorer with F11
])
def test_only_real_full_screen_apps_count(window, style, kind, expected):
    assert winutil.covers_screen(window, SCREEN, style, kind) is expected


def _drag(monkeypatch, fullscreen):
    from PySide6.QtCore import QPoint

    from satsuma import detector as module

    asked, armed, where = [], [], [QPoint(0, 0)]
    monkeypatch.setattr(winutil, "fullscreen_app_in_front", lambda: asked.append(1) or fullscreen)
    monkeypatch.setattr(winutil, "key_down", lambda _vk: True)
    monkeypatch.setattr(module.QCursor, "pos", staticmethod(lambda: where[0]))
    d = module.DragDetector()
    d.armed.connect(armed.append)
    d._step()
    where[0] = QPoint(60, 0)
    for _ in range(5):
        d._step()
    return d.state, len(armed), len(asked)


def test_a_drag_in_a_full_screen_app_is_left_alone(qapp, monkeypatch):
    assert _drag(monkeypatch, True) == ("ignored", 0, 1)             # asked once, not every poll
    assert _drag(monkeypatch, False)[:2] == ("armed", 1)
    settings.set("quiet_fullscreen", False)
    assert _drag(monkeypatch, True) == ("armed", 1, 0)


# ----------------------------------------------------------------------------- copy
def test_copy_puts_the_result_on_the_clipboard(qapp, workdir):
    from satsuma.ui.toast import Toasts

    toasts = Toasts()
    for job in (1, 2):
        toasts.started(job, "PNG", "photo.jpg")
        toasts.finished(job, [str(workdir / "photo.jpg")])
    first, second = toasts._card(1), toasts._card(2)
    for card in (first, second):
        card.appear.snap(1.0)
    toasts.grab()
    assert "copy" in [name for _r, name in second.buttons]
    rects = sorted((r for r, _n in second.buttons), key=lambda r: r.left())
    assert all(a.right() < b.left() for a, b in zip(rects, rects[1:]))   # no button touches another
    toasts._copy(first)
    toasts._copy(second)
    urls = qapp.clipboard().mimeData().urls()
    assert [Path(u.toLocalFile()) for u in urls] == [workdir / "photo.jpg"]
    assert second.copied and not first.copied
    toasts.hide()


# ----------------------------------------------------------------------------- favourites
def _run(entry, *paths):
    favourites.save(entry)
    action = next(a for a in actions_for(list(paths)) if a.id == f"fav-{entry['id']}")
    return action.run(list(paths), {}, lambda _f, _m: None)


def test_a_favourite_runs_every_step_and_leaves_only_the_result(workdir):
    before = set(workdir.iterdir())
    outputs = _run(SHARE, workdir / "alpha.png", workdir / "photo.jpg")
    assert [o.name for o in outputs] == ["alpha-WhatsApp.jpg", "photo-WhatsApp.jpg"]
    assert set(workdir.iterdir()) - before == set(outputs)           # nothing in between is left behind
    assert [Image.open(o).size for o in outputs] == [(400, 267), (400, 300)]


def test_a_favourite_follows_the_saving_settings(workdir, tmp_path_factory):
    chosen = tmp_path_factory.mktemp("chosen")
    settings.set("output_custom", str(chosen))
    settings.set("output_mode", "custom")
    outputs = _run(SHARE, workdir / "photo.jpg")
    assert list(chosen.iterdir()) == outputs


def test_steps_with_nothing_to_do_are_skipped(workdir):
    shrink = {"id": "s", "name": "Small", "category": "image", "steps": [
        {"action": "img-resize", "params": {"fit": 5000}}, {"action": "img-jpg", "params": {}}]}
    with pytest.raises(ValueError, match="already like that"):
        _run(shrink, workdir / "photo.jpg")                          # small enough, and a JPG already
    mixed = _run(shrink, workdir / "photo.jpg", workdir / "alpha.png")   # one of each: the batch goes on
    assert [o.name for o in mixed] == ["alpha-Small.jpg"]


def test_a_failing_step_leaves_nothing_behind(workdir):
    (workdir / "broken.png").write_bytes(b"not a picture")
    before = set(workdir.iterdir())
    with pytest.raises(Exception):
        _run(SHARE, workdir / "broken.png")
    assert set(workdir.iterdir()) == before


def test_cancelling_stops_between_steps(workdir):
    from satsuma.engine.ffmpeg_tool import Cancelled, CancelToken, cancel_scope

    token = CancelToken()
    token.cancel()
    with cancel_scope(token), pytest.raises(Cancelled):
        _run(SHARE, workdir / "photo.jpg")


def test_favourites_come_first_and_only_for_their_kind(workdir):
    favourites.save(SHARE)
    assert actions_for([workdir / "photo.jpg"])[0].label == "WhatsApp"
    note = workdir / "note.txt"
    note.write_text("hi")
    assert not [a for a in actions_for([note]) if a.id.startswith("fav-")]
    assert not [a for a in actions_for([workdir / "photo.jpg"], customise=False) if a.id.startswith("fav-")]


@pytest.mark.parametrize("bad", [
    None, 5, {}, {**SHARE, "name": " "}, {**SHARE, "steps": []}, {**SHARE, "steps": SHARE["steps"] * 2},
    {**SHARE, "category": "pdf"}, {**SHARE, "steps": [{"action": "pdf-lock", "params": {"password": "x"}}]},
    {"name": "X", "category": "video", "steps": [{"action": "vid-gif"}, {"action": "vid-mute"}]},
])
def test_a_broken_favourite_is_ignored(bad):
    settings.set("favourites", [bad, SHARE])
    assert [f["name"] for f in favourites.saved()] == ["WhatsApp"]


def test_odd_values_are_brought_into_range():
    entry = favourites.clean({**SHARE, "steps": [{"action": "img-resize", "params": {"fit": "huge"}},
                                                 {"action": "img-compress", "params": {"ratio": 9}}]})
    assert [s["params"] for s in entry["steps"]] == [{"fit": 1920}, {"ratio": 0.95}]


def test_every_step_offered_exists():
    for category, ids in favourites.STEPS.items():
        assert tuple(favourites.step_actions(category)) == ids


def test_only_images_and_pdfs_are_offered_for_now(qapp):
    from satsuma.ui.favourite_dialog import FavouriteDialog

    kind = FavouriteDialog().kind
    assert [kind.itemData(i) for i in range(kind.count())] == ["image", "pdf"]
    assert favourites.clean({"name": "X", "category": "video", "steps": [{"action": "vid-mute"}]}) is None


def test_the_editor_saves_edits_and_explains_problems(qapp, monkeypatch):
    monkeypatch.setattr(favourites, "KINDS", favourites.KINDS + [("video", "Videos")])
    from satsuma.ui.favourite_dialog import FavouriteDialog

    dialog = FavouriteDialog()
    dialog.save()
    assert "name" in dialog.error.text() and not favourites.saved()
    dialog.name.setText("Share")
    dialog.save()
    made = favourites.saved()[0]
    assert favourites.describe(made) == "Resize to 1920 px → JPG → Clean"

    again = FavouriteDialog(entry=made)
    again.kind.setCurrentIndex(again.kind.findData("video"))
    again.steps[0].choice.setCurrentIndex(again.steps[0].choice.findData("vid-gif"))
    again.save()
    assert "last step" in again.error.text()
    again.remove_step(again.steps[1])
    again.save()
    assert [(f["id"], favourites.describe(f)) for f in favourites.saved()] == [(made["id"], "GIF")]


def test_settings_lists_favourites_and_can_remove_them(qapp):
    from satsuma.ui.settings_window import FAVOURITES_PAGE, PAGE_ICONS, PAGES, SettingsWindow

    favourites.save(SHARE)
    window = SettingsWindow()
    assert window.stack.count() == len(PAGES) == len(PAGE_ICONS)
    assert any(w.action.label == "WhatsApp" for w in window.actions_preview.view.wedges)
    window._remove_favourite("share")
    assert not favourites.saved() and window.stack.currentIndex() == FAVOURITES_PAGE
    assert not any(w.action.id.startswith("fav-") for w in window.actions_preview.view.wedges)
    window.close()


def test_a_pdf_favourite_and_locked_pdfs(qapp, workdir):
    from satsuma.engine import pdfs
    from satsuma.engine.images import to_pdf

    report = to_pdf([workdir / "photo.jpg"])
    entry = {"id": "p", "name": "Send", "category": "pdf",
             "steps": [{"action": "pdf-numbers"}, {"action": "pdf-compress"}]}
    out = _run(entry, report)[0]
    assert out.name == "photo-Send.pdf" and pdfs.page_count(out) == 1
    locked = pdfs.lock(report, "secret")
    assert not [a for a in actions_for([locked]) if a.id.startswith("fav-")]
