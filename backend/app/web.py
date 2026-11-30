"""Turns a business-rule error into an HTTP error."""
from fastapi import HTTPException
from .errors import OpError


def run(fn, *a, **k):
    try:
        return fn(*a, **k)
    except OpError as e:
        raise HTTPException(e.status, e.detail)
