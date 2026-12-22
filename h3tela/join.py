"""Joining clips into one film.

The pictures of equal clips are copied without loss, otherwise all go through one encoder at 24 fps, frame by frame. The
sound is always built separately with exactly 2000 samples per frame, so that it cannot drift however many clips there are:
copied AAC would bring the encoder's lead-in and padding of every clip along, about 30 ms each.
"""
from __future__ import annotations

import math
import os
import re
import time
from pathlib import Path
from typing import Any, BinaryIO, Callable

from . import ff, video
from .errors import ApiError, Cancelled
from .store import ensure_space, retry

FPS = 24
RATE = 48000
PER_FRAME = RATE // FPS                        # samples of one frame
SAMPLE = 4                                     # bytes: 16 bit, two channels
STALL_S = 180.0                                # a step is ended after this long without progress
_SAME = ("codec_name", "profile", "width", "height", "pix_fmt", "sample_aspect_ratio", "avg_frame_rate", "time_base",
         "color_space", "color_range", "color_transfer", "color_primaries", "extradata_hash")
_SAME_SOUND = ("codec_name", "profile", "sample_rate", "channels", "time_base", "extradata_hash")


def join(app: Any, clips: list[dict], out: Path, *, w: int = 0, h: int = 0, crf: int = 19, sound: str = "keep",
         song: Path | None = None, cancelled: Callable[[], bool] | None = None,
         progress: Callable[[float], None] | None = None) -> dict:
    """Writes `out` (mp4) and returns its Info.

    clip = {"path": Path, "seconds": float|None, "audio": Path|None, "audio_range": [a, b]|None}
    `seconds` cuts a clip (a shorter one holds its last frame). `audio` replaces its sound by that range of another
    file; parts before 0 or behind the file are silence, and [a, b] shorter than the clip is followed by silence.
    `song` replaces the whole sound. `sound="none"` makes a silent film. w, h 0 = size of the first clip.
    """
    if not clips:
        raise ApiError(400, "bad_field", "沒有可以合併的影片", {"field": "files"})
    stop = cancelled or (lambda: False)
    tell = progress or (lambda x: None)
    part, silent = out.with_name(out.name + ".part"), sound == "none"
    try:
        infos = [video.probe(app, Path(c["path"])) for c in clips]
        for n, info in enumerate(infos, 1):
            if info["kind"] != "video":
                raise ApiError(415, "media_type", f"第 {n} 個檔案不是影片")
        w, h = (w or infos[0]["w"]) // 2 * 2, (h or infos[0]["h"]) // 2 * 2
        size = int(sum(i["size"] for i in infos) * 1.5) + 50_000_000
        ensure_space(app, out.parent, size)
        ensure_space(app, app.store.root, size)
        if (song is None or silent) and not any(c.get("seconds") or (c.get("audio") and not silent) for c in clips) \
                and _equal(app, clips, w, h, silent):
            try:
                _build(app, clips, infos, part, silent, None, stop, tell,
                       lambda picture, told: _copy(app, clips, infos, picture, stop, told))
                return _finish(app, part, out)
            except ApiError as error:
                app.log.warn(f"join: stream copy failed, encoding instead: {error.message}")
        _build(app, clips, infos, part, silent, song, stop, tell,
               lambda picture, told: _pictures(app, clips, infos, picture, w, h, crf, stop, told))
        return _finish(app, part, out)
    finally:
        try:
            part.unlink(missing_ok=True)
        except OSError:
            app.log.warn("join: a .part file could not be removed")


def _finish(app: Any, part: Path, out: Path) -> dict:
    retry(lambda: os.replace(part, out))
    return video.probe(app, out)


# -- copy ------------------------------------------------------------------------------------------------------

def _equal(app: Any, clips: list[dict], w: int, h: int, silent: bool) -> bool:
    """True when every clip has the same coding, so that their packets can follow each other."""
    first: tuple | None = None
    for clip in clips:
        path = Path(clip["path"])
        if path.suffix.lower() not in (".mp4", ".m4v", ".mov"):
            return False
        data = video.streams(app, path, ["-show_data_hash", "sha256"])
        kinds = [s.get("codec_type") for s in data.get("streams", [])]
        if kinds.count("video") != 1 or kinds.count("audio") > 1:
            return False
        v = next(s for s in data["streams"] if s["codec_type"] == "video")
        a = next((s for s in data["streams"] if s["codec_type"] == "audio"), None)
        if (v.get("codec_name"), v.get("width"), v.get("height")) != ("h264", w, h) or v.get("side_data_list"):
            return False
        if v.get("avg_frame_rate") != "24/1" or not v.get("extradata_hash"):
            return False
        look: tuple = tuple(v.get(k) for k in _SAME)
        if not silent:
            if a is not None:
                # sound that is much shorter or longer than the picture: the file is not one of the usual kind
                if a.get("codec_name") != "aac" or abs(float(a.get("duration") or 0) - float(v.get("duration") or 0)) > 0.06:
                    return False
            look += tuple(a.get(k) for k in _SAME_SOUND) if a else (None,)
        if first is None:
            first = look
        elif look != first:
            return False
    return True


