"""Text normalisation and inference helpers (pure functions, unit-tested)."""
from __future__ import annotations

import datetime as dt
import html as htmllib
import math
import re
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

SUMMARY_MAX = 300

# ------------------------------------------------------------------ text

_TAG = re.compile(r"<[^>]+>")
_BLOCK = re.compile(r"(?i)<\s*(br|/p|/div|/li|/h\d)\s*/?>")
_WS = re.compile(r"[ \t\r\f\v]+")


# WordPress page-builder shortcodes ("[et_pb_section fb_built=”1″ …]", "[/vc_row]", "[caption id=…]").
_SHORTCODE = re.compile(r"\[/?(?:[a-z]+(?:_[a-z0-9]+)+|caption|gallery|embed|audio|video|playlist|button)(?:\s[^\]]*)?/?\]", re.I)
_UNCLOSED_SHORTCODE = re.compile(r"\[/?[a-z]+(?:_[a-z0-9]+)+\s[^\]]*$", re.I)
_INVISIBLE = re.compile("[\u200b\u2060\ufeff\u00ad\ufffd]")


def strip_shortcodes(s: str) -> str:
    return _UNCLOSED_SHORTCODE.sub(" ", _SHORTCODE.sub("\n", s))


def unglue(s: str) -> str:
    """Put back the breaks some calendars lose: "HUTTO)December 13–236pm … Park.Admission"."""
    s = re.sub(r"(\d{1,2}\s?[-–]\s?\d{2})(\d{1,2}(?::\d{2})?\s?[ap]\.?m)", r"\1, \2", s)
    s = re.sub(r"\)(?=[A-Z][a-z])", ") ", s)
    s = re.sub(r"([a-z]{2}[.!?])(?=[A-Z][a-z]+\b(?!\.))", r"\1 ", s)
    s = re.sub(r"(\d[ap]m)(?=[A-Z])", r"\1 ", s)
    return s


# "Out of an abundance of caution, Luminations is canceled tonight, Dec. 7 …" left on every later date.
_STALE_NOTICE = re.compile(r"\b(cancell?ed|postponed|closed|rescheduled?)\b.{0,60}\b(tonight|today|this evening)\b|"
                           r"\b(tonight|today|this evening)\b.{0,60}\b(cancell?ed|postponed|closed)\b", re.I)


def drop_stale_notice(text: str) -> str:
    """Removes the paragraph of a one-day cancellation notice from a description used for many dates."""
    return "\n".join(ln for ln in text.split("\n") if not _STALE_NOTICE.search(ln))


_FULL_DATE = re.compile(r"\b(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.? \d{1,2}(?:st|nd|rd|th)?,? (20\d\d)\b", re.I)


def drop_past_years(text: str, year: int) -> str:
    """Some yearly events keep the texts of former years; everything from the first such date on is old."""
    lines = text.split("\n")
    for i, ln in enumerate(lines):
        if any(int(y) <= year - 2 for y in _FULL_DATE.findall(ln)):
            keep = [x for x in lines[:i] if not re.match(r"\W*(mon|tues|wednes|thurs|fri|satur|sun)days?\b", x, re.I)]
            return "\n".join(keep)
    return text


def tidy_text(s: Optional[str]) -> str:
    """Readable plain text from whatever a source delivered (HTML, shortcodes, glued lines)."""
    return _INVISIBLE.sub("", unglue(drop_stale_notice(strip_html(s))))


def strip_html(s: Optional[str]) -> str:
    if not s:
        return ""
    s = strip_shortcodes(s)
    s = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", " ", s)
    s = _BLOCK.sub("\n", s)
    s = _TAG.sub(" ", s)
    s = htmllib.unescape(htmllib.unescape(s)).replace("\xa0", " ")
    s = strip_shortcodes(s)  # again: some feeds escape the brackets or quotes
    lines = [_WS.sub(" ", ln).strip() for ln in s.split("\n")]
    return "\n".join(ln for ln in lines if ln).strip()


