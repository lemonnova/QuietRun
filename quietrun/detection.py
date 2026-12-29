"""Only process names are compared. No process handles are controlled."""

import re


def valid_target(value):
    return isinstance(value, str) and bool(re.fullmatch(r'[^<>:"/\\|?*\x00-\x1f]{1,100}\.exe', value, re.I))


def process_names():
    import psutil
    for proc in psutil.process_iter(['name'], ad_value=None):
        yield proc.info['name']


def probe(target, source=process_names):
    incomplete = False
    try:
        if not valid_target(target):
            return 'error'
        for name in source():
            if not isinstance(name, str) or not name:
                incomplete = True
            elif name.casefold() == target.casefold():
                return 'game'
    except Exception:
        return 'error'
    return 'error' if incomplete else 'clear'
