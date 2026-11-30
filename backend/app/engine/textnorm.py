"""Reading text in English, French and Arabic: one way to fold accents, Arabic letter variants and digits, split into words, and guess the language."""
import re
import unicodedata

_AR_MARKS = re.compile("[\u064b-\u065f\u0670\u0640]")  # diacritics and tatweel
_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")
_AR_MAP = str.maketrans({"أ": "ا", "إ": "ا", "آ": "ا", "ٱ": "ا", "ى": "ي", "ة": "ه", "ؤ": "و", "ئ": "ي", "ک": "ك", "ی": "ي"})
_AR = "\u0621-\u064a"
_WORD = re.compile(r"[a-z0-9]+|[" + _AR + r"]+")
_ACCENTED = re.compile(r"[àâäçéèêëîïôöûùüÿœæ]", re.I)
FR_WORDS = set("de du des le la les un une et ou pour avec sans en sur par au aux dans chez ce cette ces son sa ses est sont d l qui que sté sarl ets".split())
FR_VOCAB = set()  # French glossary words that are not also ordinary English words; filled in by the translation module
EN_WORDS = set("the of and for with without on in to by from a an is are or at".split())


def fold(s):
    """Lower-case text with accents removed, Arabic letter variants unified, diacritics removed and Arabic digits turned into 0-9."""
    s = unicodedata.normalize("NFKC", s or "").translate(_DIGITS)
    s = _AR_MARKS.sub("", s).translate(_AR_MAP)
    s = "".join(c for c in unicodedata.normalize("NFD", s) if not unicodedata.combining(c))
    return s.replace("œ", "oe").replace("æ", "ae").replace("ß", "ss").lower()


def words(s):
    return _WORD.findall(fold(s))


def detect(s):
    """'ar', 'fr', 'en', 'mixed' (Arabic and Latin together) or '' (no letters)."""
    f = fold(s)
    ar, la = len(re.findall("[" + _AR + "]", f)), len(re.findall("[a-z]", f))
    if not ar and not la:
        return ""
    if ar:
        return "ar" if ar >= 3 * la else "mixed"
    toks = re.findall(r"[a-z]+", f)
    fr = sum(t in FR_WORDS or t in FR_VOCAB for t in toks) + (2 if _ACCENTED.search(s or "") else 0)
    en = sum(t in EN_WORDS for t in toks)
    return "fr" if fr >= 1 and fr > en else "en"


def ar_light_stem(t):
    """Remove the Arabic article and common one-letter prefixes so 'الاتصالات' and 'اتصالات' meet."""
    for p in ("وبال", "وال", "بال", "كال", "فال", "لل", "ال"):
        if t.startswith(p) and len(t) > len(p) + 1:
            t = t[len(p):]
            break
    return t
