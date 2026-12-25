"""Favourites: several actions saved as one wedge, like "shrink to 1920 px → JPG → Clean".

Stored in settings as {"id", "name", "category", "steps": [{"action": id, "params": {...}}]}. Each one
becomes an ordinary Action, so jobs, cards, Undo and Recent need to know nothing about them. The steps
in between work in a temporary folder: only the finished file reaches the user's folder.
"""
from __future__ import annotations

import shutil
import tempfile
import uuid
from pathlib import Path

from . import filetypes as ft
from .actions import Action, _all_candidates, _each, images
from .config import settings
from .engine.paths import output_folder, target_path

MAX_STEPS = 5
MAX_FAVOURITES = 8
NAME_LENGTH = 12        # what fits on a wedge
# What can have favourites. The video and audio steps below are ready but not offered yet: they still
# need a run with a real FFmpeg. Adding them here switches them on.
KINDS = [(ft.IMAGE, "Images"), (ft.PDF, "PDFs")]

# One file in, one file out, and nothing that has to be asked per file. PDF passwords are left out on
# purpose: they must never be written to the settings file.
STEPS = {
    ft.IMAGE: ("img-resize", "img-compress", "img-clean", "img-bw", "img-square", "img-rotate", "img-flip",
               "img-png", "img-jpg", "img-webp", "img-gif", "img-tiff", "img-ico", "img-avif", "img-heic",
               "img-bmp"),
    ft.VIDEO: ("vid-compress", "vid-speed", "vid-mute", "vid-level", "vid-rotate", "vid-mp4", "vid-mov",
               "vid-mkv", "vid-webm", "vid-avi", "vid-gif", "vid-mp3", "vid-boomerang", "vid-frame"),
    ft.AUDIO: ("aud-level", "aud-mp3", "aud-m4a", "aud-wav", "aud-flac", "aud-ogg", "aud-opus", "aud-aiff"),
    ft.PDF: ("pdf-compress", "pdf-rotate", "pdf-numbers"),
}
# After these the file is a different kind, so nothing can follow them.
LAST_ONLY = {"vid-gif", "vid-mp3", "vid-boomerang", "vid-frame"}
# action -> (key, lowest, highest, suggested) for the value it needs
VALUES = {"img-resize": ("fit", 16, 20000, 1920), "img-compress": ("ratio", 0.03, 0.95, 0.5),
          "vid-compress": ("ratio", 0.03, 0.95, 0.5), "pdf-compress": ("ratio", 0.03, 0.95, 0.5),
          "vid-speed": ("factor", 0.25, 4.0, 2.0)}


def step_actions(category: str) -> dict[str, Action]:
    """The actions a favourite for this kind of file can use, by id, in the order to offer them."""
    known = {a.id: a for a in _all_candidates(category)}
    return {i: known[i] for i in STEPS.get(category, ()) if i in known}


def step_label(action: Action, params: dict) -> str:
    if "fit" in params:
        return f"{action.label} to {params['fit']} px"
    if "ratio" in params:
        return f"{action.label} to {round(params['ratio'] * 100)}%"
    if "factor" in params:
        return f"{action.label} {params['factor']:g}×"
    return action.label


def clean(entry) -> dict | None:
    """A stored favourite, checked and tidied; None if it can't be used (a hand-edited settings file)."""
    if not isinstance(entry, dict) or entry.get("category") not in dict(KINDS):
        return None
    name = str(entry.get("name") or "").strip()[:NAME_LENGTH].strip()
    raw = entry.get("steps")
    if not name or not isinstance(raw, list) or not 1 <= len(raw) <= MAX_STEPS:
        return None
    steps = []
    for index, step in enumerate(raw):
        action = step.get("action") if isinstance(step, dict) else None
        if action not in STEPS[entry["category"]] or (action in LAST_ONLY and index != len(raw) - 1):
            return None
        params = {}
        if action in VALUES:
            key, low, high, suggested = VALUES[action]
            try:
                value = float((step.get("params") or {}).get(key, suggested))
                value = min(high, max(low, value))          # also turns NaN into a usable number
            except (TypeError, ValueError, AttributeError):
                value = suggested
            params[key] = int(value) if key == "fit" else value
        steps.append({"action": action, "params": params})
    return {"id": str(entry.get("id") or uuid.uuid4().hex[:8]), "name": name,
            "category": entry["category"], "steps": steps}


