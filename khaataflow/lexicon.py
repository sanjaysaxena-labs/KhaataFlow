"""Hinglish lexicon: number words, fractions, trade units, fillers, corrections.

Spelling varies wildly in Roman-script Hindi, so common variants are listed.
Anything not listed is fuzzy-matched in parser.py and FLAGGED (never silent).
"""
from __future__ import annotations

from fractions import Fraction

_BASE = {
    "zero": 0, "ek": 1, "do": 2, "teen": 3, "char": 4, "paanch": 5, "chhe": 6, "saat": 7,
    "aath": 8, "nau": 9, "das": 10, "gyarah": 11, "barah": 12, "terah": 13, "chaudah": 14,
    "pandrah": 15, "solah": 16, "satrah": 17, "atharah": 18, "unnis": 19, "bees": 20,
    "ikkis": 21, "baees": 22, "teis": 23, "chaubis": 24, "pachchis": 25, "chhabbis": 26,
    "sattais": 27, "atthais": 28, "untis": 29, "tees": 30, "ikatis": 31, "battis": 32,
    "taintis": 33, "chauntis": 34, "paintis": 35, "chhattis": 36, "saintis": 37,
    "adtis": 38, "unchalis": 39, "chalis": 40, "iktalis": 41, "bayalis": 42,
    "taintalis": 43, "chauvalis": 44, "paintalis": 45, "chhiyalis": 46, "saintalis": 47,
    "adtalis": 48, "unchas": 49, "pachas": 50, "ikyavan": 51, "bavan": 52, "tirpan": 53,
    "chauvan": 54, "pachpan": 55, "chhappan": 56, "sattavan": 57, "atthavan": 58,
    "unsath": 59, "saath": 60, "iksath": 61, "baasath": 62, "tirsath": 63, "chausath": 64,
    "painsath": 65, "chhiyasath": 66, "sadsath": 67, "adsath": 68, "unhattar": 69,
    "sattar": 70, "ikhattar": 71, "bahattar": 72, "tihattar": 73, "chauhattar": 74,
    "pachhattar": 75, "chhihattar": 76, "sattahattar": 77, "athhattar": 78, "unyasi": 79,
    "assi": 80, "ikyasi": 81, "bayasi": 82, "tirasi": 83, "chaurasi": 84, "pachasi": 85,
    "chhiyasi": 86, "sattasi": 87, "atthasi": 88, "nawasi": 89, "nabbe": 90,
    "ikyanave": 91, "bannave": 92, "tiranave": 93, "chauranave": 94, "pachanave": 95,
    "chhiyanave": 96, "sattanave": 97, "atthanave": 98, "ninyanave": 99,
}
_VARIANTS = {
    "aik": 1, "ik": 1, "dho": 2, "tin": 3, "teen": 3, "chaar": 4, "chaar": 4, "char": 4,
    "panch": 5, "paach": 5, "pach": 5, "paanch": 5, "chhah": 6, "chhe": 6, "che": 6, "chheh": 6,
    "chhey": 6, "sat": 7, "aat": 8, "ath": 8, "nao": 9, "dus": 10, "daas": 10, "gyaarah": 11,
    "baarah": 12, "tera": 13, "chaudha": 14, "pandra": 15, "pandhrah": 15, "sola": 16,
    "satra": 17, "athara": 18, "unnees": 19, "bis": 20, "bees": 20, "pachis": 25, "pachees": 25,
    "pachchees": 25, "tis": 30, "chalees": 40, "pachaas": 50, "pachaash": 50, "pachas": 50,
    "sath": 60, "sattar": 70, "assee": 80, "nabbey": 90,
    # English code-switching
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
    "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "fifteen": 15, "twenty": 20,
    "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80,
    "ninety": 90,
}
NUMBER_WORDS: dict[str, int] = {**_BASE, **_VARIANTS}
# context-dependent: only a number if directly followed by a unit
AMBIG_NUM = {"saath": 60, "sath": 60, "tin": 3}
for _k in AMBIG_NUM:
    NUMBER_WORDS.pop(_k, None)