def one_line(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip()


def summarize(text: str, limit: int = SUMMARY_MAX) -> str:
    text = one_line(text)
    if len(text) <= limit:
        return text
    cut = text[: limit - 1]
    sp = cut.rfind(" ")
    if sp > limit * 0.6:
        cut = cut[:sp]
    return cut.rstrip(" ,.;:-") + "…"


def clean_title(s: str) -> str:
    return one_line(htmllib.unescape(htmllib.unescape(strip_html(s))))


def norm_tokens(s: str) -> List[str]:
    s = htmllib.unescape(s).lower().replace("&", " and ")
    s = re.sub(r"[’']", "", s)
    return [t for t in re.split(r"[^a-z0-9]+", s) if t]


_STOP = {"the", "a", "an", "of", "at", "and", "in", "for", "on", "with", "to", "park", "tx"}


def name_similar(a: str, b: str, threshold: float = 0.5) -> bool:
    """Token overlap ≥ threshold (relative to the shorter name) or containment."""
    na, nb = " ".join(norm_tokens(a)), " ".join(norm_tokens(b))
    if not na or not nb:
        return False
    if na in nb or nb in na:
        return True
    ta = set(norm_tokens(a)) - _STOP
    tb = set(norm_tokens(b)) - _STOP
    if not ta or not tb:
        return False
    return len(ta & tb) / min(len(ta), len(tb)) >= threshold


def jaccard(a: str, b: str) -> float:
    ta, tb = set(norm_tokens(a)), set(norm_tokens(b))
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / len(ta | tb)


def split_venue(name: str, address: str = "") -> Tuple[str, str]:
    """Separate a street address glued onto a venue name.

    "City Hall Trail - 1102 Lohmans Crossing Rd. Lakeway TX 78734" → ("City Hall Trail", "1102 Lohmans…")
    "16957 Lavonde Drive, Bee Cave, TX, 78738" → ("", "16957 Lavonde Drive, …"); "Lakeway TX 78734" → ("", …)
    """
    n = one_line(strip_html(name or ""))
    a = one_line(address or "")
    m = re.match(r"^(.*?)\s+[-–]\s+(\d.*)$", n)
    if m:
        return m.group(1).strip(" -"), a or m.group(2).strip()
    if re.match(r"^\d+\s+\S+", n) or re.match(r"^[A-Za-z .]+,?\s+(TX|Texas),?\s+\d{5}$", n):
        return "", a or n
    return n, a


# ------------------------------------------------------------------ geo

def haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


# ------------------------------------------------------------------ kid relevance

GLOBAL_EXCLUDE = [
    r"adults? only", r"\b(18|21)\s*\+", r"\bfor adults\b", r"\badults?\b(?! and (kids|children|families))",
    r"book club", r"\byoga\b", r"\besl\b", r"talk time", r"\btax(es)?\b", r"\bjobs?\b", r"\bresume\b",
    r"\bcouncil\b", r"\bmeeting\b", r"\brecycling\b", r"\bseniors?\b", r"\b(50|55|60|65)\s*\+",
    r"\bmedicare\b", r"\bboard of\b", r"\bcommission\b", r"\bwork session\b", r"\bhearing\b",
    r"\bwine\b", r"\bbeer\b", r"\bhappy hour\b", r"\bmah ?jongg?\b", r"\bbridge club\b",
    r"\bcitizenship\b", r"\bgenealogy\b", r"\bpracti(que|c)mos\b", r"\bconversation (cafe|group)\b",
    r"\bcomputaci[oó]n\b", r"\bdementia\b", r"\bcaregiver support\b", r"\bblood drive\b",
    r"\bclosed\b", r"\bpoker\b", r"\bbingo\b(?!.*(kid|family))",
]
GLOBAL_INCLUDE = [
    r"\bkids?\b", r"\bchild(ren)?('?s)?\b", r"\bfamil(y|ies)\b", r"\btoddlers?\b", r"\bbab(y|ies)\b",
    r"story ?times?\b", r"\bpreschool(ers)?\b", r"\bteens?\b", r"\btweens?\b", r"\byouth\b", r"\blego",
    r"\bpuppets?\b", r"\bhomeschool", r"\bjuniors?\b", r"\blittle ones\b", r"\bgrades? ?(k|\d)",
    r"\bages? ?\d", r"\bpre-?k\b", r"\blapsit\b", r"\bplaygroup\b", r"\bplay ?date\b", r"\bsanta\b",
    r"\begg hunt\b", r"\bkinder", r"\bminecraft\b", r"\bpajama\b", r"\bsensory\b", r"\bstorybook\b",
    r"\bjr\.?\b", r"\bboys? and girls?\b", r"\bdaddy\b", r"\bmommy\b", r"\bmother ?(and|&) ?son\b",
    r"\b(1000|1,000) books\b", r"\bnoon year", r"\bshrinky dink", r"\bpaddington\b", r"\bsplash\b", r"\btrick or treat\b", r"\bbouncy?\b", r"\bpetting\b",
]
DESC_INCLUDE = [
    r"\bfor (kids|children|families|toddlers|babies|preschoolers|teens|tweens)\b",
    r"\b(children|kids) (ages?|of all ages|and (their )?(caregivers|families|parents|grown-?ups))",
    r"\bages? \d+ ?(-|–|to) ?\d+\b", r"\ball ages\b", r"\bfamily[- ]friendly\b", r"\bstory ?time\b",
    r"\b(babies|toddlers|preschoolers)\b",
]


# Not an outing for families (applies to every source, even audience-filtered ones).
NON_OUTING = [
    r"\bstudy hall\b", r"\btutor(ing|s)?\b", r"\bhomework help\b", r"\bcpr\b",
    r"\bp?sat\W+(prep|practice|test|exam|bootcamp|boot camp|strateg|math|reading)|\b(practice|digital) p?sat\b|\bpsat\b|\bact prep\b", r"\bcollege (prep|application|essay)", r"\bjob\b|\bresume\b|\binternship\b",
    r"\breading (challenge|program)\b.*\b(ends|begins|starts|kicks off)\b|\b(ends|begins|starts) today\b",
    r"\breading challenge\b", r"\bvolunteer (orientation|training|meeting)\b", r"\badvisory (board|council)\b",
    r"\b(closing|closes|closed) early\b", r"\b(library|libraries|center|branch|city hall|offices?|facilit(y|ies))\b.{0,20}\b(closing|closes|closed|opens late)\b", r"^\W*end of\b", r"\bexhibit(ion)? (closes|ends)\b", r"\blast day of\b",
]
KID_WORDS = r"\b(toddlers?|kids?|child(ren)?|famil(y|ies)|bab(y|ies)|young|preschool(ers)?|storytime|story time|tots?|little|mini|parent|grown-?up)\b"


def is_non_outing(title: str) -> bool:
    """Study halls, tutoring, certifications, reading-challenge notices and adult/teen yoga."""
    if _any(NON_OUTING, title):
        return True
    if re.search(r"\b(yoga|first aid|certification)\b", title, re.I) and not re.search(KID_WORDS, title, re.I):
        return True
    return False


def _any(patterns: Iterable[str], text: str) -> bool:
    return any(re.search(p, text, re.I) for p in patterns)


def is_kid_relevant(title: str, text: str = "", categories: Sequence[str] = (), kid_cfg: Optional[Dict[str, Any]] = None,
                    age_text: str = "") -> bool:
    cfg = kid_cfg or {}
    cats = [c.lower() for c in categories]
    head = " ".join([title, " ".join(categories)])
    for c in cats:
        if c in [x.lower() for x in cfg.get("excludeCategories", [])]:
            return False
    if _any(cfg.get("exclude", []), head) or _any(GLOBAL_EXCLUDE, title):
        # "Family Yoga", "Kids Book Club" etc. stay if they explicitly target kids
        if not (_any(GLOBAL_INCLUDE, title) and not re.search(r"adults? only|\b(18|21)\s*\+", title, re.I)):
            return False
    for c in cats:
        if c in [x.lower() for x in cfg.get("includeCategories", [])]:
            return True
    if cfg.get("mode") == "all":
        return True
    if _any(cfg.get("include", []), head) or _any(GLOBAL_INCLUDE, head + " " + age_text):
        return True
    if cfg.get("descriptionMatch", True) and _any(DESC_INCLUDE, text):
        return True
    return False


# ------------------------------------------------------------------ ages

def _cap(m: int) -> int:
    return max(0, min(216, m))


def _grade_months(g: str) -> int:
    g = g.lower().strip()
    if g in ("k", "kinder", "kindergarten"):
        return 60
    if g in ("pre-k", "prek", "pk"):
        return 48
    return (int(g) + 5) * 12


# Ages that only belong to a ticket price ("$20 ages 3-12", "2 and under free") say nothing about who the event is for.
_N = r"(?:ages?\s*)?\d{1,2}(?:\s*(?:-|to)\s*\d{1,2}|\s*\+)?(?:\s*(?:months?|years?|yrs?))?(?:\s*(?:and|&)\s*(?:under|younger|up|older|over))?"
_TICKET_AGES = re.compile(
    r"\$\s?\d[\d.,]*\s*(?:for\s+|per\s+|/\s*)?(?:(?:kids|children|child|youth)\s*)?\(?(?:ages?\s*" + _N + r"|under\s+\d{1,2})\)?"
    r"|(?:kids\s+|children\s+)?(?:" + _N + r"|under\s+(?:age\s+)?\d{1,2}(?:\s*(?:months?|years?))?)\)?\s*(?:are\s+|get\s+in\s+|for\s+|:\s*)?(?:free\b|\$\s?\d[\d.]*)"
    r"|\bfree\s+(?:for\s+)?(?:(?:kids|children)\s+)?(?:" + _N + r"|under\s+\d{1,2})(?=\s*(?:[.,;)]|$))", re.I)


_WORD_NUM = {w: i + 1 for i, w in enumerate("one two three four five six seven eight nine ten eleven twelve".split())}
_AGE_WORDS = re.compile(r"\b(ages? )(" + "|".join(_WORD_NUM) + r")\b")


def recommended_ages(text: str) -> Optional[Tuple[Optional[int], Optional[int]]]:
    """"Recommended for ages 3 and up": more telling than a calendar's all-ages tag."""
    m = re.search(r"\b(?:recommended|best|suggested|intended|appropriate|designed) (?:for|ages?)\b[^.!?]{0,60}", text, re.I)
    return parse_ages(m.group(0), keywords=False) if m else None


def parse_ages(text: str, keywords: bool = True) -> Optional[Tuple[Optional[int], Optional[int]]]:
    """Return (minMonths, maxMonths) or None when nothing reliable is found.
    ``keywords=False`` only accepts explicit numbers/grades (no "babies", "teens" …)."""
    if not text:
        return None
    t = _TICKET_AGES.sub(" ", text.lower().replace("–", "-").replace("—", "-"))
    t = _AGE_WORDS.sub(lambda m: m.group(1) + str(_WORD_NUM[m.group(2)]), t)
    m = re.search(r"\bunder (\d{1,2}) months?\b", t)
    if m:
        return 0, _cap(int(m.group(1)))
    m = re.search(r"(\d{1,2})\s*(?:-|to)\s*(\d{1,2})\s*(?:months?|mos?)\b", t)
    if m:
        return _cap(int(m.group(1))), _cap(int(m.group(2)))
    m = re.search(r"(?:birth|newborns?|0)\s*(?:-|to)\s*(\d{1,2})\s*(?:years?|yrs?)", t)
    if m:
        return 0, _cap(int(m.group(1)) * 12 + 11)
    m = re.search(r"\bgrades?\s*(k|pre-?k|\d{1,2})(?:st|nd|rd|th)?\s*(?:-|to|through|and)\s*(\d{1,2})(?:st|nd|rd|th)?\b", t)
    if m:
        lo = _grade_months(m.group(1))
        hi = (int(m.group(2)) + 6) * 12 + 11
        return _cap(lo), _cap(hi)
    m = re.search(r"\bages?\s*(\d{1,2})\s*(?:-|to|through)\s*(\d{1,2})\b", t) or \
        re.search(r"\b(\d{1,2})\s*(?:-|to)\s*(\d{1,2})\s*(?:years?|yrs?|year-olds?|y/?o)\b", t) or \
        re.search(r"\(\s*(\d{1,2})\s*-\s*(\d{1,2})\s*\)", t)
    if m:
        lo, hi = int(m.group(1)), int(m.group(2))
        if lo <= hi <= 18:
            return _cap(lo * 12), _cap(hi * 12 + 11)
    m = re.search(r"\bages?\s*(\d{1,2})\s*(?:\+|and (?:up|older|over))", t) or \
        re.search(r"\b(\d{1,2})\s*(?:\+|and (?:up|older))\s*(?:years?)?", t)
    if m and int(m.group(1)) <= 17:
        return _cap(int(m.group(1)) * 12), None
    m = re.search(r"\bages?\s*(\d{1,2})\s*(?:and|&) under\b|\bunder (?:age )?(\d{1,2})\b", t)
    if m:
        n = int(m.group(1) or m.group(2))
        if n <= 18:
            return 0, _cap(n * 12 - 1)
    if not keywords:
        return None
    if re.search(r"\b(bab(y|ies)|infants?|birth) (thru|through|to|-) ?pre-?(k|school)", t):
        return 0, 71
    if re.search(r"\bearly elementary\b", t):
        return 60, 107
    if re.search(r"\bbab(y|ies)\b|\blapsit\b|\binfants?\b|books and babies", t):
        return (0, 36) if re.search(r"\btoddlers?\b", t) else (0, 12)
    if re.search(r"\btoddler", t):
        return 12, 36
    if re.search(r"\bpre-?school(ers)?\b|\bpre-?k\b", t):
        return 36, 71
    if re.search(r"\btweens?\b", t):
        return 108, 155
    if re.search(r"\bteens?\b", t):
        return 156, 216
    return None


ALL_AGES = {"minMonths": 0, "maxMonths": 216}
_ALL_AGES = (r"\ball[- ]ages\b|\b(people|kids|children|guests|visitors|families) of all ages\b|\bfamily[- ](friendly|fun)\b|"
             r"\b(the |entire |whole )+family\b|\bfor families\b|\bfun for everyone\b|\bkids of all ages\b")


def mentions_all_ages(text: str) -> bool:
    return re.search(_ALL_AGES, text or "", re.I) is not None


def typical_event_ages(title: str, categories: Sequence[str]) -> Optional[Dict[str, int]]:
    """Usual audience of a kind of event whose listing names none; None when it really varies.
    Marked ``agesEstimated`` in the bundle so the app can say so."""
    cats = set(categories)
    if re.search(r"\bhomeschool\b", title, re.I):
        return {"minMonths": 60, "maxMonths": 216}
    if re.search(r"\blego|\bpok[eé]mon", title, re.I):
        return {"minMonths": 60, "maxMonths": 155}
    if "sports" in cats and re.search(r"\b(vs\.?|home games?|game|hockey|spurs|stars|lovb|monster trucks|race|run|dash|5k)\b", title, re.I):
        return dict(ALL_AGES)  # spectator sports and community runs
    if "classes" in cats or "performance" in cats:
        return None
    if "playgroup" in cats:
        return {"minMonths": 0, "maxMonths": 71}
    if "storytime" in cats:
        return {"minMonths": 0, "maxMonths": 95}
    if cats & {"market", "festival", "holiday", "freeDay", "music"}:
        return dict(ALL_AGES)
    return None


def typical_place_ages(categories: Sequence[str]) -> Optional[Dict[str, int]]:
    """Usual ages for a kind of place (playgrounds are built for 2–12; parks and libraries suit everyone)."""
    kid = {"playground", "splashPad", "indoorPlay"}
    everyone = {"park", "nature", "trail", "garden", "farm", "zoo", "aquarium", "museum", "library", "pool", "waterPark",
                "recCenter", "attraction", "landmark"}
    if categories and categories[0] in kid:
        return {"minMonths": 12, "maxMonths": 155}
    if everyone & set(categories):
        return dict(ALL_AGES)
    if kid & set(categories):
        return {"minMonths": 12, "maxMonths": 155}
    if "sports" in categories:
        return {"minMonths": 60, "maxMonths": 216}
    return None


# ------------------------------------------------------------------ price

def parse_price(cost: str = "", text: str = "", default_free: Optional[bool] = None) -> Dict[str, Any]:
    c = (cost or "").strip()
    cl = c.lower()
    if c:
        if re.search(r"\bfree\b|no cost|no charge", cl) and "$" not in c:
            return {"isFree": True}
        nums = [float(x.replace(",", "")) for x in re.findall(r"\$\s*(\d[\d,]*(?:\.\d+)?)", c)]
        if not nums:
            nums = [float(x) for x in re.findall(r"^\s*(\d+(?:\.\d+)?)\s*$", c)]
        if nums:
            lo, hi = min(nums), max(nums)
            if hi == 0:
                return {"isFree": True}
            p: Dict[str, Any] = {"isFree": False, "minUSD": lo}
            if hi > lo:
                p["maxUSD"] = hi
            return p
        if re.search(r"\bfree\b", cl):
            return {"isFree": True}
    tl = (text or "").lower()
    if re.search(r"\b(this|the) (event|program|class) is free\b|\bfree (event|admission|and open to the public|of charge)\b|\bfree!|\bno cost\b|\bfree for (all|kids|children|families)\b|"
                 r"\b(admission|entry|attendance) is free\b(?! (for|with|to) )|\bfree to attend\b|\ba free, |"
                 r"\bfree (first|second|third|fourth|fifth) (sun|mon|tues|wednes|thurs|fri|satur)day\b", tl):
        return {"isFree": True}
    if default_free is True and not re.search(r"\$\s*\d", tl):
        return {"isFree": True}
    m = re.findall(r"\$\s*(\d[\d,]*(?:\.\d+)?)", tl)
    if m and default_free is not True:
        nums = [float(x.replace(",", "")) for x in m]
        p = {"isFree": False, "minUSD": min(nums)}
        if max(nums) > min(nums):
            p["maxUSD"] = max(nums)
        return p
    return {"isFree": bool(default_free)}


# ------------------------------------------------------------------ setting / registration

_OUT = r"\b(outdoors?|outside|park|garden|trail|hike|nature walk|pool|splash|lake|amphitheater|creek|zoo|farm|picnic|5k|fun run|parade|egg hunt|under the stars|field)\b"
_IN = r"\b(indoors?|inside|library|branch|museum|gym|auditorium|meeting room|community room|theater|theatre|studio|classroom|center)\b"


def infer_setting(text: str, default: Optional[str] = None) -> str:
    t = text.lower()
    if re.search(r"\b(outdoors?|outside)\b", t) and re.search(r"\b(indoors?|inside)\b", t):
        return "mixed"
    if re.search(r"\b(outdoors?|outside|in the park|on the lawn|amphitheater)\b", t):
        return "outdoor"
    if default:
        return default
    if re.search(_OUT, t):
        return "outdoor"
    if re.search(_IN, t):
        return "indoor"
    return "mixed"


def infer_registration(text: str) -> str:
    t = text.lower()
    if re.search(r"registration (is )?(required|needed|necessary)|registration is required|must register|"
                 r"pre-?registration|tickets? (are )?required|reservations? (are )?required|registration opens|"
                 r"register (online |here |now |at |in advance|to attend|by)|space is limited.{0,40}register|sign[- ]up (is )?required", t):
        return "required"
    if re.search(r"registration (is )?(recommended|encouraged|suggested)|rsvp|limited (space|seating|capacity)|"
                 r"space is limited|first[- ]come|tickets? (will be )?(given|handed) out|arrive early", t):
        return "recommended"
    return "none"


_NO_SIGNUP = re.compile(r"\bno (registration|tickets?|rsvp|reservations?|sign[- ]?up)\b|\b(registration|tickets?|reservations?) (is |are )?not (required|needed|necessary)|"
                        r"\bdrop[- ]?ins?\b|\bwalk[- ]?ins? (are )?(welcome|only)", re.I)
_TICKETED = re.compile(r"\b(needs?|must have|requires?) (a |their own )?tickets?\b|\bticketed\b|\btickets? (is |are )?(required|sold online)\b|"
                       r"\bone ticket per\b|\btimed entry\b|\bper-?vehicle ticket|\bcamp\b.{0,60}\bregister", re.I)
_MAYBE_TICKET = re.compile(r"\btickets? may be (required|needed)\b|\badvance tickets\b", re.I)


def registration_policy(current: str, text: str) -> Tuple[str, bool]:
    """(policy, stated). "none" without words saying so only means nobody mentions registration."""
    if current == "required":
        return current, True
    if _NO_SIGNUP.search(text) and not _TICKETED.search(text):
        return ("none" if current == "none" else current), True
    if _TICKETED.search(text):
        return "required", True
    if current == "recommended" or _MAYBE_TICKET.search(text):
        return "recommended", True
    return "none", False


_MON = {m: i + 1 for i, m in enumerate("jan feb mar apr may jun jul aug sep oct nov dec".split())}
_DATE_LIST = r"(?:(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.? \d{1,2}|\d{1,2})"


def closed_dates(text: str, first: dt.date, last: dt.date) -> List[str]:
    """Days a run says it is closed: "closed Christmas Day", "closed Dec 24, 25, 31 and Jan 1", "closed Dec 24–25"."""
    out = set()

    def add(month: int, day: int) -> None:
        for y in range(first.year, last.year + 1):
            try:
                d = dt.date(y, month, day)
            except ValueError:
                continue
            if first <= d <= last:
                out.add(d)

    for m in re.finditer(r"\bclosed (?:on )?([^.;)]*)", text, re.I):
        part = m.group(1).lower().replace("–", "-").replace("—", "-")
        for name, md in (("christmas eve", (12, 24)), ("christmas day", (12, 25)), ("new year's eve", (12, 31)), ("new year's day", (1, 1))):
            if name in part.replace("’", "'"):
                add(*md)
        lead = re.match(r"\s*" + _DATE_LIST + r"(?:\s*(?:,|and|&|-|, and)\s*" + _DATE_LIST + r")*", part)
        if not lead or not re.match(r"\s*[a-z]", part):
            continue
        month, prev, dash = None, None, False
        for tok in re.findall(r"[a-z]{3,}|\d{1,2}|-", lead.group(0)):
            if tok == "-":
                dash = True
            elif tok[:3] in _MON:
                month = _MON[tok[:3]]
            elif tok.isdigit() and month:
                n = int(tok)
                if dash and prev and prev[0] == month:
                    for k in range(prev[1] + 1, n):
                        add(month, k)
                add(month, n)
                prev, dash = (month, n), False
    return [d.isoformat() for d in sorted(out)]


_SELECT = re.compile(r"\b(select(ed)?|scheduled|certain) (dates|days|evenings|nights|weekends|operating days)\b|\bcheck the (\w+ )?(calendar|date)\b|\bnights a week\b", re.I)


_RANGE = re.compile(r"(\d{1,2})(?::(\d{2}))?\s*([ap]\.?m\.?)?\s*[-–—]\s*(?:(\d{1,2})(?::(\d{2}))?\s*([ap]\.?m\.?)|(midnight|noon))", re.I)
_FROM = re.compile(r"\b(?:from|gates open|doors open|opens?|starts?)(?: at)? (\d{1,2})(?::(\d{2}))?\s*([ap])\.?m", re.I)


def daily_hours(text: str) -> Tuple[Optional[Dict[str, str]], List[str]]:
    """Daily hours a run states ("5–10 p.m. every night", "from 6 p.m. nightly") and the parts of the day it covers.
    Hours that differ between days are left out rather than simplified."""
    def mins(h: str, m: Optional[str], ap: str) -> int:
        return (int(h) % 12 + (12 if ap.lower().startswith("p") else 0)) * 60 + int(m or 0)

    def hhmm(n: int) -> str:
        return "%02d:%02d" % (n // 60 % 24, n % 60)

    ranges = []
    for m in _RANGE.finditer(text):
        h1, m1, a1, h2, m2, a2, word = m.groups()
        if not 1 <= int(h1) <= 12:
            continue
        end = (1440 if word.lower() == "midnight" else 720) if word else mins(h2, m2, a2)
        start = mins(h1, m1, a1 or a2 or "p")
        if not a1 and start >= end:
            start = (start + 720) % 1440
        if start < end:
            ranges.append((start, end))
    vary = len(set(ranges)) > 1 or re.search(r"\bhours vary\b", text, re.I)
    if ranges and not vary:
        start, end = ranges[0]
        parts = [p for p, lo, hi in (("morning", 0, 720), ("afternoon", 720, 1020), ("evening", 1020, 1440)) if start < hi and end > lo]
        return {"open": hhmm(start), "close": hhmm(end)}, parts
    f = _FROM.search(text)
    if f and not ranges:
        start = mins(f.group(1), f.group(2), f.group(3))
        return {"open": hhmm(start)}, ["evening"] if start >= 1020 else []
    if not ranges and re.search(r"\bnightly\b|\bevery (night|evening)\b|\bdusk\b", text, re.I):
        return None, ["evening"]
    return None, []


def stated_months(text: str) -> Optional[Tuple[int, int]]:
    """"children 0–36 months": more exact than a word like "Baby" in the title."""
    m = re.search(r"\b(\d{1,2})\s*(?:-|–|—|to)\s*(\d{1,2})\s*(?:months|mos?)\b", text, re.I)
    return (int(m.group(1)), int(m.group(2))) if m and int(m.group(1)) < int(m.group(2)) else None


def on_select_dates(text: str) -> bool:
    return _SELECT.search(text) is not None


# ------------------------------------------------------------------ categories

CATEGORY_RULES: List[Tuple[str, str]] = [
    ("storytime", r"story ?times?|toddler ?time|baby ?time|\bstories\b|books? (and|&) bab|lapsit|read(ing)? (aloud|to)|\bstorybook|1,?000 books"),
    ("freeDay", r"free (first|day|admission|entry|museum)|community (day|night|access)|free (sunday|saturday|tuesday|wednesday|thursday)"),
    ("holiday", r"trail of lights|holiday lights|luminations|light (show|parade)|christmas|holiday|halloween|easter|egg hunt|thanksgiving|new year|hanukk?ah|kwanzaa|lunar new|santa|valentine|"
                r"july 4|fourth of july|independence day|d[ií]a de (los )?muertos|diwali|st\.? patrick|mardi gras|juneteenth|winter break|spring break|trick or treat|gingerbread"),
    ("festival", r"festival|\bfair\b|celebrat|parade|block party|\bfiesta\b|carnival|fest\b"),
    ("sensoryFriendly", r"sensory|autism|inclusive|adaptive|special needs|neurodiverse|\baac\b"),
    ("performance", r"theat(er|re)|puppet|\bshow\b|magic|performance|musical|concert|ballet|nutcracker|circus|movie|film|screening|comedy"),
    ("music", r"music|sing|song|symphony|\bdance|drum|orchestra|\bband\b|jam\b|rhythm|ukulele|piano"),
    ("stem", r"\blego|stem\b|steam\b|science|robot|coding|\bcode\b|engineer|\btech|math|minecraft|3d print|makerspace|chess|"
             r"experiment|space|astronom|dinosaur|chemistry|physics|video game"),
    ("artsCrafts", r"craft|\bart\b|\barts\b|paint|draw|making|maker|crafternoon|sculpt|clay|collage|create|diy|origami|bead"),
    ("nature", r"nature|garden|bird|wildlife|hike|trail|plant|bug|insect|animal|butterfl|tree|outdoor|star ?gaz|seed|wildflower|bat\b|bats\b"),
    ("playgroup", r"(preschool|toddler|baby|babies) play\b|playgroup|play group|play ?time|play ?date|social hour|stay (and|&) play|open play|free play|baby social|meet ?up"),
    ("sports", r"sport|soccer|basketball|baseball|\brun\b|5k|swim|skate|fitness|tennis|golf|martial|karate|yoga|bike|climb|tumbl|gymnast"),
    ("market", r"market|flea|bazaar"),
    ("classes", r"class(es)?\b|workshop|camp\b|lesson|clinic|program|lab\b|club\b|academy|homeschool|tutor|homework"),
    ("outdoorAdventure", r"adventure|kayak|canoe|camping|fishing|geocach|scavenger"),
]


def classify(title: str, text: str = "", categories: Sequence[str] = ()) -> List[str]:
    head = (title + " " + " ".join(categories)).lower()
    found: List[str] = []
    for cat, rx in CATEGORY_RULES:
        if re.search(rx, head):
            found.append(cat)
    if not found:
        body = text.lower()[:400]
        for cat, rx in CATEGORY_RULES:
            if cat in ("storytime", "holiday", "festival", "sensoryFriendly", "freeDay") and re.search(rx, body):
                found.append(cat)
                break
    if not found:
        found = ["other"]
    return found[:3]


RECURRING_HINT = r"story ?time|playgroup|play group|books? (and|&) babies|lego lab|music (and|&) movement|early literacy|lapsit|" \
                 r"baby social|homeschool|tween|teen (time|zone|hangout)|crafternoon|open play|weekly|every (mon|tues|wednes|thurs|fri|satur|sun)day"


def looks_recurring(title: str, text: str = "") -> bool:
    return re.search(RECURRING_HINT, (title + " " + text[:200]).lower()) is not None


# ------------------------------------------------------------------ translation (glossary)

# Chinese transliterations of local place names. Place and city names stay in English everywhere
# (user request), so Chinese text containing these is rejected (e.g. stale cached translations).
TRANSLITERATIONS = [
    "奥斯汀", "普夫卢格维尔", "朗德罗克", "赫托", "乔治敦", "泰勒", "韦尔斯布兰奇", "马诺", "埃尔金", "锡达帕克",
    "利安德", "利伯蒂希尔", "拉戈维斯塔", "莱克韦", "比凯夫", "西湖山", "德里平斯普林斯", "布达", "凯尔", "圣马科斯",
    "齐尔克", "巴顿泉", "特拉维斯", "伯德·约翰逊", "卡拉哈里", "布洛克", "吉勒兰", "布拉希溪", "圣加布里埃尔", "汉密尔顿",
    "麦金尼", "梅菲尔德", "皮斯", "拉姆齐", "乌姆劳夫", "韦斯特班克",
]


def has_transliteration(text: str) -> bool:
    return any(t in (text or "") for t in TRANSLITERATIONS)

def translate_title(title: str, glossary: Dict[str, Any]) -> Optional[str]:
    """Exact phrase match, then full-title regex templates. Never guesses partial translations."""
    key = " ".join(norm_tokens(title))
    exact = glossary.get("_exact_norm")
    if exact is None:
        exact = {" ".join(norm_tokens(k)): v for k, v in glossary.get("exact", {}).items()}
        glossary["_exact_norm"] = exact
    if key in exact:
        return exact[key]
    for rule in glossary.get("patterns", []):
        m = re.fullmatch(rule["re"], title.strip(), re.I)
        if m:
            out = rule["zh"]
            for i, g in enumerate(m.groups(), 1):
                g = (g or "").strip()
                gz = exact.get(" ".join(norm_tokens(g)), g)
                out = out.replace("{%d}" % i, gz)
            return out.replace("  ", " ").strip()
    return None
