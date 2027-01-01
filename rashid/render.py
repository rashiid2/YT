"""Renderer: setzt eine EDL mit FFmpeg um.

Kurze Videos laufen in einem Durchlauf. Lange Videos werden in Bild-Abschnitte (``render.chunk_seconds``)
geteilt, der Ton läuft einmal komplett durch, am Ende wird ohne Neukodierung zusammengefügt. So bleibt
der Speicherbedarf unabhängig von der Videolänge (13 min in einem Durchlauf brauchten über 12 GB RAM).

Strategie (performant, kein Frame-Loop in Python):
- Aufeinanderfolgende Abschnitte derselben Quelle bilden einen "Run" mit eigenem
  Input (schneller Seek per ``-ss``). Pro Run wählen ``select``/``aselect`` die
  behaltenen Bereiche aus – ein Decoder, kein Puffern zwischen Abschnitten.
- Schnittgrenzen liegen auf dem Frame-Raster, Audio wird in ~1,3-ms-Blöcken gewählt
  → Bild und Ton bleiben auch nach hunderten Schnitten synchron.
- Untertitel per libass, Musik mit Sidechain-Ducking, Lautheit nach EBU R128.
- Encoding über VideoToolbox (Apple Silicon), sonst libx264.
"""

from __future__ import annotations

import platform
import shutil
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

from .config import Config
from .edl import EDL, BRollCue, GraphicCue, Segment
from .ffmpeg import MediaInfo, available_encoders, probe, run
from .log import get_logger

log = get_logger("render")

_SR = 48000
FONTS_DIR = Path(__file__).resolve().parent / "assets" / "fonts"  # mitgelieferte Schriften (OFL)


@dataclass
class _Run:
    source: Path
    start: float
    end: float
    segments: list[Segment] = field(default_factory=list)


def snap_to_frames(edl: EDL, fps: int) -> None:
    """Rundet Schnittpunkte auf das Frame-Raster (Voraussetzung für A/V-Sync)."""
    for s in edl.segments:
        s.src_in = round(s.src_in * fps) / fps
        s.src_out = round(s.src_out * fps) / fps
    edl.segments = [s for s in edl.segments if s.src_out > s.src_in]


def _mute_ranges(edl: EDL) -> list[tuple[float, float]]:
    out: list[tuple[float, float]] = []
    pos = 0.0
    for s in edl.segments:
        if s.mute:
            if out and abs(out[-1][1] - pos) < 1e-6:
                out[-1] = (out[-1][0], pos + s.duration)
            else:
                out.append((pos, pos + s.duration))
        pos += s.duration
    return out


def _window_expr(ranges: list[tuple[float, float]], fade: float) -> str:
    """ffmpeg-Ausdruck: 1 innerhalb der Bereiche, 0 außerhalb, mit linearen Blenden."""
    return "+".join(f"min(1,max(0,(t-{a:.3f})/{fade}))*min(1,max(0,({b:.3f}-t)/{fade}))" for a, b in ranges)


def _gamma_filter(run: "_Run", fps: int) -> str:
    """Aufhellung pro Abschnitt (Zeit = Run-lokale Ausgabezeit), leer wenn nichts zu tun ist."""
    if all(s.gamma == 1.0 for s in run.segments):
        return ""
    half, t, terms = 0.5 / fps, 0.0, []
    for s in run.segments:
        if s.gamma != 1.0:
            terms.append(f"between(t,{t - half:.6f},{t + s.duration - half:.6f})*{s.gamma - 1:.3f}")
        t += s.duration
    return f",eq=gamma='1+{'+'.join(terms)}':eval=frame"


def _runs(segments: list[Segment]) -> list[_Run]:
    runs: list[_Run] = []
    for s in segments:
        cur = runs[-1] if runs else None
        if cur and cur.source == s.source and s.src_in >= cur.end:
            cur.segments.append(s)
            cur.end = s.src_out
        else:
            runs.append(_Run(s.source, s.src_in, s.src_out, [s]))
    return runs


def _select_expr(run: _Run, shift: float = 0.0) -> str:
    """Halboffene Intervalle [in, out) relativ zum Run-Start.

    Für Video wird um einen halben Frame verschoben, damit Rundungen in den
    Zeitstempeln nie einen Frame zu viel oder zu wenig auswählen.
    """
    eps = 1e-6
    parts = [f"between(t,{s.src_in - run.start - shift:.6f},{s.src_out - run.start - shift - eps:.6f})"
             for s in run.segments]
    return "+".join(parts)