def _copy(app: Any, clips: list[dict], infos: list[dict], out: Path, stop: Callable[[], bool],
          tell: Callable[[float], None]) -> list[int]:
    """Puts the pictures of all clips behind each other; returns the frames of each clip."""
    listing = app.store.tmp(".txt")
    counts = [info["frames"] for info in infos]
    total = sum(counts)
    rows = ["ffconcat version 1.0"]
    for clip, count in zip(clips, counts):
        name = str(Path(clip["path"]).resolve()).replace("\\", "/").replace("'", "'\\''")
        rows += [f"file '{name}'", f"duration {count / FPS:.6f}"]          # not the length of a longer sound track
    try:
        listing.write_text("\n".join(rows) + "\n", encoding="utf-8")
        _follow(app, ["-f", "concat", "-safe", "0", "-protocol_whitelist", "file", "-i", str(listing), "-map", "0:v:0", "-an",
                      "-c", "copy", "-f", "mp4", "-y", str(out)], stop, tell, total / FPS, 0.0, 1.0)
    finally:
        listing.unlink(missing_ok=True)
    made = video.probe(app, out)
    if made["frames"] != total or abs(made["duration"] - total / FPS) > 0.5 / FPS:
        raise ApiError(415, "unreadable", "直接接起來的長度不對")
    return counts


def _follow(app: Any, args: list[str], stop: Callable[[], bool], tell: Callable[[float], None], length: float,
            low: float, high: float) -> None:
    """Runs ffmpeg and reports its position between low and high."""
    with ff.ffmpeg(app, ["-progress", "pipe:1", "-nostats", *args], timeout=STALL_S, cancelled=stop) as proc:
        last = ""
        for line in proc.stdout:
            key, _, value = line.decode("ascii", "replace").strip().partition("=")
            if key == "out_time_us" and value != last:
                last = value
                proc.alive()
                if value.isdigit() and length > 0:
                    tell(low + (high - low) * min(1.0, int(value) / 1e6 / length))
        proc.check(proc.close())


# -- encode ----------------------------------------------------------------------------------------------------

def _build(app: Any, clips: list[dict], infos: list[dict], part: Path, silent: bool, song: Path | None,
           stop: Callable[[], bool], tell: Callable[[float], None],
           pictures: Callable[[Path, Callable[[float], None]], list[int]]) -> None:
    """`pictures(file, tell)` writes the silent film and returns the frames of each clip; the sound is added here."""
    picture, sound = app.store.tmp(".mp4"), app.store.tmp(".pcm")
    try:
        counts = pictures(picture, lambda x: tell(0.9 * x))
        total = sum(counts)
        with_sound = not silent and (song is not None or any(c.get("audio") or i["has_audio"] for c, i in zip(clips, infos)))
        args = ["-i", str(picture)]
        if with_sound:
            ensure_space(app, app.store.root, total * PER_FRAME * SAMPLE)
            with open(sound, "xb") as file:
                _Sound(app, file, stop).build(clips, infos, counts, song)
            args += ["-f", "s16le", "-ar", str(RATE), "-ac", "2", "-i", str(sound), "-map", "0:v:0", "-map", "1:a:0",
                     "-c:a", "aac", "-b:a", "192k"]
        tell(0.93)
        _follow(app, [*args, "-c:v", "copy", "-movflags", "+faststart", "-f", "mp4", "-y", str(part)], stop, tell, total / FPS,
                0.93, 1.0)
    finally:
        for path in (picture, sound):
            try:
                path.unlink(missing_ok=True)
            except OSError:
                app.log.warn("join: a temporary file could not be removed")


def _targets(clips: list[dict]) -> list[int | None]:
    """Frames per clip where a length is given. Rounded on the running sum, so many shots do not add up an error."""
    out: list[int | None] = []
    exact, given = 0.0, 0
    for clip in clips:
        seconds = clip.get("seconds")
        if not seconds:
            out.append(None)
            continue
        exact += float(seconds) * FPS
        n = max(1, math.floor(exact + 0.5) - given)
        given += n
        out.append(n)
    return out


