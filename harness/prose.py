"""Fail on a module with no docstring, a shell or JS file with no header, or a non-ASCII comment.

Run `python harness/prose.py [--javascript] [PATH ...]`; PATHs narrow the check to those paths.
A docstring is a string opening a module, class or function; every other string is exempt.
A shell file is a tracked `*.sh` or `*.bash` file, or one opening with a shell shebang.
Its header is the first comment after the shebang.
Only its whole-line comments outside heredoc bodies and quoted strings are checked for ASCII.
A heredoc the file never closes fails the check.
`--javascript` adds tracked JS and TS files outside `JS_SKIPPED`; JSX text is not code.
Each such file opens with a comment, and every comment in it is ASCII.
Files under a `harness/` folder holding no `__init__.py` are not checked.
Ruff's `RUF001`-`RUF003` miss the em dash.
Every run first checks planted sources, and fails when one reads wrong or no file is listed.
"""

from __future__ import annotations

import ast
import io
import re
import subprocess
import sys
import tokenize
import unicodedata
from bisect import bisect_left
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[1]
JAVASCRIPT = "--javascript" in sys.argv[1:]
JS_SUFFIXES = {".js", ".mjs", ".cjs", ".jsx", ".ts", ".mts", ".cts", ".tsx"}
JS_SKIPPED = {"dist", "coverage", "node_modules"}
PLANTED = [
    ("python: a module without a docstring", "python", "x = 1\n", "1:missing-docstring"),
    ("python: a non-ASCII comment", "python", '"""Say hi."""\n# a \u2014 b\n', "2:comment"),
    ("python: non-ASCII in a string literal", "python", '"""Say hi."""\nx = "\u2014"\n', ""),
    ("shell: a file without a header", "shell", "#!/bin/bash\necho hi\n", "1:missing-header"),
    ("shell: a shebang and nothing else", "shell", "#!/bin/bash\n", "1:missing-header"),
    (
        "shell: a non-ASCII comment",
        "shell",
        "#!/bin/bash\n# Print \u2014 a greeting.\necho hi\n",
        "2:comment",
    ),
    (
        "shell: non-ASCII in a trailing comment and a heredoc body",
        "shell",
        "#!/bin/bash\n# Say hi.\necho hi # \u2014\ncat <<EOF\n# \u2014\nEOF\n",
        "",
    ),
    ("javascript: a file without a header", "javascript", "const a = 1\n", "1:missing-header"),
    (
        "javascript: a non-ASCII line comment",
        "javascript",
        "/** Say hi. */\nconst a = 1 // \u2014\n",
        "2:comment",
    ),
    (
        "javascript: a non-ASCII block comment",
        "javascript",
        "/** Say hi.\n * a \u2014 b\n */\nconst a = 1\n",
        "2:comment",
    ),
    (
        "javascript: non-ASCII in strings, templates, regex classes and JSX text",
        "javascript",
        (
            "/** Say hi. */\nconst a = '\u2014' + `\u2014${b}\u2014` + /[\u2014]/.source"
            " + <p>\u2014 // \u2014</p>\n"
        ),
        "",
    ),
    (
        "javascript: a comment after a self-closing tag",
        "javascript",
        "/** Say hi. */\nconst a = <A b={x} /> // \u2014\n",
        "2:comment",
    ),
    (
        "javascript: a comment after an apostrophe in JSX text",
        "javascript",
        "/** Say hi. */\nconst a = <p>don't</p> // \u2014\n",
        "2:comment",
    ),
    (
        "javascript: a comment after a regex holding quotes",
        "javascript",
        "/** Say hi. */\nif (a) /\"'/.test(b) // \u2014\n",
        "2:comment",
    ),
    (
        "javascript: a comment after a left shift",
        "javascript",
        "/** Say hi. */\nconst n = 1<<a; const m = b>c\nconst b = 2 // \u2014\n",
        "3:comment",
    ),
    (
        "javascript: a comment after a postfix increment and a division",
        "javascript",
        "/** Say hi. */\nlet a = i++ / 2 // \u2014\n",
        "2:comment",
    ),
    (
        "typescript: a comment after a non-null assertion and a division",
        "typescript",
        "/** Say hi. */\nconst a = x! / 2 // \u2014\n",
        "2:comment",
    ),
    (
        "tsx: a comment after a generic arrow",
        "tsx",
        "/** Say hi. */\nconst f = <T,>(x: T) => x\nconst b = 2 // \u2014\n",
        "3:comment",
    ),
    (
        "tsx: a comment after a generic function type",
        "tsx",
        "/** Say hi. */\ntype F = <T>(x: T) => T\nconst b = 2 // \u2014\n",
        "3:comment",
    ),
    (
        "tsx: a comment after a constrained generic arrow",
        "tsx",
        (
            "/** Say hi. */\nconst f = <T extends Record<string, unknown>>(x: T) => x\n"
            "const b = 2 // \u2014\n"
        ),
        "3:comment",
    ),
    (
        "tsx: a comment after a const generic arrow",
        "tsx",
        "/** Say hi. */\nconst f = <const T,>(x: T) => x\nconst b = 2 // \u2014\n",
        "3:comment",
    ),
    (
        "tsx: a comment after a JSX element with type arguments",
        "tsx",
        "/** Say hi. */\nconst a = <Foo<Bar> b={x} />\nconst b = 2 // \u2014\n",
        "3:comment",
    ),
    (
        "shell: a comment after an arithmetic shift",
        "shell",
        "#!/bin/bash\n# Say hi.\nx=$(( 1 << 2 ))\n# \u2014\n",
        "4:comment",
    ),
    (
        "shell: a comment after a heredoc whose delimiter holds a hyphen",
        "shell",
        "#!/bin/bash\n# Say hi.\ncat <<END-X\nx\nEND-X\n# \u2014\n",
        "6:comment",
    ),
    (
        "shell: a comment after a heredoc whose delimiter is partly quoted",
        "shell",
        '#!/bin/bash\n# Say hi.\ncat <<E"OF"\nx\nEOF\n# \u2014\n',
        "6:comment",
    ),
    (
        "shell: heredoc markers in a comment, a multi-line string and multi-line arithmetic",
        "shell",
        (
            "#!/bin/bash\n# Say hi.\necho hi # see <<EOF docs\n"
            "awk '\n  # x << \u2014\n' f\nx=$((\n  1 << 2\n))\n"
        ),
        "",
    ),
    (
        "shell: a heredoc that is never closed",
        "shell",
        "#!/bin/bash\n# Say hi.\ncat <<EOF\nx\n",
        "3:heredoc",
    ),
]
_REGEX_WORDS = {
    "return",
    "typeof",
    "case",
    "in",
    "of",
    "delete",
    "void",
    "throw",
    "new",
    "else",
    "do",
    "yield",
    "await",
    "instanceof",
}
_BLOCK_BEFORE = {"", ";", "{", "}", ")", "=>", "else", "do", "try", "finally"}
_CONTROL = {"if", "while", "for", "with"}
_TOKEN = re.compile(
    r"""(?P<space>\s+)|(?P<line>//[^\n]*)|(?P<open>/\*)|(?P<word>[\w$]+)|(?P<quote>['"])|(?P<tick>`)"""
    r"""|(?P<arrow>=>)|(?P<op><<=?|>>>?=?|[<>]=|[=!]==?|&&=?|\|\|=?|\?\?=?|\+\+|--|\*\*=?|\.\.\.|\?\.)"""
    r"""|(?P<punct>.)""",
    re.DOTALL,
)
_STRING = {
    "'": re.compile(r"(?:[^'\\\n]|\\.)*'?", re.DOTALL),
    '"': re.compile(r'(?:[^"\\\n]|\\.)*"?', re.DOTALL),
}
_REGEX = re.compile(r"/(?:[^/\\\n\[]|\\.|\[(?:[^\]\\\n]|\\.)*\])*/?")
_TEMPLATE_TEXT = re.compile(r"[^`\\$]*")
_JSX_TAG_TEXT = re.compile(r"[^>/{'\"]*")
_JSX_TEXT = re.compile(r"[^{<]*")
_JSX_NAME = re.compile(r"[\w$.:-]*")
_GENERIC_HEAD = re.compile(r"<(?:const\s+)?[\w$]+(?:\s*[,=>]|\s+extends\b)")
_ANGLE_SPAN = 1000
_OPEN_PAREN = re.compile(r"\s*\(")
_BLANKS = re.compile(r"[ \t]*")
_ANSI_STRING = re.compile(r"\$'(?:[^'\\]|\\.)*'?", re.DOTALL)
_SHELL_CODE = {"code", "sub", "tick"}
_SHELL_WORD_END = " \t\n;|&<>()"
_FOUND = re.compile(r":(\d+): \[([\w-]+)\]")


