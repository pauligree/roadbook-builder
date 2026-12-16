#!/usr/bin/env python3
"""Check the language files: every language has the same keys as en.json (reports
missing / unknown ones) and the same {placeholders} in each message.
Run from the project root: python scripts/check_locales.py  (exit 1 on problems)."""
import json, re, sys
from pathlib import Path

DIR = Path(__file__).resolve().parent.parent / "webapp" / "static" / "locales"
load = lambda p: json.loads(p.read_text(encoding="utf-8"))
en = load(DIR / "en.json")
bad = 0
for entry in load(DIR / "index.json"):
    code = entry["code"]
    if code == "en":
        continue
    tr = load(DIR / f"{code}.json")
    for k in sorted(set(en) - set(tr)):
        print(f"{code}: missing {k}"); bad += 1
    for k in sorted(set(tr) - set(en)):
        print(f"{code}: unknown {k}"); bad += 1
    for k in set(en) & set(tr):
        a, b = sorted(re.findall(r"\{\w+\}", en[k])), sorted(re.findall(r"\{\w+\}", tr[k]))
        if a != b:
            print(f"{code}: placeholders differ in {k}: {a} vs {b}"); bad += 1
print("locales ok" if not bad else f"{bad} problem(s)")
sys.exit(1 if bad else 0)