def _colour(app: Any, clips: list[dict]) -> tuple[list[str], list[str]]:
    """(filter options per clip, encoder options): the colour tags of the first clip count for the film."""
    tags = [(video.streams(app, Path(c["path"])).get("streams") or []) for c in clips]
    looks = [next((s for s in row if s.get("codec_type") == "video"), {}) for row in tags]
    first = looks[0]
    space = first.get("color_space")
    space = space if space in ("bt709", "smpte170m", "bt470bg") else ""
    names = {"bt709": "bt709", "smpte170m": "smpte170m", "bt470bg": "bt470bg"}
    per = []
    for look in looks:
        own = look.get("color_space")
        convert = f":out_color_matrix={'bt709' if space == 'bt709' else 'bt601'}" if space and own in names and own != space else ""
        per.append("out_range=tv" + convert)
    args = ["-color_range", "tv"]
    if space:
        args += ["-colorspace", space]
        for flag, key in (("-color_primaries", "color_primaries"), ("-color_trc", "color_transfer")):
            if re.fullmatch(r"bt709|smpte170m|bt470bg|iec61966-2-1", str(first.get(key) or "")):
                args += [flag, first[key]]
    return per, args


def _pictures(app: Any, clips: list[dict], infos: list[dict], out: Path, w: int, h: int, crf: int, stop: Callable[[], bool],
              tell: Callable[[float], None]) -> list[int]:
    """Encodes all pictures; returns the frames of each clip."""
    targets = _targets(clips)
    guess = max(1, sum(t or round(i["duration"] * FPS) for t, i in zip(targets, infos)))
    per, tags = _colour(app, clips)
    size = w * h * 3 // 2
    counts: list[int] = []
    done, since = 0, 0.0
    encoder = ff.ffmpeg(app, ["-f", "rawvideo", "-pix_fmt", "yuv420p", "-s", f"{w}x{h}", "-r", str(FPS), "-i", "pipe:0",
                              "-c:v", "libx264", "-preset", "medium", "-crf", str(int(crf)), "-pix_fmt", "yuv420p", *tags,
                              "-f", "mp4", "-y", str(out)], stdin="pipe", timeout=STALL_S, cancelled=stop)
    with encoder:
        def put(frame: bytes) -> None:
            try:
                encoder.stdin.write(frame)
            except (OSError, ValueError):
                encoder.check(encoder.close() or 1)
            encoder.alive()

        for n, (clip, target, colour) in enumerate(zip(clips, targets, per), 1):
            args, _ = ff.source(Path(clip["path"]))
            chain = (f"fps={FPS},scale={w}:{h}:force_original_aspect_ratio=decrease:force_divisible_by=2:flags=lanczos:{colour},"
                     f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2:black,setsar=1,format=yuv420p")
            limit = ["-frames:v", str(target)] if target else []
            count, frame = 0, b""
            with ff.ffmpeg(app, [*args, "-map", "0:v:0", "-an", "-sn", "-vf", chain, *limit, "-f", "rawvideo", "pipe:1"],
                           timeout=STALL_S, cancelled=stop) as reader:
                while len(data := reader.stdout.read(size)) == size:
                    reader.alive()
                    frame = data
                    put(frame)
                    count += 1
                    done += 1
                    if time.monotonic() - since > 0.3:
                        since = time.monotonic()
                        tell(min(1.0, done / guess))
                code = reader.close()
                if reader.was_cancelled:
                    raise Cancelled()
                if not count or (code and not target and count < 0.9 * infos[n - 1]["duration"] * FPS):
                    raise ApiError(415, "unreadable", f"第 {n} 段影片讀不完整，檔案可能已損壞")
            while target and count < target:
                put(frame)
                count += 1
                done += 1
            counts.append(count)
        encoder.check(encoder.close())
    return counts


class _Sound:
    """Writes the sound of the film as raw samples, clip after clip, each with the exact length of its pictures."""

    def __init__(self, app: Any, file: BinaryIO, stop: Callable[[], bool]):
        self.app, self.file, self.stop = app, file, stop

    def build(self, clips: list[dict], infos: list[dict], counts: list[int], song: Path | None) -> None:
        if song is not None:
            self.piece(Path(song), 0, sum(counts) * PER_FRAME)
            return
        spans: dict[Path, list[tuple[int, int]]] = {}
        for clip, count in zip(clips, counts):
            if clip.get("audio"):
                spans.setdefault(Path(clip["audio"]), []).append(self.span(clip, count))
        sources = {path: self.decode(path, rows) for path, rows in spans.items()}
        try:
            for clip, info, count in zip(clips, infos, counts):
                need = count * PER_FRAME
                if clip.get("audio"):
                    start, use = self.span(clip, count)
                    raw, offset = sources[Path(clip["audio"])]
                    self.cut(raw, start - offset, use)
                    self.quiet(need - use)
                elif info["has_audio"]:
                    self.piece(Path(clip["path"]), 0, need)
                else:
                    self.quiet(need)
        finally:
            for raw, _ in sources.values():
                raw.unlink(missing_ok=True)

    @staticmethod
    def span(clip: dict, count: int) -> tuple[int, int]:
        """(first sample in the source, samples used) for a clip with its own range."""
        a, b = clip.get("audio_range") or (0.0, count / FPS)
        need = count * PER_FRAME
        use = round((float(b) - float(a)) * RATE)
        # a range that means the whole clip may be off by rounding; that is not a gap
        return round(float(a) * RATE), need if use > need - PER_FRAME else max(0, use)

    def quiet(self, samples: int) -> None:
        while samples > 0:
            n = min(samples, RATE)
            self.file.write(bytes(n * SAMPLE))
            samples -= n

    def _pcm(self, path: Path, start: float, seconds: float) -> ff.Proc:
        args, _ = ff.source(path)
        # async fills gaps, first_pts=0 keeps a late start of the sound track
        seek = ["-ss", f"{start:.6f}"] if start > 0 else []
        return ff.ffmpeg(self.app, [*seek, *args, "-map", "0:a:0", "-vn", "-sn", "-t", f"{seconds:.6f}",
                                    "-af", f"aresample={RATE}:async=1:first_pts=0", "-ac", "2", "-f", "s16le", "pipe:1"],
                         timeout=STALL_S, cancelled=self.stop)

    def piece(self, path: Path, start: int, samples: int) -> None:
        """`samples` samples of a file from `start`, silence where it ends early."""
        left = samples * SAMPLE
        with self._pcm(path, start / RATE, samples / RATE + 0.1) as proc:
            while left > 0 and (data := proc.stdout.read(min(left, 1 << 20))):
                proc.alive()
                self.file.write(data)
                left -= len(data)
            if not left:
                proc.kill()                                   # a little more than needed was asked for
            proc.close()
            if proc.was_cancelled:
                raise Cancelled()
            if left == samples * SAMPLE and samples:
                self.app.log.warn("join: a sound track could not be read, silence is used")
        self.file.write(bytes(left % SAMPLE))
        self.quiet(left // SAMPLE)

    def decode(self, path: Path, spans: list[tuple[int, int]]) -> tuple[Path, int]:
        """The part of a source that is needed as raw samples, once, so neighbouring pieces fit without a seam."""
        first = max(0, min(a for a, _ in spans))
        last = max(a + n for a, n in spans)
        out = self.app.store.tmp(".pcm")
        if last <= first:
            out.write_bytes(b"")
            return out, first
        ensure_space(self.app, out.parent, (last - first) * SAMPLE)
        with open(out, "xb") as file:
            other = _Sound(self.app, file, self.stop)
            other.piece(path, first, last - first)
        return out, first

    def cut(self, raw: Path, start: int, samples: int) -> None:
        """`samples` samples from `start` of a raw file; outside of it is silence."""
        before = min(samples, max(0, -start))
        self.quiet(before)
        start, samples = start + before, samples - before
        have = max(0, min(samples, raw.stat().st_size // SAMPLE - start))
        if have:
            with open(raw, "rb") as file:
                file.seek(start * SAMPLE)
                left = have * SAMPLE
                while left and (data := file.read(min(left, 1 << 20))):
                    self.file.write(data)
                    left -= len(data)
        self.quiet(samples - have)


# -- names and the free join -----------------------------------------------------------------------------------

def film_path(folder: Path, name: str) -> Path:
    """`<yyyymmdd_HHMMSS>_<name>.mp4`, not yet used in the folder.

    Its empty `.part` file keeps the name: a second join of the same second and name gets another one.
    """
    name = re.sub(r"\.mp4$", "", str(name).strip(), flags=re.I)
    name = re.sub(r'[\x00-\x1f\x7f\\/:*?"<>|%\s]+', "_", name).strip("._ ")[:60].strip("._ ") or "join"
    stem = f"{time.strftime('%Y%m%d_%H%M%S')}_{name}"
    path, n = folder / f"{stem}.mp4", 1
    while True:
        if not path.exists():
            try:
                path.with_name(path.name + ".part").open("xb").close()
                return path
            except FileExistsError:
                pass
        n += 1
        path = folder / f"{stem}_{n}.mp4"


def start(app: Any, files: list[dict], name: str, sound: str) -> dict:
    """Task that joins files the user picked, in this order."""
    paths = [app.media.resolve(ref) for ref in files]
    for n, path in enumerate(paths, 1):
        if ff.kind_of(path) != "video":
            raise ApiError(415, "media_type", f"第 {n} 個檔案不是影片")
    ff.tools(app)

    def work(ctx: Any) -> dict:
        folder, _ = app.media.output_dir()
        out = film_path(folder, name)
        clips = [{"path": p, "seconds": None, "audio": None, "audio_range": None} for p in paths]
        info = join(app, clips, out, sound=sound, cancelled=ctx.cancelled, progress=ctx.progress)
        app.media.changed()
        return {"file": app.media.ref_of(out), "info": info}

    return app.tasks.run("join", name.strip() or f"合併 {len(paths)} 段影片", work)