def prose_offences(source: str, path: str) -> list[str]:
    """Return a line per non-ASCII docstring/comment character, and one for no module docstring."""

    offences: list[str] = []
    lines = [line.removesuffix("\r") for line in source.split("\n")]
    tree = ast.parse(source)

    if ast.get_docstring(tree, clean=False) is None:
        offences.append(f"{path}:1: [missing-docstring] the module opens without a docstring")

    for node in ast.walk(tree):
        if not isinstance(node, ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef):
            continue

        if not node.body:
            continue

        first = node.body[0]

        if not isinstance(first, ast.Expr) or not isinstance(first.value, ast.Constant):
            continue

        if not isinstance(first.value.value, str):
            continue

        docstring = first.value
        last = docstring.end_lineno or docstring.lineno

        for lineno in range(docstring.lineno, last + 1):
            encoded = lines[lineno - 1].encode("utf-8")
            start = docstring.col_offset if lineno == docstring.lineno else 0
            end = docstring.end_col_offset if lineno == last else len(encoded)

            offences += [
                _offence(path, lineno, "docstring", char, lines[lineno - 1])
                for char in encoded[start:end].decode("utf-8")
                if ord(char) > 127
            ]

    for token in tokenize.generate_tokens(io.StringIO(source).readline):
        if token.type == tokenize.COMMENT:
            offences += [
                _offence(path, token.start[0], "comment", char, lines[token.start[0] - 1])
                for char in token.string
                if ord(char) > 127
            ]

    return offences


