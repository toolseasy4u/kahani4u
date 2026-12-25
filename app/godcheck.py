"""Strict check of gods' pictures (dharmik videos). Owner, 21 Dec 2026: "sakht jaanch, galat picture lage hi nahi".

The vision model only DESCRIBES what it sees (one entry per figure: trunk? elephant ears? skin? crown? ...);
the rules below decide. Earlier the model itself judged the picture: it complained about shades of pink but let
Mata Parvati with a trunk through. A picture that cannot be checked counts as NOT ok.
"""
import json
import re


class CheckUnavailable(Exception):
    """The vision model gave no usable answer, so nobody can say if the picture is right."""


# kind: elephant / monkey / human face; skin: blue / other; who: man / woman / boy (what the picture must show)
TRAITS = {
    "ganesh": ("elephant", "other", None), "hanuman": ("monkey", "other", None), "anjana": ("monkey", "other", None),
    "shiv": ("human", "blue", "man"), "vishnu": ("human", "blue", "man"), "ram": ("human", "blue", "man"),
    "krishna_raja": ("human", "blue", "man"), "krishna": ("human", "blue", "boy"),
    "parvati": ("human", "other", "woman"), "sita": ("human", "other", "woman"),
    "yashoda": ("human", "other", "woman"), "shabri": ("human", "other", "woman"),
    "lakshman": ("human", "other", "man"), "narad": ("human", "other", "man"), "sudama": ("human", "other", "man"),
    "shravan": ("human", "other", "man"), "hiranyakashipu": ("human", "other", "man"),
    "kartikeya": ("human", "other", "boy"), "prahlad": ("human", "other", "boy"), "dhruv": ("human", "other", "boy"),
    "eklavya": ("human", "other", "boy"), "chandra": ("human", "other", "man"),
}  # surya (a face in the sky) and gilahari (a squirrel) are not human-like figures: not counted

QUESTION = (
    "Look very carefully at this illustration. List EVERY figure with a human-like body (people, gods, children, also "
    "small or background ones, and any with an elephant or monkey head), from left to right. Do NOT list ordinary "
    "animals (cow, bull, mouse, peacock, squirrel, four-legged elephant). Describe only what is really drawn, even if "
    "it looks strange. For each figure give:\n"
    '"trunk": true if an elephant trunk grows from the face, else false\n'
    '"elephant_ears": true if it has big elephant ears, else false\n'
    '"face": "elephant", "monkey" or "human" (a human face with a trunk or animal ears is still "human")\n'
    '"skin": "blue" or "other"\n'
    '"gender": "male" or "female"\n'
    '"age": "child" or "adult"\n'
    '"crown": true or false\n'
    '"moon_in_hair": true if a crescent moon is on the hair, else false\n'
    '"body_ok": false if there are extra or missing heads, faces or legs, or merged bodies, else true\n'
    'Also "photo": true if it looks like a real photograph instead of a drawing.\n'
    'Answer ONLY with JSON: {"photo": false, "figures": [{...}, {...}]}')


def _yes(v):
    return v is True or str(v).strip().lower() in ("true", "yes", "1")


def _low(v):
    return str(v or "").strip().lower()


def _candidates(answer):
    text = re.sub(r"```(?:json)?", "", answer or "")
    m = re.search(r"\{.*\}", text, re.S)
    if m:
        yield m.group(0), False
    # cut off in the middle (too many figures for the answer length): keep the complete figures only
    start = text.find("{")
    if start >= 0:
        body = text[start:]
        for end in [i for i, c in enumerate(body) if c == "}"][::-1]:
            yield body[:end + 1] + "]}", True
            yield body[:end + 1], True