MULTIPLIERS = {"sau": 100, "so": 100, "hundred": 100, "hazaar": 1000, "hazar": 1000, "thousand": 1000}

FRACTIONS = {  # standalone values
    "aadha": Fraction(1, 2), "aadhi": Fraction(1, 2), "adha": Fraction(1, 2), "adhi": Fraction(1, 2),
    "half": Fraction(1, 2), "dedh": Fraction(3, 2), "derh": Fraction(3, 2),
    "dhai": Fraction(5, 2), "dhaai": Fraction(5, 2), "adhai": Fraction(5, 2),
}
MODIFIERS = {  # apply to the following number
    "sawa": Fraction(1, 4), "saade": Fraction(1, 2), "sade": Fraction(1, 2), "paune": Fraction(-1, 4),
}

# alias -> canonical unit candidates, in preference order. "@base" = SKU's own base unit.
UNIT_ALIASES: dict[str, tuple[str, ...]] = {
    "peti": ("carton",), "petti": ("carton",), "paiti": ("carton",), "carton": ("carton",),
    "cartoon": ("carton",), "ctn": ("carton",), "case": ("carton",),
    "dozen": ("dozen",), "darjan": ("dozen",), "dzn": ("dozen",), "darzan": ("dozen",),
    "bori": ("bori", "bag"), "boree": ("bori", "bag"), "bora": ("bori", "bag"),
    "katta": ("bori", "bag"), "kata": ("bori", "bag"), "sack": ("bori", "bag"),
    "bag": ("bag", "bori"), "bags": ("bag", "bori"),
    "tin": ("tin",), "dabba": ("tin", "carton"), "dibba": ("tin", "carton"),
    "kg": ("kg",), "kilo": ("kg",), "kilogram": ("kg",), "kgs": ("kg",),
    "quintal": ("quintal",), "qtl": ("quintal",), "kwintal": ("quintal",),
    "packet": ("packet", "pouch"), "pkt": ("packet", "pouch"), "pack": ("packet", "pouch"),
    "packets": ("packet", "pouch"), "pouch": ("pouch", "packet"),
    "piece": ("@base",), "pieces": ("@base",), "pcs": ("@base",), "pc": ("@base",), "nag": ("@base",),
}

UNIT_SPOKEN = {"carton": "peti", "bori": "bori", "dozen": "dozen", "packet": "packet",
               "pouch": "pouch", "tin": "tin", "bag": "bag", "kg": "kilo", "quintal": "quintal"}

CORRECTION_MARKERS = {"nahi", "nahin", "nai", "no", "matlab", "sorry", "ruko", "wait", "actually",
                      "galat", "maaf", "oops"}
CONNECTORS = {"aur", "and", "plus", "or", "tatha"}
VERBISH = {"kar", "karo", "likh", "likho", "de", "dena", "bhej", "bhejo", "laga", "lagao", "jod", "jodo",
           "check", "dekh", "dekho", "bol", "bolo", "daal", "daalo", "kardo"}
FILLERS = {
    "bhaiya", "bhai", "sir", "madam", "please", "plz", "pls", "ji", "haan", "han", "hanji", "umm", "um",
    "uh", "uhh", "hmm", "mm", "toh", "to", "wo", "woh", "ye", "yeh", "ka", "ke", "ki", "ko", "se", "mein",
    "me", "mai", "men", "hai", "hain", "tha", "the", "thi", "hua", "hue", "hui", "gaya", "gaye", "gayi",
    "kar", "karo", "likh", "likho", "de", "dena", "diya", "dia", "chahiye", "bas", "ab", "abhi", "wala",
    "wali", "ek_dum", "bilkul", "theek", "thik", "okay", "ok", "acha", "accha", "the", "of", "a", "ne",
    "pe", "par", "tak", "bhi", "hi", "na", "kya", "jo", "mera", "meri", "humne", "maine", "usne", "unka",
    "unki", "bhej", "bhejo", "laga", "lagao", "daal", "daalo", "check", "dekh", "dekho", "bol", "bolo",
    "jod", "jodo", "kardo",
}
PERCENT = {"percent", "pratishat", "%", "persent", "parcent"}