def shell_offences(source: str, path: str) -> list[str]:
    """Return a line per non-ASCII whole-line comment character, no header and unclosed heredoc."""

    lines = source.split("\n")
    body = lines[1:] if lines[0].startswith("#!") else lines
    first = next((line.strip() for line in body if line.strip()), "")
    offences: list[str] = []
    comments, unclosed = _shell_scan(source)

    if not first.startswith("#"):
        offences.append(f"{path}:1: [missing-header] the file opens without a header comment")

    for lineno in comments:
        line = lines[lineno - 1]
        offences += [
            _offence(path, lineno, "comment", char, line) for char in line if ord(char) > 127
        ]

    offences += [
        f"{path}:{opened}: [heredoc] the heredoc <<{delimiter} is never closed"
        for delimiter, opened in unclosed
    ]

    return offences


def js_offences(source: str, path: str) -> list[str]:
    """Return a line per non-ASCII character in a comment, and one for a missing header."""

    offences: list[str] = []
    body = source.removeprefix("\ufeff")
    body = body.split("\n", 1)[1] if body.startswith("#!") and "\n" in body else body

    if not body.lstrip().startswith(("//", "/*")):
        offences.append(f"{path}:1: [missing-header] the file opens without a header comment")

    suffix = Path(path).suffix
    scan = _JsComments(source, jsx=suffix not in {".ts", ".mts", ".cts"}, generics=suffix == ".tsx")

    for lineno, text in scan.comments():
        offences += [
            _offence(path, lineno, "comment", char, text) for char in text if ord(char) > 127
        ]

    return offences


def python_files() -> list[str]:
    """Return repo-relative paths of every `.py` file the repository holds or is about to hold."""

    return [entry for entry in _repository_files() if entry.endswith(".py")]


def shell_files() -> list[str]:
    """Return repo-relative paths of every shell file the repository holds or is about to hold."""

    return [entry for entry in _repository_files() if _is_shell(REPO_ROOT / entry)]


def js_files() -> list[str]:
    """Return repo-relative paths of every JavaScript or TypeScript source the repository holds."""

    return [
        entry
        for entry in _repository_files()
        if Path(entry).suffix in JS_SUFFIXES and not JS_SKIPPED & set(Path(entry).parts)
    ]


