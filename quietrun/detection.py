"""Only process names are compared. No process handles are controlled."""

import re

DEFAULT_TARGET = 'csgo.exe'


def targets(target):
    return (DEFAULT_TARGET, 'cs2.exe') if target.casefold() == DEFAULT_TARGET else (target,)


def valid_target(value):
    return isinstance(value, str) and bool(re.fullmatch(r'[^<>:"/\\|?*\x00-\x1f]{1,100}\.exe', value, re.I))


def process_names():
    import psutil
    for proc in psutil.process_iter(['name'], ad_value=None):
        yield proc.info['name']


def detect(target, source=process_names):
    incomplete = False
    try:
        if not valid_target(target):
            return 'error', ''
        lookup = {item.casefold(): item for item in targets(target)}
        for name in source():
            if not isinstance(name, str) or not name:
                incomplete = True
            elif name.casefold() in lookup:
                return 'game', lookup[name.casefold()]
    except Exception:
        return 'error', ''
    return ('error' if incomplete else 'clear'), ''


def probe(target, source=process_names):
    return detect(target, source)[0]
