import os
import re
import shlex
from typing import NamedTuple

TICKET_KEY = re.compile(r"\b(?:PROG|CO|CW|NF)-\d+\b")
SEPARATORS = {"&&", "||", ";", "|", "&"}
PLACEHOLDER_EDGE = ""
PLACEHOLDER_REF = re.compile(rf"{PLACEHOLDER_EDGE}(\d+){PLACEHOLDER_EDGE}")
PR_CALL = re.compile(r"gh\s+pr\s+(?:create|ready)")
COMMIT_CALL = re.compile(r"\bgit\b[^|;&\n]*\bcommit\b")
HEREDOC_OPENER = re.compile(
    r"(?<!<)<<(?!<)(-?)\s*(?:'([^']*)'|\"([^\"]*)\"|([\w.-]+))"
)


class UnparseableCommand(Exception):
    pass


class Segment(NamedTuple):
    tokens: list[str]
    heredoc: str
    cwd: str


class Heredoc:
    def __init__(self, delimiter, strip_tabs):
        self.delimiter = delimiter
        self.strip_tabs = strip_tabs
        self.lines = []
        self.closed = False

    def feed(self, line):
        if (line.lstrip("\t") if self.strip_tabs else line) == self.delimiter:
            self.closed = True
        else:
            self.lines.append(line)

    @classmethod
    def from_opener_text(cls, line):
        return [
            cls(m.group(2) or m.group(3) or m.group(4), bool(m.group(1)))
            for m in HEREDOC_OPENER.finditer(line)
        ]


def heredoc_delimiters(tokens):
    for index, token in enumerate(tokens[:-1]):
        if token == "<<":
            word = tokens[index + 1]
            if word.startswith("-"):
                yield word[1:], True
            else:
                yield word, False


def split_substitutions(line):
    outer = []
    bodies = []
    depth = 0
    in_single = in_double = False
    index = 0
    while index < len(line):
        char = line[index]
        if char == "\\" and not in_single:
            chunk = line[index : index + 2]
            index += 2
        elif depth == 0 and not in_single and line.startswith("$(", index):
            depth = 1
            bodies.append("")
            outer.append(f"{PLACEHOLDER_EDGE}{len(bodies) - 1}{PLACEHOLDER_EDGE}")
            index += 2
            continue
        else:
            chunk = char
            index += 1
            if char == "'" and not in_double:
                in_single = not in_single
            elif char == '"' and not in_single:
                in_double = not in_double
            elif depth and not in_single and char == "(":
                depth += 1
            elif depth and not in_single and char == ")":
                depth -= 1
                if depth == 0:
                    continue
        if depth:
            bodies[-1] += chunk
        else:
            outer.append(chunk)
    if depth:
        raise ValueError("unclosed command substitution")
    return "".join(outer), bodies


def line_tokens(line):
    outer, bodies = split_substitutions(line)
    lexer = shlex.shlex(outer, posix=True, punctuation_chars=True)
    lexer.wordchars += PLACEHOLDER_EDGE + "+%@:,"
    return list(lexer), bodies


def bodies_in(tokens, bodies):
    for token in tokens:
        for match in PLACEHOLDER_REF.finditer(token):
            yield bodies[int(match.group(1))]


def token_runs(text):
    tokens, bodies = line_tokens(text)
    current = []
    for token in [*tokens, None]:
        if token is None or token in SEPARATORS:
            for body in bodies_in(current, bodies):
                for line in body.splitlines():
                    yield from token_runs(line)
            if current:
                yield current
            current = []
        else:
            current.append(token)


def continued(line):
    return (len(line) - len(line.rstrip("\\"))) % 2 == 1


def read_command(lines, guarded):
    docs = []
    runs = None
    text_lines = []
    count = 0
    while count < len(lines):
        line = lines[count]
        count += 1
        open_doc = next((doc for doc in docs if not doc.closed), None)
        while not open_doc and continued(line) and count < len(lines):
            line = line[:-1] + lines[count]
            count += 1
        if open_doc:
            open_doc.feed(line)
        else:
            text_lines.append(line)
            try:
                runs = list(token_runs("\n".join(text_lines)))
            except ValueError:
                runs = None
                docs += Heredoc.from_opener_text(line)
            else:
                if not docs:
                    docs = [
                        Heredoc(*found)
                        for run in runs
                        for found in heredoc_delimiters(run)
                    ]
        if runs is not None and all(doc.closed for doc in docs):
            return runs, docs, count
    if runs is not None:
        return runs, docs, len(lines)
    if guarded.search(lines[0]):
        raise UnparseableCommand(lines[0])
    return [], [], 1


def logical_commands(command, guarded):
    lines = command.splitlines()
    while lines:
        runs, docs, used = read_command(lines, guarded)
        yield runs, docs
        lines = lines[used:]


def heredoc_body(tokens, docs):
    bodies = []
    for delimiter, _ in heredoc_delimiters(tokens):
        doc = next((d for d in docs if d.delimiter == delimiter), None)
        if doc:
            docs.remove(doc)
            bodies.append("\n".join(doc.lines))
    return "\n".join(bodies)


def segments(command, cwd="", guarded=PR_CALL):
    for runs, docs in logical_commands(command, guarded):
        for tokens in runs:
            yield Segment(tokens, heredoc_body(tokens, docs), cwd)
            if (
                tokens[:1] == ["cd"]
                and len(tokens) == 2
                and not PLACEHOLDER_REF.search(tokens[1])
            ):
                cwd = os.path.join(cwd, os.path.expanduser(tokens[1]))