class _JsComments:
    def __init__(self, source: str, *, jsx: bool, generics: bool = False) -> None:
        self.source = source
        self.jsx = jsx
        self.generics = generics
        self.newline = False
        self.newlines = [match.start() for match in re.finditer("\n", source)]
        self.found: list[tuple[int, str]] = []
        self.last = ""
        self.operand = False

    def comments(self) -> list[tuple[int, str]]:
        self._code(0, closing=False)

        return self.found

    def _note(self, start: int, end: int) -> None:
        first = bisect_left(self.newlines, start) + 1

        for offset, text in enumerate(self.source[start:end].split("\n")):
            self.found.append((first + offset, text))

    def _code(self, index: int, *, closing: bool) -> int:
        source, size = self.source, len(self.source)
        parens: list[bool] = []
        braces: list[bool] = []
        self.last, self.operand, self.newline = "", False, False

        while index < size:
            token = _matched(_TOKEN, source, index)
            kind, text, end = token.lastgroup, token.group(), token.end()

            if kind == "space":
                self.newline = self.newline or "\n" in text
                index = end
                continue

            if kind == "line":
                self._note(index, end)
                index = end
                self.newline = True
                continue

            if kind == "open":
                end = source.find("*/", index + 2)
                end = size if end == -1 else end + 2
                self._note(index, end)
                self.newline = self.newline or "\n" in source[index:end]
                index = end
                continue

            was_operand, after_newline = self.operand, self.newline
            self.newline = False

            if kind == "word":
                self.last, self.operand = text, text not in _REGEX_WORDS
                index = end
            elif kind == "quote":
                index = _matched(_STRING[text], source, index + 1).end()
                self.last, self.operand = "'", True
            elif kind == "tick":
                index = self._template(index)
                self.last, self.operand = "'", True
            elif kind == "arrow":
                self.last, self.operand = "=>", False
                index = end
            elif kind == "op":
                postfix = text in {"++", "--"} and was_operand and not after_newline
                self.last, self.operand = text, postfix
                index = end
            elif text == "/" and not was_operand:
                index = _matched(_REGEX, source, index).end()
                self.last, self.operand = "'", True
            elif text == "<" and self._starts_jsx(index):
                index = self._jsx(index)
                self.last, self.operand = "'", True
            else:
                index = end

                if text == "(":
                    parens.append(self.last in _CONTROL)
                    self.operand = False
                elif text == ")":
                    self.operand = not (parens.pop() if parens else False)
                elif text == "]":
                    self.operand = True
                elif text == "!":
                    self.operand = was_operand and not after_newline
                elif text == "{":
                    braces.append(self.last in _BLOCK_BEFORE or self.last in _CONTROL)
                    self.operand = False
                elif text == "}":
                    if not braces:
                        if closing:
                            return index

                        self.operand = True
                    else:
                        self.operand = not braces.pop()
                else:
                    self.operand = False

                self.last = text

        return size

    def _embedded(self, index: int) -> int:
        last, operand = self.last, self.operand
        index = self._code(index, closing=True)
        self.last, self.operand, self.newline = last, operand, False

        return index

    def _template(self, index: int) -> int:
        source, size = self.source, len(self.source)
        index += 1

        while index < size:
            index = _matched(_TEMPLATE_TEXT, source, index).end()

            if index >= size:
                break

            if source[index] == "`":
                return index + 1

            if source[index] == "\\":
                index += 2
            elif source.startswith("${", index):
                index = self._embedded(index + 2)
            else:
                index += 1

        return size

    def _starts_jsx(self, index: int) -> bool:
        following = self.source[index + 1 : index + 2]

        if (
            not self.jsx
            or self.operand
            or not (following.isalpha() or following in {"_", "$", ">"})
        ):
            return False

        return not (self.generics and _generic_list(self.source, index))

    def _jsx(self, index: int) -> int:
        source, size = self.source, len(self.source)
        closing = source.startswith("</", index)
        index = _matched(_JSX_NAME, source, index + (2 if closing else 1)).end()

        if self.generics and not closing and source.startswith("<", index):
            index = _angle_end(source, index) or index + 1

        while index < size:
            index = _matched(_JSX_TAG_TEXT, source, index).end()

            if index >= size:
                return size

            char = source[index]

            if char == ">":
                index += 1
                break

            if source.startswith("/>", index):
                return index + 2

            if source.startswith("//", index):
                end = source.find("\n", index)
                end = size if end == -1 else end
                self._note(index, end)
                index = end
            elif source.startswith("/*", index):
                end = source.find("*/", index + 2)
                end = size if end == -1 else end + 2
                self._note(index, end)
                index = end
            elif char == "{":
                index = self._embedded(index + 1)
            elif char in "'\"":
                end = source.find(char, index + 1)
                index = size if end == -1 else end + 1
            else:
                index += 1
        else:
            return size

        if closing:
            return index

        while index < size:
            index = _matched(_JSX_TEXT, source, index).end()

            if index >= size:
                break

            if source[index] == "{":
                index = self._embedded(index + 1)
            elif source.startswith("</", index):
                return self._jsx(index)
            else:
                index = self._jsx(index)

        return size


