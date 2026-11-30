"""Languages: automatic English columns for French and Arabic data. Administrators see what was found, rerun translation, and decide whether an outside language model may be used."""
from typing import Optional
from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel
from .auth import require_roles
from .engine.translate import TRANSLATE_COLS, enrich, language_summary, make_provider, translate_pending

router = APIRouter(prefix="/api/data/translation")


def provider(request):
    """The built-in glossary, or the outside language model ONLY if the platform owner configured it and this organisation allowed it."""
    s, repo = request.app.state.settings, request.state.repo
    return make_provider(s.translation_provider, repo.get_setting("translation.allow_external", "0") == "1", s.translation_api_key, s.translation_model)


def after_load(request, table):
    """After a load: when a language model is in use, translate and store the new texts. Never blocks or fails a load."""
    if table in TRANSLATE_COLS:
        try:
            p = provider(request)
            if p.name == "llm":
                translate_pending(request.state.repo, p, limit=2000)
        except Exception:
            pass


def _state(request):
    s, repo = request.app.state.settings, request.state.repo
    return {"configured_provider": s.translation_provider, "external_available": s.translation_provider == "llm" and bool(s.translation_api_key),
            "allow_external": repo.get_setting("translation.allow_external", "0") == "1", "model": s.translation_model if s.translation_provider == "llm" else None,
            "active_provider": provider(request).name, "stored_translations": repo.tr_count()}


class Settings(BaseModel):
    allow_external: bool
    clear_stored: Optional[bool] = False


@router.get("/settings")
def get_settings(request: Request, user=Depends(require_roles("Administrator"))):
    return _state(request)


@router.put("/settings")
def put_settings(body: Settings, request: Request, user=Depends(require_roles("Administrator"))):
    """Allowing the outside language model means this organisation's French and Arabic texts are sent to that provider to be translated. It is off until an Administrator turns it on."""
    repo = request.state.repo
    repo.set_setting("translation.allow_external", "1" if body.allow_external else "0", user.email)
    if body.clear_stored:
        repo.tr_clear()
    request.state.tenant._an_sig = None  # re-read everything with the new setting
    return _state(request)


@router.post("/run")
def run(request: Request, user=Depends(require_roles("Administrator", "OpCoDataSteward"))):
    """Translate again. With the glossary this simply refreshes the English columns; with a language model it stores any texts not yet translated (up to 2,000 per call)."""
    repo = request.state.repo
    out = translate_pending(repo, provider(request), limit=2000)
    request.state.tenant._an_sig = None
    return out


@router.get("/summary")
def summary(request: Request, user=Depends(require_roles("Administrator"))):
    """Rows per language for each table, and the least certain translations to review."""
    repo = request.state.repo
    raw = enrich({ds: repo.rows(ds) for ds in TRANSLATE_COLS}, repo)
    weak = []
    for ds, cols in TRANSLATE_COLS.items():
        for r in raw.get(ds, ()):
            if r.get("source_language", "en") != "en" and r.get("translation_confidence") not in ("", None) and r["translation_confidence"] < 0.75:
                weak.append({"table": ds, "original": {c: r.get(c, "") for c in cols if r.get(c)}, "english": {c: r.get(c + "_en", "") for c in cols if r.get(c)},
                             "language": r["source_language"], "confidence": r["translation_confidence"]})
    weak.sort(key=lambda w: w["confidence"])
    return {**_state(request), "rows_by_language": language_summary(raw), "least_certain": weak[:40]}
