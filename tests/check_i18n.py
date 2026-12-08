#!/usr/bin/env python3
"""Check the English texts (mic_control/lang_en.py) against the code.

Every Russian text in the code (docstrings and comments aside) must have an English one, every entry
of the table must still be used, and both must have the same {placeholders}.
Run from anywhere: python3 tests/check_i18n.py
"""

import ast
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from mic_control.lang_en import EN  # noqa: E402

RUSSIAN = re.compile("[А-Яа-яЁё]")
NOT_TRANSLATED = {"Русский"}            # a language is named in its own language


def docstrings(tree):
    found = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            body = node.body
            if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant):
                found.add(id(body[0].value))
    return found


def texts_in_code():
    texts = {}
    package = os.path.join(ROOT, "mic_control")
    for name in sorted(os.listdir(package)):
        if not name.endswith(".py") or name == "lang_en.py":
            continue
        with open(os.path.join(package, name), encoding="utf-8") as f:
            tree = ast.parse(f.read())
        skip = docstrings(tree)
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in skip \
                    and RUSSIAN.search(node.value) and node.value not in NOT_TRANSLATED:
                texts.setdefault(node.value, f"{name}:{node.lineno}")
    return texts


def placeholders(text):
    return sorted(re.findall(r"{(\w*)}", text))


def main():
    texts = texts_in_code()
    problems = []
    for text, where in sorted(texts.items(), key=lambda t: t[1]):
        if text not in EN:
            problems.append(f"{where}: no English text for {text!r}")
    for text, english in EN.items():
        if text not in texts:
            problems.append(f"lang_en.py: not used any more: {text!r}")
        if placeholders(text) != placeholders(english):
            problems.append(f"lang_en.py: placeholders differ: {text!r} -> {english!r}")
        if RUSSIAN.search(english):
            problems.append(f"lang_en.py: Russian letters in the English text {english!r}")
    for p in problems:
        print(p)
    print(f"{len(texts)} texts, {len(EN)} translations, {len(problems)} problems")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