def _repository_files() -> list[str]:
    paths = [path.rstrip("/") for path in sys.argv[1:] if not path.startswith("--") and path != "."]

    return [
        entry
        for entry in _all_files()
        if not paths or any(entry == path or entry.startswith(f"{path}/") for path in paths)
    ]


def _all_files() -> list[str]:
    # `git ls-files` searches upward, so its listing counts only when this is the git root.
    toplevel = _git("rev-parse", "--show-toplevel")

    if toplevel is not None and Path(toplevel.strip()).resolve() == REPO_ROOT:
        listed = _git("ls-files", "-z", "--cached", "--others", "--exclude-standard")

        if listed is not None:
            return sorted(
                entry
                for entry in set(listed.split("\0"))
                if entry and not _in_harness_folder(entry) and (REPO_ROOT / entry).is_file()
            )

    return sorted(
        path.relative_to(REPO_ROOT).as_posix()
        for path in REPO_ROOT.rglob("*")
        if path.is_file()
        and not any(
            part in {"__pycache__", "node_modules", ".git"} or part.startswith(".venv")
            for part in path.parts
        )
        and not _in_harness_folder(path.relative_to(REPO_ROOT).as_posix())
    )


def _in_harness_folder(entry: str) -> bool:
    parts = Path(entry).parts

    return any(
        part == "harness" and not REPO_ROOT.joinpath(*parts[: index + 1], "__init__.py").is_file()
        for index, part in enumerate(parts[:-1])
    )


def _shell_scan(source: str) -> tuple[list[int], list[tuple[str, int]]]:
    comments: list[int] = []
    pending: list[tuple[bool, str, int]] = []
    frames: list[list] = [["code", 0]]
    index, size, lineno, blank = 0, len(source), 1, True

    while index < size:
        char, frame = source[index], frames[-1]
        code = frame[0] in _SHELL_CODE

        if char == "\n":
            index, lineno, blank = index + 1, lineno + 1, True

            if pending and code:
                index, lineno, unclosed = _heredoc_bodies(source, index, lineno, pending)
                pending = []

                if unclosed:
                    return comments, unclosed

            continue

        was_blank, blank = blank, blank and char in " \t\r"

        if char == "\\":
            lineno += source.startswith("\n", index + 1)
            index += 2
        elif frame[0] == "arith":
            if char == "(":
                frame[1] += 1
            elif char == ")" and frame[1]:
                frame[1] -= 1
            elif char == ")":
                frames.pop()
                index += source.startswith("))", index)
            elif source.startswith("$(", index):
                frames.append(["sub", 0])
                index += 1

            index += 1
        elif char == '"' and frame[0] == "quote":
            frames.pop()
            index += 1
        elif source.startswith("$((", index):
            frames.append(["arith", 0])
            index += 3
        elif source.startswith("$(", index):
            frames.append(["sub", 0])
            index += 2
        elif char == "`":
            if frame[0] == "tick":
                frames.pop()
            else:
                frames.append(["tick", 0])

            index += 1
        elif not code:
            index += 1
        elif char == '"':
            frames.append(["quote", 0])
            index += 1
        elif char == "'":
            end = source.find("'", index + 1)
            end = size if end == -1 else end + 1
            lineno += source.count("\n", index, end)
            index = end
        elif source.startswith("$'", index):
            end = _matched(_ANSI_STRING, source, index).end()
            lineno += source.count("\n", index, end)
            index = end
        elif source.startswith("((", index):
            frames.append(["arith", 0])
            index += 2
        elif char == "#" and (index == 0 or source[index - 1] in _SHELL_WORD_END):
            if was_blank:
                comments.append(lineno)

            end = source.find("\n", index)
            index = size if end == -1 else end
        elif source.startswith("<<<", index):
            index += 3
        elif source.startswith("<<", index):
            dashed = source.startswith("<<-", index)
            start = _matched(_BLANKS, source, index + 2 + dashed).end()
            delimiter, index = _heredoc_word(source, start)

            if delimiter:
                pending.append((dashed, delimiter, lineno))
        elif frame[0] == "sub" and char == "(":
            frame[1] += 1
            index += 1
        elif frame[0] == "sub" and char == ")":
            if frame[1]:
                frame[1] -= 1
            else:
                frames.pop()

            index += 1
        else:
            index += 1

    return comments, [(delimiter, opened) for _, delimiter, opened in pending]


