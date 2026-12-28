"""Give the model codes instead of student names, and put the names back for the reader."""
from __future__ import annotations

import json
import re

NAME = 'student_name'
CODE = re.compile(r'\bTEN(\d+)\b')
GUIDANCE = (
    'Student names are replaced by codes such as TEN1. The reader sees real names. Copy codes exactly, '
    'write them like a name, never explain them. In tool arguments a code works as the name it stands for. '
    'The same code means the same full name, not always the same person: tell people apart by student_id. '
    f'In SQL keep {NAME} whole and under that name.'
)


class Names:
    """Codes stay the same for the whole conversation."""

    def __init__(self, known=()):
        self.known = []
        self.pattern = None
        self.add(known)

    def add(self, names):
        for name in names:
            if isinstance(name, str) and name.strip() and not CODE.search(name):
                name = name.strip()
                if name.lower() not in {x.lower() for x in self.known}:
                    self.known.append(name)
        self.codes = {x.lower(): f'TEN{i}' for i, x in enumerate(self.known, 1)}
        if self.known:
            longest = sorted(self.known, key=len, reverse=True)
            self.pattern = re.compile(
                r'(?<!\w)(?:' + '|'.join(map(re.escape, longest)) + r')(?!\w)', re.I)

    def learn(self, text):
        """Collect the names in a tool result. It may be JSON or plain text."""
        try:
            self._walk(json.loads(text))
        except ValueError:
            pass

    def _walk(self, node, named=False):
        if isinstance(node, dict):
            for key, value in node.items():
                self._walk(value, str(key).lower() == NAME)
        elif isinstance(node, list):
            for value in node:
                self._walk(value, named)
        elif named:
            self.add([node])

    def mask(self, text):
        if not self.pattern or not isinstance(text, str):
            return text
        return self.pattern.sub(lambda m: self.codes[m[0].lower()], text)

    def _name(self, match, quote=False):
        index = int(match[1])
        if not 1 <= index <= len(self.known):
            return match[0]
        name = self.known[index - 1]
        return name.replace("'", "''") if quote else name

    def reveal(self, value, key=''):
        """Put names back anywhere in a value. Inside SQL a quote in a name is doubled."""
        if isinstance(value, str):
            return CODE.sub(lambda m: self._name(m, key == 'sql'), value)
        if isinstance(value, dict):
            return {k: self.reveal(v, k) for k, v in value.items()}
        if isinstance(value, (list, tuple)):
            return type(value)(self.reveal(v, key) for v in value)
        return value