# damage vocabulary -> kind
DAMAGE_WORDS = {
    "toot": "BROKEN", "tuta": "BROKEN", "tooti": "BROKEN", "toota": "BROKEN", "tut": "BROKEN",
    "phoot": "BROKEN", "foot": "BROKEN", "phut": "BROKEN", "crush": "BROKEN", "crushed": "BROKEN",
    "phat": "TORN", "phata": "TORN", "phati": "TORN", "phate": "TORN", "fata": "TORN", "fate": "TORN",
    "leak": "LEAK", "leakage": "LEAK", "leaking": "LEAK", "bheeg": "LEAK", "bheega": "LEAK",
    "geela": "LEAK", "pichak": "LEAK", "pichka": "LEAK", "pichki": "LEAK", "pichke": "LEAK",
    "expired": "EXPIRED", "expiry": "EXPIRED", "kharab": "OTHER", "kharaab": "OTHER", "damage": "OTHER",
    "damaged": "OTHER", "waste": "OTHER", "kharabi": "OTHER", "kam": "OTHER", "dent": "OTHER",
    "dented": "OTHER", "pichak_gaya": "LEAK",
}
PARTITIVE_MARKERS = (("mein", "se"), ("me", "se"), ("mai", "se"), ("men", "se"), ("mein",), ("me",), ("out", "of"), ("of",))

DEVANAGARI = {
    "एक": "ek", "दो": "do", "तीन": "teen", "चार": "char", "पांच": "paanch", "पाँच": "paanch",
    "छह": "chhe", "छः": "chhe", "छे": "chhe", "सात": "saat", "आठ": "aath", "नौ": "nau", "दस": "das",
    "बारह": "barah", "पंद्रह": "pandrah", "बीस": "bees", "पच्चीस": "pachchis", "तीस": "tees",
    "चालीस": "chalis", "पचास": "pachas", "साठ": "saath", "सौ": "sau", "हज़ार": "hazaar", "हजार": "hazaar",
    "आधा": "aadha", "आधी": "aadhi", "डेढ़": "dedh", "ढाई": "dhai", "सवा": "sawa", "साढ़े": "saade", "पौने": "paune",
    "पेटी": "peti", "कार्टन": "carton", "दर्जन": "dozen", "बोरी": "bori", "बोरा": "bori", "कट्टा": "katta",
    "किलो": "kilo", "क्विंटल": "quintal", "पीस": "piece", "पैकेट": "packet", "पाउच": "pouch", "टिन": "tin",
    "डब्बा": "dabba", "बैग": "bag",
    "नहीं": "nahi", "नही": "nahi", "मतलब": "matlab", "रुको": "ruko", "गलत": "galat", "और": "aur",
    "मैगी": "maggi", "पारले": "parle", "चीनी": "chini", "तेल": "tel", "आटा": "atta", "नमक": "namak",
    "शर्मा": "sharma", "गुप्ता": "gupta", "वर्मा": "verma", "राज": "raj", "खराब": "kharab",
    "टूट": "toot", "टूटे": "toot", "टूटा": "toot", "फटे": "phate", "फट": "phat", "लीक": "leak",
    "में": "mein", "से": "se", "का": "ka", "की": "ki", "के": "ke", "को": "ko", "है": "hai", "हैं": "hain",
}
DEVA_DIGITS = str.maketrans("०१२३४५६७८९", "0123456789")

# Valid number words that ASR commonly produces for a *different* spoken number.
RISKY_HOMOPHONES = {"ten"}