def _heredoc_bodies(
    source: str,
    index: int,
    lineno: int,
    pending: list[tuple[bool, str, int]],
) -> tuple[int, int, list[tuple[str, int]]]:
    size = len(source)

    for position, (dashed, delimiter, _) in enumerate(pending):
        while True:
            if index >= size:
                return size, lineno, [(word, opened) for _, word, opened in pending[position:]]

            end = source.find("\n", index)
            line = source[index:] if end == -1 else source[index:end]
            index, lineno = (size, lineno) if end == -1 else (end + 1, lineno + 1)

            if (line.lstrip("\t") if dashed else line).removesuffix("\r") == delimiter:
                break

    return index, lineno, []


def _heredoc_word(source: str, index: int) -> tuple[str, int]:
    word: list[str] = []
    size = len(source)

    while index < size and source[index] not in _SHELL_WORD_END:
        char = source[index]

        if char in "'\"":
            end = source.find(char, index + 1)
            end = size if end == -1 else end
            word.append(source[index + 1 : end])
            index = end + 1
        elif char == "\\":
            word.append(source[index + 1 : index + 2])
            index += 2
        else:
            word.append(char)
            index += 1

    return "".join(word), index


def _generic_list(source: str, index: int) -> bool:
    if not _GENERIC_HEAD.match(source, index):
        return False

    end = _angle_end(source, index)

    return end is not None and _OPEN_PAREN.match(source, end) is not None


def _angle_end(source: str, index: int) -> int | None:
    depth = 0

    for at in range(index, min(len(source), index + _ANGLE_SPAN)):
        if source[at] == "<":
            depth += 1
        elif source[at] == ">" and source[at - 1] != "=":
            depth -= 1

            if depth == 0:
                return at + 1

    return None


def _is_shell(path: Path) -> bool:
    if path.suffix in {".sh", ".bash"}:
        return True

    with path.open("rb") as handle:
        first = handle.readline(200)

    return re.match(rb"#!.*(^|[/ ])(ba|da|k)?sh(\s|$)", first) is not None


def _matched(pattern: re.Pattern[str], source: str, index: int) -> re.Match[str]:
    match = pattern.match(source, index)
    assert match is not None

    return match


def _offence(path: str, lineno: int, kind: str, char: str, line: str) -> str:
    named = unicodedata.name(char, "non-ASCII character").lower()

    return f"{path}:{lineno}: [{kind}] U+{ord(char):04X} ({named}) in {line.strip()[:80]!r}"


def _found(offence: str) -> str:
    return ":".join(_matched(_FOUND, offence, offence.index(":")).groups())


def _git(*args: str) -> str | None:
    try:
        completed = subprocess.run(
            ["git", *args],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError:
        return None

    return completed.stdout if completed.returncode == 0 else None


def _self_check() -> list[str]:
    runs = {
        "python": lambda source: prose_offences(source, "planted.py"),
        "shell": lambda source: shell_offences(source, "planted.sh"),
        "javascript": lambda source: js_offences(source, "planted.jsx"),
        "typescript": lambda source: js_offences(source, "planted.ts"),
        "tsx": lambda source: js_offences(source, "planted.tsx"),
    }

    return [
        name
        for name, kind, source, expected in PLANTED
        if " ".join(_found(line) for line in runs[kind](source)) != expected
    ]


missed = _self_check()

if missed:
    print(
        "\n".join(f"prose.py: the check misread a planted source: {name}" for name in missed),
        file=sys.stderr,
    )
    sys.exit(1)

python, shell = python_files(), shell_files()
javascript = js_files() if JAVASCRIPT else []

if not python and not shell and not javascript:
    print("prose.py: the check lists no file to check", file=sys.stderr)
    sys.exit(1)

offences = [
    line
    for relative in python
    for line in prose_offences((REPO_ROOT / relative).read_text(encoding="utf-8"), relative)
] + [
    line
    for relative in shell
    for line in shell_offences((REPO_ROOT / relative).read_text(encoding="utf-8"), relative)
]
offences += [
    line
    for relative in javascript
    for line in js_offences((REPO_ROOT / relative).read_text(encoding="utf-8"), relative)
]

if offences:
    print("\n".join(offences), file=sys.stderr)
    sys.exit(1)
