"""Rules for organisation and entity codes. No database and no web framework, so they can be tested anywhere and used by both the owner's operations and the database layer."""
import re
from .errors import OpError

CODE = re.compile(r"[A-Z0-9]{2,10}")


def suggest_code(name, taken=()):
    """A short code from the organisation's name, for when the owner has not typed one: one word gives its first letters, several words give their initials."""
    words = re.findall(r"[A-Za-z0-9]+", name or "")
    base = (words[0][:10] if len(words) == 1 else "".join(w[0] for w in words)[:10]).upper() if words else ""
    if len(base) < 2:
        base = (base + "ORG")[:10]
    taken, code, n = {t.upper() for t in taken}, base, 1
    while code in taken:
        n += 1
        code = base[: 10 - len(str(n))] + str(n)
    return code


def check_code(code, what="Code"):
    code = (code or "").strip().upper()
    if not CODE.fullmatch(code):
        raise OpError(422, f"{what} must be 2-10 letters or digits")
    return code


def check_entities(items, taken=()):
    """Validates a list of {code, name}; returns [(CODE, name)]. All or nothing: the first problem stops the whole list."""
    seen, out, taken = set(), [], {t.upper() for t in taken}
    for e in items or []:
        raw, name = str((e or {}).get("code", "")).strip().upper(), str((e or {}).get("name", "")).strip()
        if not CODE.fullmatch(raw) or not name:
            raise OpError(422, f"Entity '{raw or name}': the code must be 2-10 letters or digits, and it needs a name")
        if raw in seen:
            raise OpError(422, f"Entity code {raw} is used twice")
        if raw in taken:
            raise OpError(409, f"Code {raw} is already used in this organisation (by the organisation itself or another entity)")
        seen.add(raw)
        out.append((raw, name))
    return out