def parse(answer):
    for cand, cut in _candidates(answer):
        try:
            js = json.loads(re.sub(r",\s*([\]}])", r"\1", cand))   # also forgive trailing commas
            figs = js["figures"]
            if isinstance(figs, list) and all(isinstance(f, dict) and "trunk" in f and "face" in f
                                                       for f in figs):
                js["_cut"] = cut
                return js
        except Exception:
            continue
    raise CheckUnavailable(f"AI जाँच का जवाब समझ नहीं आया: {str(answer)[:120]}")


def _fits(fig, cid):
    kind, skin, who = TRAITS[cid]
    if _low(fig.get("face")) != kind:
        return False
    if kind == "human" and (_low(fig.get("skin")) == "blue") != (skin == "blue"):
        return False
    female, child = _low(fig.get("gender")) == "female", _low(fig.get("age")) == "child"
    if who == "man" and (female or child) or who == "woman" and (not female or child) or who == "boy" and female:
        return False
    if cid == "krishna" and not child:
        return False
    return True


def _match(ids, figs):
    """Give every wanted character its own figure (simple bipartite matching). Returns the ids left without one."""
    taken = {}

    def give(cid, seen):
        for i, f in enumerate(figs):
            if i in seen or not _fits(f, cid):
                continue
            seen.add(i)
            if i not in taken or give(taken[i], seen):
                taken[i] = cid
                return True
        return False
    return [cid for cid in ids if not give(cid, set())]


def problems(js, ids, guest=False):
    """List of mistakes; empty = the picture may be used. `guest`: others are expected too (True or their description)."""
    figs, bad = js["figures"], []
    if not ids and not guest and figs:
        bad.append("someone is in the empty scenery")
    want = [c for c in ids if c in TRAITS]
    if _yes(js.get("photo")):
        bad.append("photo instead of a drawing")
    for f in figs:
        face, trunk, ears = _low(f.get("face")), _yes(f.get("trunk")), _yes(f.get("elephant_ears"))
        if face == "elephant":
            if not (trunk and ears):
                bad.append("Ganesh without a full elephant head")
        elif trunk or ears:
            bad.append("elephant trunk/ears on someone who is not Ganesh")
        if "body_ok" in f and _low(f["body_ok"]) in ("false", "no"):
            bad.append("broken body or face")
        if _yes(f.get("moon_in_hair")) and "shiv" not in want and "chandra" not in want and not guest:
            bad.append("Shiv's moon on someone else")
    missing = _match(want, figs)
    if missing:
        bad.append("missing or wrong look: " + ", ".join(missing))

    def count(test):
        return sum(1 for f in figs if test(f))
    kinds = [TRAITS[c] for c in want]
    if "elephant" not in str(guest).lower() and \
            count(lambda f: _low(f.get("face")) == "elephant") > sum(k[0] == "elephant" for k in kinds):
        bad.append("an extra Ganesh")
    if not guest:
        if count(lambda f: _low(f.get("skin")) == "blue") > sum(k[1] == "blue" for k in kinds):
            bad.append("an extra blue god")
        if count(lambda f: _low(f.get("face")) == "monkey") > sum(k[0] == "monkey" for k in kinds):
            bad.append("an extra Hanuman")
        if count(lambda f: _yes(f.get("crown"))) > len(ids):
            bad.append("an extra god or goddess (drawn twice)")
    return list(dict.fromkeys(bad))


def check(ask, ids, guest=False):
    """ask(question) -> answer text. One look, and a second one when two or more characters are together (that is
    where features get mixed up); every look must find nothing wrong."""
    for look in range(2 if len(ids) > 1 else 1):
        q = QUESTION if look == 0 else QUESTION + "\nLook at each nose, each pair of ears and each skin colour twice."
        try:
            js = parse(ask(q))
        except CheckUnavailable:
            js = parse(ask(q + "\nReturn valid JSON only, nothing else."))
        bad = problems(js, ids, guest)
        if js.get("_cut"):  # answer was cut off: some figures were not checked -> never pass, draw again
            bad = bad + ["AI answer was cut off"]
        if bad:
            return False, "; ".join(bad)
    return True, ""
