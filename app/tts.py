"""Free Hindi narration with edge-tts (Microsoft Edge read-aloud voices).

The narrator reads the story; dialogue in quotes is spoken in the speaking character's own voice
(data/cast.json -> characters.<id>.tts: voice, pitch, rate, aliases). The speaker is the character whose
name appears last before the quote (only characters of this story/scene are considered).
"""
import asyncio
import re
from pathlib import Path

from common import retry, run_ffmpeg

QUOTE = re.compile(r'[“"]([^”"]+)[”"]')
GAP = 0.12  # seconds of silence between pieces


def _speaker(before, ids, cast):
    best, best_pos = None, -1
    for cid in ids:
        info = cast.get("characters", {}).get(cid, {})
        names = list(info.get("tts", {}).get("aliases", []))
        if info.get("hindi"):
            names.append(info["hindi"].split()[0])
        for n in names:
            p = before.rfind(n)
            if p > best_pos:
                best, best_pos = cid, p
    return best


PRONOUNS = ("उसने", "उसी ने", "वो ", "वह ", "उन्होंने", "वे ", "फिर बोला", "फिर बोली")


def _last_sentence(before):
    parts = [p.strip(" ,") for p in re.split(r"[।!?]", before)]
    parts = [p for p in parts if p]
    return parts[-1] if parts else ""


def _addressed(line, ids, cast):  # noqa: C901
    """'कान्हा, …' / 'मीठू भैया, …' — the person spoken TO, who is then not the speaker."""
    head = line.split(",", 1)[0] if "," in line[:30] else ""
    who = _speaker(head, ids, cast) if head and len(head) <= 25 else None
    tail = line.rstrip("?!।. ").rsplit(",", 1)[-1] if "," in line[-30:] else ""
    return who or (_speaker(tail, ids, cast) if tail and len(tail) <= 25 else None)


def segments(text, ids, cast):
    """[(speaker_id or 'narrator' or 'dialog', text), ...]"""
    out, pos, last = [], 0, None
    for m in QUOTE.finditer(text):
        before = text[pos:m.start()]
        line = m.group(1).strip()
        if before.strip(" ,।"):
            out.append(("narrator", before.strip()))
            sent = _last_sentence(before)
            who = _speaker(sent, ids, cast)
            if not who and any(p in sent for p in PRONOUNS):
                who = _speaker(text[:m.start()], ids, cast)
        else:
            who = last
        if not who and len(ids) == 1 and not before.strip(" ,।"):
            who = ids[0]
        if who and who == _addressed(line, ids, cast):
            who = None
        if line:
            out.append((who or "dialog", line))
        last = who
        pos = m.end()
    rest = text[pos:].strip()
    if rest:
        out.append(("narrator", rest))
    return out or [("narrator", text)]


def voice_for(who, cfg, cast):
    if who == "narrator":
        return cfg["voice"], cfg["voice_rate"], "+0Hz"
    if who == "dialog":
        return cfg["voice"], cfg["voice_rate"], "+8Hz"
    t = cast.get("characters", {}).get(who, {}).get("tts", {})
    return t.get("voice", cfg["voice"]), t.get("rate", cfg["voice_rate"]), t.get("pitch", "+0Hz")


def _say(text, voice, rate, pitch, path, cfg, log):
    if cfg["mock_mode"]:
        secs = max(1.5, len(text) / 14.0)
        freq = 180 + (abs(hash(voice + pitch)) % 200)
        run_ffmpeg(["-f", "lavfi", "-i", f"sine=frequency={freq}:duration={secs:.2f}", "-af", "volume=0.05",
                    "-ar", "24000", "-ac", "1", "-c:a", "libmp3lame", "-b:a", "64k", path])
        return
    import edge_tts

    async def speak():
        await edge_tts.Communicate(text, voice, rate=rate, pitch=pitch).save(str(path))

    try:
        retry(lambda: asyncio.run(speak()), tries=6, wait=15, log=log, what="voice")
    except Exception:
        if voice == cfg.get("voice", "hi-IN-SwaraNeural") and rate == "+0%" and pitch == "+0Hz":
            raise
        log.info("  आवाज़ नहीं बनी — कहानी वाली सामान्य आवाज़ से बना रहे हैं")
        retry(lambda: asyncio.run(edge_tts.Communicate(text, cfg.get("voice", "hi-IN-SwaraNeural")).save(str(path))),
              tries=4, wait=30, log=log, what="voice (narrator)")
    if Path(path).stat().st_size < 1500:
        Path(path).unlink()
        raise RuntimeError("voice file empty")


SAY_AS = [(re.compile(r"Kahani\s*Manch\s*4\s*U", re.I), "कहानी मंच फॉर यू"),
          (re.compile(r"कहानी\s*मंच\s*4\s*[Uu]"), "कहानी मंच फॉर यू"),
          (re.compile(r"Kahani\s*4\s*U", re.I), "कहानी फॉर यू"),
          (re.compile(r"कहानी\s*4\s*[Uu]"), "कहानी फॉर यू"),
          (re.compile(r"(?<=\w)4U\b"), " फॉर यू")]


def speakable(text):
    """Fix words the Hindi voice reads wrongly (e.g. "4U" must be spoken "फॉर यू", not "चार यू")."""
    for pat, say in SAY_AS:
        text = pat.sub(say, text)
    return text


def narrate(text, path, cfg, log, cast=None, ids=()):
    path = Path(path)
    if path.exists():
        return
    text = speakable(text)
    parts = segments(text, list(ids), cast or {}) if cfg.get("character_voices", True) and cast else \
        [("narrator", text)]
    if len(parts) == 1:
        v, r, p = voice_for(parts[0][0], cfg, cast or {})
        _say(parts[0][1], v, r, p, path, cfg, log)
        return
    pieces = []
    for i, (who, line) in enumerate(parts):
        piece = path.with_name(f"{path.stem}_p{i:02d}.mp3")
        v, r, p = voice_for(who, cfg, cast)
        _say(line, v, r, p, piece, cfg, log)
        pieces.append(piece)
    args, chain = [], ""
    for i, piece in enumerate(pieces):
        args += ["-i", piece]
        chain += f"[{i}:a]aresample=24000,aformat=channel_layouts=mono,apad=pad_dur={GAP}[s{i}];"
    chain += "".join(f"[s{i}]" for i in range(len(pieces))) + f"concat=n={len(pieces)}:v=0:a=1[a]"
    run_ffmpeg(args + ["-filter_complex", chain, "-map", "[a]", "-c:a", "libmp3lame", "-b:a", "96k", path])
    for piece in pieces:
        piece.unlink(missing_ok=True)