def _geometry(info: MediaInfo, fmt: str, w: int, h: int, seg: Segment | None = None) -> str:
    sw, sh = info.display_size
    if fmt == "short" and sw > sh:
        # Querformat → 9:16: Ausschnitt folgt dem Gesicht (focus_x/y), Punch-in über ``zoom``
        z = max(1.0, seg.zoom if seg else 1.0)
        crop_h = int(sh / z) // 2 * 2
        crop_w = int(crop_h * w / h) // 2 * 2
        fx = seg.focus_x if seg else 0.5
        fy = seg.focus_y if seg else 0.45
        x = int(min(max(fx * sw - crop_w / 2, 0), sw - crop_w))
        y = int(min(max(fy * sh - crop_h / 2, 0), sh - crop_h))
        return f"crop={crop_w}:{crop_h}:{x}:{y},scale={w}:{h}:flags=lanczos,setsar=1"
    return (f"scale={w}:{h}:force_original_aspect_ratio=decrease:flags=lanczos,"
            f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2,setsar=1")


def _window_filter(seg: Segment, w: int, h: int, i: int) -> str:
    """9:16 mit dem ganzen Querformat-Bild in der Mitte (Look aus Rashids TikToks).

    ``blur``: Hintergrund = dasselbe Bild groß und unscharf. Bei ``zoom`` > 1 wächst das Fenster
    schnell auf die Zoomstufe (Punch-in aufs Gesicht), sonst fährt es mit ``push`` langsam rein.
    ``shrink``: kleines Fenster auf Schwarz.
    """
    if seg.layout == "shrink":
        return f"scale={int(w * 0.67) // 2 * 2}:-2:flags=lanczos,pad={w}:{h}:(ow-iw)/2:(oh-ih)/2,setsar=1"
    if seg.zoom > 1.0:
        z = f"(1+{seg.zoom - 1:.4f}*(1-pow(1-min(1,t/0.3),3))+{seg.push:.4f}*t/{seg.duration:.3f})"
    else:
        z = f"(1+{seg.push:.4f}*t/{seg.duration:.3f})"
    # Hintergrund in Viertelgröße weichzeichnen: sieht gleich aus, kostet einen Bruchteil
    bw, bh = w // 8 * 2, h // 8 * 2
    return (f"split[bg{i}][fg{i}];"
            f"[bg{i}]scale={bw}:{bh}:force_original_aspect_ratio=increase,crop={bw}:{bh},gblur=sigma=11,"
            f"eq=brightness=-0.05,scale={w}:{h}:flags=bicubic,setsar=1[bb{i}];"
            f"[fg{i}]scale=w='2*trunc({w}*{z}/2)':h='2*trunc({w}*ih/iw*{z}/2)':eval=frame:flags=bicubic,"
            f"setsar=1[ff{i}];"
            f"[bb{i}][ff{i}]overlay=x='max(W-w,min(0,W/2-{seg.focus_x:.4f}*w))':y='(H-h)/2':eval=frame,setsar=1")


def _zoom_filter(run: "_Run", info: MediaInfo, w: int, h: int, fps: int) -> str | None:
    """Zoom pro Abschnitt via zoompan (Zeit = Run-lokale Ausgabezeit).

    Jeder Abschnitt hat eine Grundstufe (``zoom``, Punch-in am Schnitt) und optional
    ein langsames Reinfahren (``push``) über die Abschnittsdauer. Der Ausschnitt bleibt
    auf das Gesicht zentriert und wird an den Bildrändern begrenzt.
    Nur wenn Quelle und Ziel dasselbe Seitenverhältnis haben (z. B. 16:9 → 16:9).
    """
    sw, sh = info.display_size
    if abs(sw / sh - w / h) > 0.01 or all(s.zoom <= 1.0 and s.push <= 0 for s in run.segments):
        return None
    half = 0.5 / fps
    z_terms, fx_terms, fy_terms = [], [], []
    t = 0.0
    for s in run.segments:
        a, b = t - half, t + s.duration - half
        t += s.duration
        cond = f"between(it,{a:.6f},{b:.6f})"
        base = max(1.0, s.zoom) - 1
        if s.push > 0:
            z_terms.append(f"{cond}*({base:.4f}+{s.push:.4f}*(it-{a:.6f})/{max(b - a, 0.01):.6f})")
        elif base > 0:
            z_terms.append(f"{cond}*{base:.4f}")
        fx_terms.append(f"{cond}*{s.focus_x:.4f}")
        fy_terms.append(f"{cond}*{s.focus_y:.4f}")
    if not z_terms:
        return None
    fx, fy = "+".join(fx_terms), "+".join(fy_terms)
    x = f"max(0,min(iw-iw/zoom,({fx})*iw-iw/zoom/2))"
    y = f"max(0,min(ih-ih/zoom,({fy})*ih-ih/zoom*0.45))"
    return (f"zoompan=z='1+{'+'.join(z_terms)}':x='{x}':y='{y}'"
            f":d=1:s={w}x{h}:fps={fps},setsar=1")


_LOOKS = {
    # Teal & Orange: kühle Schatten, warme Lichter (Hauttöne bleiben warm), leichte S-Kurve
    "cinematic": "colorbalance=rs=-0.04:gs=-0.01:bs=0.05:rh=0.05:gh=0.01:bh=-0.04,"
                 "curves=all='0/0 0.25/0.22 0.75/0.79 1/1',eq=saturation=1.08",
    "warm": "colorbalance=rm=0.04:gm=0.01:bm=-0.04:rh=0.03:bh=-0.03,eq=saturation=1.06:contrast=1.03",
    "punchy": "eq=contrast=1.10:saturation=1.20,unsharp=5:5:0.4",
}


def _look_filter(cfg: Config) -> str | None:
    look = cfg.look
    parts: list[str] = []
    if look.lut_file is not None:
        lut = look.lut_file if look.lut_file.is_absolute() else Path(__file__).resolve().parent.parent / look.lut_file
        parts.append(f"lut3d=file='{_escape_filter_path(lut)}'")
    elif look.preset != "none":
        parts.append(_LOOKS[look.preset])
    if look.vignette and (parts or look.preset != "none"):
        parts.append("vignette=angle=PI/6:eval=init")
    return ",".join(parts) or None


def _flash_filter(edl: EDL, strength: float) -> str | None:
    if not edl.transitions:
        return None
    # Gauß-förmiger Helligkeitsblitz um jeden Szenenwechsel (~0,15 s)
    terms = "+".join(f"exp(-pow((t-{tr.at:.3f})/0.05,2))" for tr in edl.transitions)
    return f"eq=brightness='{strength:.2f}*min(1,{terms})':eval=frame"


def _escape_filter_path(path: Path) -> str:
    s = str(path.resolve()).replace("\\", "/")
    return s.replace(":", r"\:").replace("'", r"\'").replace(",", r"\,")


def _encoder_args(cfg: Config) -> list[str]:
    enc = cfg.render.encoder
    if enc == "auto":
        enc = "videotoolbox" if "h264_videotoolbox" in available_encoders() else "x264"
    if enc == "videotoolbox":
        return ["-c:v", "h264_videotoolbox", "-b:v", cfg.render.videotoolbox_bitrate,
                "-profile:v", "high", "-pix_fmt", "yuv420p"]
    return ["-c:v", "libx264", "-crf", str(cfg.render.x264_crf), "-preset", cfg.render.x264_preset,
            "-profile:v", "high", "-pix_fmt", "yuv420p"]


def build_command(edl: EDL, cfg: Config, output: Path, ass_file: Path | None,
                  overlays: list[tuple[GraphicCue, Path]] | None = None,
                  brolls: list[tuple[BRollCue, Path]] | None = None,
                  *, video: bool = True, audio: bool = True, ass_offset: float = 0.0) -> list[str]:
    """``video``/``audio`` schalten eine Spur ab (Rendern in Abschnitten); ``ass_offset`` ist die
    Startzeit dieses Abschnitts im ganzen Video, damit die Untertitel-Datei gemeinsam genutzt wird."""
    size = cfg.render.long if edl.format == "long" else cfg.render.short
    w, h, fps = size.width, size.height, cfg.render.fps
    snap_to_frames(edl, fps)
    # 9:16: jeder Abschnitt eigener Run, damit der Ausschnitt pro Schnitt dem Gesicht folgt
    runs = _runs(edl.segments) if edl.format == "long" else [_Run(s.source, s.src_in, s.src_out, [s])
                                                             for s in edl.segments]
    infos: dict[Path, MediaInfo] = {}

    hwaccel = ["-hwaccel", "videotoolbox"] if platform.system() == "Darwin" else []
    args: list[str] = ["ffmpeg", "-hide_banner", "-y", "-loglevel", "error", "-stats"]
    chains: list[str] = []
    for i, run_ in enumerate(runs):
        info = infos.setdefault(run_.source, probe(run_.source))
        args += [*hwaccel, "-ss", f"{run_.start:.4f}", "-t", f"{run_.end - run_.start + 0.5:.4f}",
                 "-i", str(run_.source)]
        if audio:
            # Ohne Bildspur gleicht concat nichts aus: jeden Run auf die Bildlänge bringen, sonst
            # summieren sich die Rundungen an den Schnitten (0,17 s auf 13 min) zu versetztem Ton.
            length = sum(s.duration for s in run_.segments)
            exact = "" if video else f",apad=whole_dur={length:.6f},atrim=duration={length:.6f}"
            chains.append(
                f"[{i}:a:0]aresample={_SR},aformat=channel_layouts=stereo,asetnsamples=n=64,"
                f"aselect='{_select_expr(run_)}',asetpts=N/SR/TB{exact}[a{i}]"
            )
        if not video:
            continue
        first = run_.segments[0]
        if edl.format == "short" and first.layout and info.display_size[0] > info.display_size[1]:
            geometry = _window_filter(first, w, h, i)
        else:
            geometry = _zoom_filter(run_, info, w, h, fps) or _geometry(
                info, edl.format, w, h, first if edl.format == "short" else None)
        chains.append(
            f"[{i}:v:{info.video_index}]fps={fps},select='{_select_expr(run_, 0.5 / fps)}',setpts=N/{fps}/TB,"
            f"{geometry},format=yuv420p{_gamma_filter(run_, fps)}[v{i}]"
        )
    n = len(runs)
    concat_in = "".join((f"[v{i}]" if video else "") + (f"[a{i}]" if audio else "") for i in range(n))
    chains.append(f"{concat_in}concat=n={n}:v={int(video)}:a={int(audio)}"
                  + ("[vcat]" if video else "") + ("[vraw]" if audio else ""))
    next_input = n
    video_out = ""
    if video:
        video_out, next_input = _video_chains(edl, cfg, args, chains, next_input, ass_file, overlays, brolls,
                                              ass_offset)
    if audio:
        _audio_chains(edl, cfg, args, chains, next_input)

    args += ["-filter_complex", ";".join(chains)]
    if video:
        args += ["-map", video_out, *_encoder_args(cfg), "-r", str(fps)]
    if audio:
        args += ["-map", "[aout]", "-c:a", "aac", "-b:a", cfg.render.audio_bitrate]
    args += ["-t", f"{edl.duration:.3f}", "-movflags", "+faststart", str(output)]
    return args


def _video_chains(edl: EDL, cfg: Config, args: list[str], chains: list[str], next_input: int,
                  ass_file: Path | None, overlays: list[tuple[GraphicCue, Path]] | None,
                  brolls: list[tuple[BRollCue, Path]] | None, ass_offset: float) -> tuple[str, int]:
    """Farblook, B-Roll, Grafiken und Untertitel auf ``[vcat]``. Gibt Ausgabe-Label und nächsten Input zurück."""
    video_out = "[vcat]"
    grade = [f for f in (_look_filter(cfg), _flash_filter(edl, cfg.transitions.flash_strength)) if f]
    if grade:
        chains.append(f"[vcat]{','.join(grade)}[vgrade]")
        video_out = "[vgrade]"
    # B-Roll im Vollbild (Ton läuft weiter), unter Grafiken und Untertiteln
    for k, (cue, clip) in enumerate(brolls or []):
        args += ["-i", str(clip)]
        chains.append(f"[{next_input}:v:0]setpts=PTS-STARTPTS+{cue.start:.4f}/TB[b{k}]")
        chains.append(f"{video_out}[b{k}]overlay=eof_action=pass:repeatlast=0[vb{k}]")
        video_out = f"[vb{k}]"
        next_input += 1
    # Motion Graphics (transparente Clips) zeitversetzt überlagern – unter den Untertiteln
    for k, (cue, clip) in enumerate(overlays or []):
        args += ["-i", str(clip)]
        chains.append(f"[{next_input}:v:0]format=yuva420p,setpts=PTS-STARTPTS+{cue.start:.4f}/TB[g{k}]")
        chains.append(f"{video_out}[g{k}]overlay=eof_action=pass:repeatlast=0:format=auto[vo{k}]")
        video_out = f"[vo{k}]"
        next_input += 1
    if ass_file is not None:
        shift = f"setpts=PTS+{ass_offset:.6f}/TB," if ass_offset else ""
        back = f",setpts=PTS-{ass_offset:.6f}/TB" if ass_offset else ""
        chains.append(f"{video_out}{shift}ass=filename='{_escape_filter_path(ass_file)}'"
                      f":fontsdir='{_escape_filter_path(FONTS_DIR)}'{back}[vsub]")
        video_out = "[vsub]"
    return video_out, next_input


def _audio_chains(edl: EDL, cfg: Config, args: list[str], chains: list[str], next_input: int) -> None:
    """Stimme, Soundeffekte und Musik mischen: ``[vraw]`` → ``[aout]``."""
    # Stimme zuerst auf Ziel-Lautheit bringen, damit die Musik-Pegel planbar sind
    chains.append(f"[vraw]loudnorm=I={cfg.music.voice_lufs}:TP=-2:LRA=11,aresample={_SR}[voice0]")
    mute = _mute_ranges(edl)
    if mute:
        # Musik-Edit: Originalton in diesen Abschnitten stumm (kurze Blenden gegen Knackser)
        chains.append(f"[voice0]volume='max(0,1-({_window_expr(mute, 0.08)}))':eval=frame[voice]")
    else:
        chains.append("[voice0]anull[voice]")

    duration = edl.duration
    # Soundeffekte: eigener Bus, nicht geduckt, wird mit der Stimme gemischt
    voice_label = "[voice]"
    if edl.sfx:
        labels = []
        for k, cue in enumerate(edl.sfx):
            args += ["-i", str(cue.file)]
            chains.append(f"[{next_input}:a:0]aresample={_SR},aformat=channel_layouts=stereo,"
                          f"volume={cue.gain_db}dB,adelay={int(cue.start * 1000)}:all=1[s{k}]")
            labels.append(f"[s{k}]")
            next_input += 1
        chains.append(f"{''.join(labels)}amix=inputs={len(labels)}:normalize=0:duration=longest[sfxbus]")
        chains.append("[voice][sfxbus]amix=inputs=2:normalize=0:duration=first[voicefx]")
        voice_label = "[voicefx]"
    audio_out = voice_label
    if edl.music:
        mcfg = cfg.music
        music_labels = []
        for k, cue in enumerate(edl.music):
            idx = next_input + k
            args += ["-i", str(cue.track)]
            stop = min(duration, cue.end) if cue.end is not None else duration
            length = max(0.1, stop - cue.start)
            fade_end = (f"afade=t=out:st={max(0.0, length - 1.2):.3f}:d=1.2,"
                        if cue.end is not None and cue.end < duration else "")
            chains.append(
                f"[{idx}:a:0]aresample={_SR},aformat=channel_layouts=stereo,"
                f"atrim=start={cue.offset:.3f}:duration={length:.3f},asetpts=PTS-STARTPTS,"
                f"afade=t=in:d={mcfg.fade_in},{fade_end}volume={cue.volume_db}dB,"
                f"adelay={int(cue.start * 1000)}:all=1[m{k}]"
            )
            music_labels.append(f"[m{k}]")
        if len(music_labels) > 1:
            chains.append(f"{''.join(music_labels)}amix=inputs={len(music_labels)}:normalize=0:"
                          f"duration=longest[mus]")
        else:
            chains.append(f"{music_labels[0]}anull[mus]")
        if edl.music_off:
            # Musik an diesen Stellen weich aus- und wieder einblenden (z. B. wenn im Auto gesungen wird)
            f = 0.6
            gain = "*".join(f"max(min(max(({a:.3f}-t)/{f},0),1),min(max((t-{b:.3f})/{f},0),1))"
                            for a, b in edl.music_off)
            chains.append(f"[mus]volume='{gain}':eval=frame[musoff]")
            mus = "[musoff]"
        else:
            mus = "[mus]"
        if mute:
            # wo nur der Song läuft, ist er laut (statt Hintergrund-Pegel)
            boost = 10 ** (mcfg.montage_boost_db / 20)
            chains.append(f"{mus}volume='1+{boost - 1:.4f}*({_window_expr(mute, 0.3)})':eval=frame[musb]")
            mus = "[musb]"
        fade_st = max(0.0, duration - mcfg.fade_out)
        chains.append(f"{voice_label}asplit=2[vmix][vkey]")
        chains.append(
            f"{mus}[vkey]sidechaincompress=threshold={mcfg.duck_threshold}:ratio={mcfg.duck_ratio}:"
            f"attack={mcfg.duck_attack_ms}:release={mcfg.duck_release_ms},"
            f"afade=t=out:st={fade_st:.3f}:d={mcfg.fade_out}[duck]"
        )
        chains.append("[vmix][duck]amix=inputs=2:normalize=0:duration=first[mix]")
        audio_out = "[mix]"
    chains.append(f"{audio_out}loudnorm=I={cfg.render.loudness_lufs}:TP=-1.5:LRA=11,"
                  "alimiter=limit=0.8:level=false,"  # loudnorm überschießt sonst (gemessen +1,7 dBFS)
                  f"aresample={_SR}[aout]")


def split_edl(edl: EDL, seconds: float, busy: list[tuple[float, float]] = ()) -> list[tuple[float, EDL]]:
    """Teilt die Timeline an Schnitten in Abschnitte von etwa ``seconds`` → [(Startzeit, Teil-EDL)].

    Nie mitten in einer Grafik oder B-Roll (``busy``). Untertitel und Ton bleiben außen vor.
    """
    parts: list[tuple[float, EDL]] = []
    start = pos = 0.0
    cur: list[Segment] = []

    def close() -> None:
        end = start + sum(s.duration for s in cur)
        # auch Blitze knapp jenseits der Grenze mitnehmen, damit sie nicht abgeschnitten wirken
        flashes = [t.model_copy(update={"at": t.at - start}) for t in edl.transitions
                   if start - 0.5 <= t.at <= end + 0.5]
        parts.append((start, EDL(format=edl.format, segments=list(cur), transitions=flashes)))

    for seg in edl.segments:
        if cur and pos - start >= seconds and not any(a - 0.05 < pos < b + 0.05 for a, b in busy):
            close()
            start, cur = pos, []
        cur.append(seg)
        pos += seg.duration
    if cur:
        close()
    return parts


def _render_chunked(edl: EDL, cfg: Config, tmp: Path, ass_file: Path | None,
                    overlays: list[tuple[GraphicCue, Path]], brolls: list[tuple[BRollCue, Path]]) -> None:
    fps = cfg.render.fps
    snap_to_frames(edl, fps)
    items = [*overlays, *brolls]
    parts = split_edl(edl, cfg.render.chunk_seconds, [(c.start, c.start + c.duration) for c, _ in items])
    work = tmp.with_name(tmp.stem + ".teile")
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)

    def shifted(pairs, a: float, b: float):
        return [(c.model_copy(update={"start": c.start - a}), f) for c, f in pairs if a - 1e-3 <= c.start < b - 1e-3]

    def video_part(k: int) -> Path:
        a, part = parts[k]
        b = a + part.duration
        out = work / f"bild_{k:03d}.mp4"
        run(build_command(part, cfg, out, ass_file, shifted(overlays, a, b), shifted(brolls, a, b),
                          audio=False, ass_offset=a))
        log.info("Bild-Abschnitt %d/%d fertig (%.0f–%.0f s)", k + 1, len(parts), a, b)
        return out

    sound = work / "ton.m4a"
    run(build_command(edl, cfg, sound, None, video=False))
    log.info("Ton fertig")
    with ThreadPoolExecutor(max(1, cfg.render.chunk_parallel)) as pool:
        files = list(pool.map(video_part, range(len(parts))))
    listing = work / "liste.txt"
    listing.write_text("".join(f"file '{f.name}'\n" for f in files), encoding="utf-8")
    run(["ffmpeg", "-hide_banner", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(listing),
         "-i", str(sound), "-map", "0:v:0", "-map", "1:a:0", "-c", "copy", "-movflags", "+faststart", str(tmp)])
    shutil.rmtree(work, ignore_errors=True)


def render(edl: EDL, cfg: Config, output: Path, ass_file: Path | None,
           overlays: list[tuple[GraphicCue, Path]] | None = None,
           brolls: list[tuple[BRollCue, Path]] | None = None) -> Path:
    if not edl.segments:
        raise ValueError("EDL enthält keine Abschnitte – nichts zu rendern")
    output.parent.mkdir(parents=True, exist_ok=True)
    tmp = output.with_name(output.stem + ".part" + output.suffix)
    log.info("Rendere %s (%s, %.1f s, %d Schnitte) …", output.name, edl.format, edl.duration, len(edl.segments))
    chunk = cfg.render.chunk_seconds
    if chunk > 0 and edl.duration > 1.5 * chunk:
        _render_chunked(edl, cfg, tmp, ass_file, overlays or [], brolls or [])
    else:
        run(build_command(edl, cfg, tmp, ass_file, overlays, brolls))
    tmp.replace(output)
    log.info("Fertig: %s", output)
    return output