def saved() -> list[dict]:
    return [f for f in map(clean, settings.get("favourites") or []) if f][:MAX_FAVOURITES]


def save(entry: dict) -> dict:
    """Add a favourite, or replace the one with the same id."""
    tidy = clean(entry)
    if tidy is None:
        raise ValueError("That favourite isn't complete.")
    entries = saved()
    ids = [f["id"] for f in entries]
    if tidy["id"] in ids:
        entries[ids.index(tidy["id"])] = tidy
    elif len(entries) >= MAX_FAVOURITES:
        raise ValueError(f"You can have up to {MAX_FAVOURITES} favourites. Remove one first.")
    else:
        entries.append(tidy)
    settings.set("favourites", entries)
    return tidy


def remove(favourite_id: str) -> None:
    settings.set("favourites", [f for f in saved() if f["id"] != favourite_id])


def describe(entry: dict) -> str:
    known = step_actions(entry["category"])
    return " → ".join(step_label(known[s["action"]], s["params"]) for s in entry["steps"])


# ----------------------------------------------------------------------------- running
def _run_step(action: Action, path: Path, params: dict, progress) -> Path:
    if action.skip_ext and path.suffix.lower() in action.skip_ext:
        return path                                         # already in that format
    if "fit" in params:
        meta = images.info(path)
        longest = max(meta["width"], meta["height"])
        if longest <= params["fit"]:
            return path                                     # small enough: never enlarge
        params = {"scale": params["fit"] / longest}
    return Path(action.run([path], params, progress)[0])


def _run(entry: dict, source: Path) -> list[Path]:
    """The finished file, or nothing when `source` already is what the steps would make."""
    from .engine import ffmpeg_tool as ff

    known = step_actions(entry["category"])
    report = ff.current_progress()
    total = len(entry["steps"])
    with tempfile.TemporaryDirectory(prefix="satsuma-fav-", ignore_cleanup_errors=True) as work:
        current = source
        for index, step in enumerate(entry["steps"]):
            ff.check_cancelled()

            def progress(fraction: float, _message: str, done=index) -> None:
                if report:
                    report((done + fraction) / total)

            folder = Path(work) / str(index)                # own folder: names never clash
            folder.mkdir()
            with output_folder(folder):
                current = _run_step(known[step["action"]], current, step["params"],
                                    progress)
        if current == source:
            return []
        ff.check_cancelled()
        destination = target_path(source, current.suffix, stem=f"{source.stem}-{entry['name']}")
        shutil.move(str(current), str(destination))
    return [destination]


def _runner(entry: dict):
    each = _each(lambda p, _params: _run(entry, p))

    def run(paths, params, progress) -> list[Path]:
        outputs = each(paths, params, progress)
        if not outputs:                     # a few such files in a batch are simply skipped
            raise ValueError(f"Nothing to do: {paths[0].name} is already like that." if len(paths) == 1
                             else "Nothing to do: these files are already like that.")
        return outputs

    return run


def as_action(entry: dict) -> Action:
    known = step_actions(entry["category"])
    return Action(f"fav-{entry['id']}", entry["name"], describe(entry), "convert",
                  _runner(entry),
                  needs_ffmpeg=any(known[s["action"]].needs_ffmpeg for s in entry["steps"]), icon="star")


def actions(category: str) -> list[Action]:
    return [as_action(f) for f in saved() if f["category"] == category]
