"""Guard checks a pattern cannot say: named in the project config as `[[guard.rules]] check = "<name>"`.

A check reads a Bash command (and the directory it runs in) and returns why it is refused, or None. Shell
parsing here is a reading, not bash: what it cannot place it refuses, since a refused command costs one
rewrite and a wrong `rm` costs work (finding a-pretooluse-hook-should-enforce-the-rm-rule-the-briefs-could-only-state).

`rm` (RULES.md § Safety): a target is a literal path typed out, or "${VAR:?}" of a variable set earlier in the
same command. Refused:
- a command substitution in a target (`$(...)`, backticks, `<(...)`): a path computed or read at run time;
- rm inside a for/while/until loop, through xargs or parallel, or as find's -exec;
- an unguarded variable in a target ($X, ${X}, $1: anything but "${X:?}"), or "${X:?}" of a variable the
  command does not set (or sets from a command substitution other than mktemp);
- rm chained after another command with `;` or a newline (also `||`, `&`, `|`): it runs whether or not that
  command did what it should. `&&` passes, and so does a bare assignment before the `;`;
- rm -r of /, ~, $HOME (or a folder above it) or a repo root (a folder holding .git: `.` at a repo's top), or of
  a `.*` glob;
- a brace expansion in a target, or a tilde form other than ~ and ~/ (~+, ~user);
- a command name computed at run time that may be rm: "$RM", or $c after c=rm or c=$(which rm).
The same reading applies inside `bash -c '...'`, `sh -c`, `eval` and a command substitution's body; a shell run by
find -exec or xargs whose script mentions rm counts as rm there.

`release` (docs/factory.md, The two gates): `gh release create` and `upload` of a dataset release run only with the very files
that `factory data check --release` said yes to.
"""

from __future__ import annotations

import itertools
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterator

# ---------------------------------------------------------------- reading a command


@dataclass
class Word:
    parts: list[tuple[str, str]] = field(default_factory=list)  # (text, quote): quote "", '"' or "'"
    subs: list[str] = field(default_factory=list)                 # bodies of $(...), `...`, <(...), >(...)

    @property
    def text(self) -> str:
        """The word with its quotes removed (expansions left as written)."""
        return "".join(t for t, _ in self.parts)

    @property
    def bare(self) -> bool:
        """Typed without quotes or escapes: a reserved word or an assignment can only be one of these."""
        return all(q == "" for _, q in self.parts)

    def expanded_text(self) -> str:
        """The text in which $ expands: everything but single quotes and escapes."""
        return "".join(t if q != "'" else "\0" * len(t) for t, q in self.parts)


OPS = ("&&", "||", ";;", "|&", ";", "|", "&", "(", ")")
REDIRS = ("<<<", "<<-", "<<", ">>", "&>>", "&>", ">&", "<&", ">|", "<>", ">", "<")


_HEREDOC = re.compile(r"<<(-?)\s*(?:'([^']*)'|\"([^\"]*)\"|\\?([^\s;&|<>()]+))")


def _balanced(s: str, i: int, open_: str, close: str) -> int:
    """Index just past the `close` that matches the `open_` before s[i], quotes, nesting and here-documents
    respected ($(cat <<'EOF' ... EOF): a body's apostrophes are text)."""
    depth = 1
    pending: list[tuple[str, bool]] = []
    while i < len(s):
        c = s[i]
        if c == "\\":
            i += 2
            continue
        if c == "\n" and pending:
            i = _past_bodies(s, i + 1, pending)
            pending = []
            continue
        if s.startswith("<<", i) and not s.startswith("<<<", i) and (m := _HEREDOC.match(s, i)):
            pending.append((m.group(2) or m.group(3) or m.group(4) or "", m.group(1) == "-"))
            i = m.end()
            continue
        if c == "'":
            j = s.find("'", i + 1)
            i = len(s) if j < 0 else j + 1
            continue
        if c == '"':
            i = _dquote_end(s, i + 1)
            continue
        if c == "`":
            j = _backtick_end(s, i + 1)
            i = j
            continue
        if s.startswith(open_, i):
            depth += 1
        elif c == close:
            depth -= 1
            if depth == 0:
                return i + 1
        i += 1
    return len(s)


def _past_bodies(s: str, i: int, heredocs: list[tuple[str, bool]]) -> int:
    """Index past the here-document bodies starting at s[i], one per (delimiter, strip tabs)."""
    for delim, strip in heredocs:
        while i < len(s):
            j = s.find("\n", i)
            line = s[i:] if j < 0 else s[i:j]
            i = len(s) if j < 0 else j + 1
            if (line.lstrip("\t") if strip else line) == delim:
                break
    return i


def _backtick_end(s: str, i: int) -> int:
    while i < len(s):
        if s[i] == "\\":
            i += 2
            continue
        if s[i] == "`":
            return i + 1
        i += 1
    return len(s)


def _dquote_end(s: str, i: int) -> int:
    """Index just past the closing double quote of a string whose body starts at s[i]."""
    while i < len(s):
        c = s[i]
        if c == "\\":
            i += 2
            continue
        if c == '"':
            return i + 1
        if s.startswith("$(", i):
            i = _balanced(s, i + 2, "(", ")")
            continue
        if c == "`":
            i = _backtick_end(s, i + 1)
            continue
        i += 1
    return len(s)


def _subs_in(text: str) -> list[str]:
    """The bodies of the command substitutions written in `text` (a double-quoted string's body)."""
    out, i = [], 0
    while i < len(text):
        if text[i] == "\\":
            i += 2
        elif text.startswith("$((", i):
            i = _balanced(text, i + 3, "(", ")")
        elif text.startswith("$(", i):
            j = _balanced(text, i + 2, "(", ")")
            out.append(text[i + 2:j - 1])
            i = j
        elif text[i] == "`":
            j = _backtick_end(text, i + 1)
            out.append(text[i + 1:j - 1])
            i = j
        else:
            i += 1
    return out


def lex(s: str) -> list[tuple[str, object]]:
    """Tokens: ("word", Word), ("op", text), ("redir", text). Comments and here-document bodies are dropped."""
    toks: list[tuple[str, object]] = []
    word: Word | None = None
    heredocs: list[tuple[str, bool]] = []  # (delimiter, strip tabs) waiting for the next newline
    want_delim = None                      # the redir that takes a here-document delimiter next

    def add(text: str, quote: str = "") -> None:
        nonlocal word
        if word is None:
            word = Word()
        word.parts.append((text, quote))

    def end_word() -> None:
        nonlocal word, want_delim
        if word is not None:
            if want_delim is not None:
                heredocs.append((word.text, want_delim == "<<-"))
                want_delim = None
            toks.append(("word", word))
            word = None

    i = 0
    while i < len(s):
        c = s[i]
        if s.startswith("\\\n", i):
            i += 2
        elif c == "\\":
            add(s[i + 1:i + 2], "'")
            i += 2
        elif c in " \t":
            end_word()
            i += 1
        elif c == "\n":
            end_word()
            toks.append(("op", "\n"))
            i += 1
            i = _past_bodies(s, i, heredocs)  # the bodies start on the next line
            heredocs.clear()
        elif c == "#" and word is None:
            j = s.find("\n", i)
            i = len(s) if j < 0 else j
        elif c == "'" or s.startswith("$'", i):
            i += c == "$"
            j = s.find("'", i + 1)
            j = len(s) if j < 0 else j
            add(s[i + 1:j], "'")
            i = j + 1
        elif c == '"':
            j = _dquote_end(s, i + 1)
            body = s[i + 1:j - 1] if s[j - 1:j] == '"' else s[i + 1:j]
            add(body, '"')
            word.subs.extend(_subs_in(body))
            i = j
        elif s.startswith("$((", i):
            j = _balanced(s, i + 3, "(", ")")
            add(s[i:j])
            i = j
        elif s.startswith("$(", i) or (word is None and s[i:i + 2] in ("<(", ">(")):
            j = _balanced(s, i + 2, "(", ")")
            add(s[i:j])
            word.subs.append(s[i + 2:j - 1])
            i = j
        elif s.startswith("${", i):
            j = _balanced(s, i + 2, "{", "}")
            add(s[i:j])
            i = j
        elif c == "`":
            j = _backtick_end(s, i + 1)
            add(s[i:j])
            word.subs.append(s[i + 1:j - 1])
            i = j
        elif c in "<>" or (c == "&" and s[i + 1:i + 2] == ">"):
            if word is not None and word.bare and word.text.isdigit():
                word = None  # a file descriptor: 2>/dev/null
            end_word()
            op = next(r for r in REDIRS if s.startswith(r, i))
            toks.append(("redir", op))
            if op in ("<<", "<<-"):
                want_delim = op
            i += len(op)
        elif c in ";&|()":
            end_word()
            op = next(o for o in OPS if s.startswith(o, i))
            toks.append(("op", op))
            i += len(op)
        else:
            add(c)
            i += 1
    end_word()
    return toks


# ---------------------------------------------------------------- the rm rule

_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_ASSIGN = re.compile(r"([A-Za-z_][A-Za-z0-9_]*)\+?=")
_EXPANSION = re.compile(r"\$(?:\{([^}]*)\}|([A-Za-z_][A-Za-z0-9_]*|[0-9@*#?$!-]))")
_GUARDED = re.compile(r"([A-Za-z_][A-Za-z0-9_]*):\?.*", re.S)  # the inside of "${VAR:?}" or "${VAR:?message}"
_MKTEMP = re.compile(r"^\s*mktemp(\s|$)")
_RM_WORD = re.compile(r"(?<![\w.-])rm(?![\w.-])")
_RM_MENTION = re.compile(r"(?<![A-Za-z])rm(?![A-Za-z])", re.I)  # $RM, ${RM_CMD}: a variable named for rm
_BRACES = re.compile(r"\{[^{}]*(,|\.\.)[^{}]*\}")
DANGER_OPS = {";", "\n", "||", "&", "|", "|&"}
LOOPS = {"for", "while", "until", "select"}
OPENERS = {"if", "case"} | LOOPS
CLOSERS = {"fi": "if", "esac": "case", "done": "loop"}
DECLARE = {"export", "local", "readonly", "declare", "typeset"}
WRAPPERS = {"sudo", "command", "builtin", "exec", "nohup", "nice", "ionice", "env", "time", "timeout", "stdbuf",
            "memcap", "chrt", "setsid", "doas"}
WRAPPER_ARGS = {"timeout": 1, "memcap": 1}          # positional arguments before the command
WRAPPER_VALUED = {"-k", "-s", "-u", "-g", "-n", "-c", "-C", "-p", "-t", "--signal", "--kill-after", "--user"}
SHELLS = {"sh", "bash", "dash", "zsh", "ksh"}


@dataclass
class _Context:
    cwd: Path | None
    assigned: dict[str, str | None] = field(default_factory=dict)  # VAR -> literal value, or None if computed
    danger: bool = False             # a command before ran past a `;`, newline, `||`, `&` or `|`
    stack: list[tuple[str, bool]] = field(default_factory=list)   # (if | case | loop, danger at the opener)
    header: bool = False             # in a for/select/case header: its words are no command
    closed: bool = False             # a group or compound command just ended: `)`, `}`, fi, done, esac
    written: dict[str, str] = field(default_factory=dict)  # VAR -> its assignment as written (c=rm, c=$(which rm))

    @property
    def in_loop(self) -> bool:
        return any(kind == "loop" for kind, _ in self.stack)


def rm_check(command: str, cwd: str | os.PathLike | None = None) -> str | None:
    """Why `command` breaks the rm rule, or None (module docstring). A command that cannot be read is refused
    when it mentions rm at all."""
    try:
        return _read(command, _Context(Path(cwd) if cwd else None))
    except Exception as exc:  # a reading this module did not foresee: deny, never let rm through unread
        if _RM_WORD.search(command):
            return f"the command mentions rm and could not be read ({type(exc).__name__}); write it plainly"
        return None


def _read(command: str, ctx: _Context) -> str | None:
    words: list[Word] = []
    skip_next = False
    for kind, tok in lex(command) + [("op", "\n")]:
        if kind == "redir":
            skip_next = True  # its target is not an argument
            continue
        if kind == "word":
            if skip_next:
                skip_next = False
                for body in tok.subs:
                    if reason := _read(body, _Context(ctx.cwd, dict(ctx.assigned))):
                        return reason
                continue
            if not words and tok.bare and _keyword(tok.text, ctx):
                continue
            ctx.closed = False
            words.append(tok)
            continue
        if reason := _command(words, ctx):
            return reason
        real = (bool(words) and not _assignments_only(words) and not ctx.header) or (not words and ctx.closed)
        if real and tok in DANGER_OPS:
            ctx.danger = True
        ctx.closed = tok == ")"
        if tok == ")" and ctx.header and ctx.stack and ctx.stack[-1][0] == "case":
            ctx.header = False  # case x in a) ...: the first pattern ends the header
        words = []
    return None


def _keyword(w: str, ctx: _Context) -> bool:
    """Handle a reserved word at a command's start; True when it was one."""
    if w in OPENERS:
        ctx.stack.append(("loop" if w in LOOPS else w, ctx.danger))
        ctx.header = w in ("for", "select", "case")
        return True
    if w in ("then", "do", "else", "elif"):
        if ctx.stack:
            ctx.danger = ctx.stack[-1][1]  # the condition's own `;` does not chain the body
        ctx.header = False
        return True
    if w in CLOSERS:
        want = CLOSERS[w]
        while ctx.stack:
            kind, before = ctx.stack.pop()
            if kind == want:
                ctx.danger = before
                break
        ctx.header = False
        ctx.closed = True
        return True
    if w in ("{", "}", "!"):
        ctx.closed = w == "}"
        return True
    return False


def _assignments_only(words: list[Word]) -> bool:
    ws = words[1:] if words[0].bare and words[0].text in DECLARE else words
    return all(_ASSIGN.match(w.text) and w.parts[0][1] == "" for w in ws)


def _command(words: list[Word], ctx: _Context) -> str | None:
    if not words or ctx.header:
        return None
    for w in words:
        for body in w.subs:
            if reason := _read(body, _Context(ctx.cwd, dict(ctx.assigned))):
                return reason
    if _assignments_only(words):
        for w in (words[1:] if words[0].text in DECLARE else words):
            name = _ASSIGN.match(w.text).group(1)
            value = w.text[len(name) + 1:].lstrip("=")
            literal = not w.subs and "$" not in w.expanded_text()
            from_mktemp = len(w.subs) == 1 and _MKTEMP.match(w.subs[0])
            ctx.assigned[name] = value if literal else ("" if from_mktemp else None)
            ctx.written[name] = w.text
        return None
    i = 0
    while i < len(words) and _ASSIGN.match(words[i].text) and words[i].parts[0][1] == "":
        i += 1  # VAR=x cmd: the assignment is the command's, not the shell's
    i = _past_wrappers(words, i)
    if i >= len(words):
        return None
    first = words[i]
    name = os.path.basename(first.text)
    rest = words[i + 1:]
    if first.subs or "$" in first.expanded_text():
        reads = [_var(m) for m in _EXPANSION.finditer(first.expanded_text())]
        if _RM_MENTION.search(first.text) or any(_RM_WORD.search(ctx.written.get(v or "", "")) for v in reads):
            return f"a command name computed at run time ({first.text}) that may be rm: name rm itself"
    if name == "rm":
        return _rm(rest, ctx)
    if name in ("xargs", "parallel"):
        if (run := _run_by(rest, XARGS_VALUED)) and _runs_rm(run):
            return f"rm through {name}: the paths come from input, not from the command"
    if name == "find":
        for a, j in zip(rest, range(len(rest))):
            if a.text in ("-exec", "-execdir", "-ok", "-okdir") and _runs_rm(rest[j + 1:]):
                return "rm as find -exec: the paths come from the search, not from the command"
    if name in SHELLS or name == "eval":
        body = " ".join(w.text for w in rest) if name == "eval" else next(
            (b.text for a, b in zip(rest, rest[1:]) if re.fullmatch(r"-[a-z]*c", a.text)), None)
        if body is not None:
            inner = _Context(ctx.cwd, dict(ctx.assigned), danger=ctx.danger,
                             stack=[("loop", False)] if ctx.in_loop else [])
            if reason := _read(body, inner):
                return f"{reason} (inside {name}{' -c' if name != 'eval' else ''})"
    return None


XARGS_VALUED = {"-a", "-d", "-E", "-e", "-I", "-i", "-L", "-l", "-n", "-P", "-s", "--arg-file", "--delimiter",
                "--max-args", "--max-procs", "--max-lines", "--replace", "--eof", "--max-chars", "-j", "--jobs"}


def _run_by(args: list[Word], valued: set[str]) -> list[Word]:
    """The command a runner (xargs, parallel) runs: its words after the runner's own options."""
    i = 0
    while i < len(args) and args[i].text.startswith("-") and args[i].text != "-":
        i += 2 if args[i].text in valued else 1
    return args[i:]


def _runs_rm(words: list[Word]) -> bool:
    """Whether a command run by another (find -exec, xargs) is rm, or a shell whose script mentions rm."""
    if not words:
        return False
    i = _past_wrappers(words, 0)
    if i >= len(words):
        return False
    name = os.path.basename(words[i].text)
    if name == "rm":
        return True
    return name in SHELLS | {"eval"} and any(_RM_WORD.search(w.text) for w in words[i + 1:])


def _past_wrappers(words: list[Word], i: int) -> int:
    while i < len(words) and words[i].bare and os.path.basename(words[i].text) in WRAPPERS:
        wrapper = os.path.basename(words[i].text)
        i += 1
        positional = WRAPPER_ARGS.get(wrapper, 0)
        while i < len(words):
            t = words[i].text
            if t.startswith("-") and t != "-":
                i += 2 if t in WRAPPER_VALUED else 1
            elif wrapper == "env" and _ASSIGN.match(t):
                i += 1
            elif positional:
                positional -= 1
                i += 1
            else:
                break
    return i


def _rm(args: list[Word], ctx: _Context) -> str | None:
    if ctx.in_loop:
        return "rm inside a for/while/until loop: each path is built at run time"
    if ctx.danger:
        return ("rm chained after another command with ';' or a newline (or '||', '&', '|'): it runs whether or "
                "not that command did what it should; chain with && or run rm as its own command")
    recursive, targets, options = False, [], True
    for w in args:
        t = w.text
        if options and t == "--":
            options = False
        elif options and t.startswith("--") and w.bare:
            recursive |= t == "--recursive"
        elif options and t.startswith("-") and len(t) > 1 and w.bare:
            recursive |= "r" in t or "R" in t
        else:
            targets.append(w)
    for w in targets:
        if w.subs or "`" in w.expanded_text():
            return f"a command substitution in an rm target ({w.text}): the path is computed at run time"
        if _BRACES.search(w.expanded_text()):
            return f"a brace expansion in an rm target ({w.text}): write each path out"
        if w.parts and w.parts[0][1] == "" and w.text.startswith("~") and not re.match(r"~(/|$)", w.text):
            return f"an rm target {w.text}: only ~ and ~/... name a folder you can read off the command"
    if recursive:
        for w in targets:
            if what := _too_wide(w, ctx):
                return f"rm -r of {what}"
    for w in targets:
        for m in _EXPANSION.finditer(w.expanded_text()):
            guarded = _GUARDED.fullmatch(m.group(1)) if m.group(1) is not None else None
            if guarded is None:
                var = m.group(2) or m.group(1)
                return (f"an unguarded variable in an rm target ({m.group(0)} in {w.text}): write \"${{{var}:?}}\" "
                        f"and set {var} earlier in the same command")
            var = guarded.group(1)
            if ctx.assigned.get(var) is None:
                why = "computed by a command other than mktemp" if var in ctx.assigned else \
                      "not set earlier in this command"
                return f"rm of \"${{{var}:?}}\", a variable {why}"
    return None


def _var(m: re.Match) -> str | None:
    """The variable an expansion reads, when its value is the variable's own: $X, ${X}, ${X:?...}."""
    if m.group(2):
        return m.group(2)
    inner = m.group(1)
    if _NAME.fullmatch(inner):
        return inner
    g = _GUARDED.fullmatch(inner)
    return g.group(1) if g else None


def _too_wide(w: Word, ctx: _Context) -> str | None:
    """What `w` names when it is /, ~, $HOME or a folder above it, or a repo root (a folder holding .git), after
    a trailing `/`, `/*` or `/.` is stripped; None otherwise, or when a variable's value is unknown."""
    home = Path.home()
    text = w.expanded_text()
    for m in reversed(list(_EXPANSION.finditer(text))):
        var = _var(m)
        if var == "HOME" and "HOME" not in ctx.assigned:
            value = str(home)
        elif var and ctx.assigned.get(var):
            value = ctx.assigned[var]
        else:
            return None  # the variable rule decides
        text = text[:m.start()] + value + text[m.end():]
    if "\0" in text:
        text = w.text  # a quoted or escaped part is literal: read the word as typed
    if text == ".*" or text.endswith("/.*"):
        return f"{w.text} (a .* glob can reach ..)"
    while len(text) >= 2 and text.endswith(("/*", "/.")):
        text = text[:-2] or "/"
    if text and text.strip("/") == "":
        return f"{w.text} (the root folder)"
    text = text.rstrip("/")
    if text == "~" or text.startswith("~/"):
        text = os.path.expanduser(text)
    if text == "":
        return None
    p = Path("." if text == "*" else text)
    if not p.is_absolute():
        if ctx.cwd is None:
            return None
        p = ctx.cwd / p
    p = Path(os.path.normpath(p))
    if p == home or home.is_relative_to(p):
        return f"{w.text} (the home folder, or a folder above it)"
    if (p / ".git").exists():
        return f"{w.text} (a repo root: {p} holds .git)"
    return None


# ---------------------------------------------------------------- the release rule

_KEYWORDS = {"if", "then", "elif", "else", "fi", "while", "until", "do", "done", "esac", "{", "}", "!"}


@dataclass
class Command:
    """One simple command of a shell text."""
    name: str | None                 # its first word, without its folder; None when only running gives it
    args: list[Word]
    known: dict[str, str | None]     # the variables set before it; None: a value that only running gives
    at: Path | None                  # where it runs; None when the text does not say
    writes: bool                     # it sends its output into a file


def commands(command: str, at: Path | None, assigned: dict[str, str | None] | None = None) -> Iterator[Command]:
    """Every simple command of a shell text, in its order, those in substitutions, `bash -c` and `eval` among them."""
    known, words, redir, writes, outside = dict(assigned or {}), [], "", False, []
    for kind, tok in lex(command) + [("op", "\n")]:
        if kind == "redir":
            redir = tok
            continue
        if kind == "word":
            for body in tok.subs:
                yield from commands(body, at, known)
            if redir:
                writes |= redir in (">", ">>", "&>", "&>>", ">|", "<>") and tok.text != "/dev/null"
                redir = ""
            elif tok.bare and tok.text == "{" and words and words[0].text == "function":
                words = []
            elif words or not (tok.bare and tok.text in _KEYWORDS):
                words.append(tok)
            continue
        if words and _assignments_only(words):
            _assign(words[1:] if words[0].text in DECLARE else words, known)
        elif words:
            i = 0
            while i < len(words) and _ASSIGN.match(words[i].text) and words[i].parts[0][1] == "":
                i += 1
            if run := words[_past_wrappers(words, i):]:
                first = literal(run[0], known)
                name, args = first and os.path.basename(first), run[1:]
                yield Command(name, args, dict(known), at, writes)
                if name in ("cd", "pushd"):
                    to = literal(args[0], known) if args else None
                    at = Path(to) if to and os.path.isabs(to) else at / to if at and to else None
                elif name == "eval":
                    yield from commands(" ".join(w.text for w in args), at, known)
                elif name in SHELLS:
                    for flag, body in zip(args, args[1:]):
                        if re.fullmatch(r"-[a-z]*c", flag.text):
                            yield from commands(body.text, at, known)
        words, writes = [], False
        if tok == "(":
            outside.append(at)
        elif tok == ")" and outside:
            at = outside.pop()  # a `cd` in a subshell ends with it


def _assign(words: list[Word], known: dict[str, str | None]) -> None:
    for w in words:
        (first, quote), *more = _pieces(w)
        name, _, value = first.partition("=")
        now = literal(Word([(value, quote)] * bool(value) + more, w.subs), known)
        if name.endswith("+"):
            name = name[:-1]
            now = None if now is None or known.get(name) is None else known[name] + now
        known[name] = now


def _pieces(w: Word) -> list[tuple[str, str]]:
    """The word's parts with neighbours of one quoting put together: `lex` gives what is not quoted letter by letter."""
    return [("".join(t for t, _ in same), quote) for quote, same in itertools.groupby(w.parts, key=lambda p: p[1])]


def literal(w: Word, known: dict[str, str | None]) -> str | None:
    """The one text a word stands for, its variables filled in; None when only running gives it, or when it is several."""
    if w.subs:
        return None
    out = ""
    for n, (text, quote) in enumerate(_pieces(w)):
        if quote == "" and _BRACES.search(text):
            return None
        if quote != "'":
            for m in reversed(list(_EXPANSION.finditer(text))):
                var = _var(m)
                value = known[var] if var in known else str(Path.home()) if var == "HOME" else None
                if value is None or (quote == "" and re.search(r"\s", value)):
                    return None
                text = text[:m.start()] + value + text[m.end():]
            if n == 0 and quote == "" and re.match(r"~(/|$)", text):
                text = str(Path.home()) + text[1:]
        out += text
    return out


GH_LONG = {"--repo", "--notes", "--notes-file", "--title", "--target", "--discussion-category", "--notes-start-tag", "--tag"}
GH_SHORT = "RnFt"
"""Flags of `gh release` that take a value: the rest of their own word, or the next one."""
READS = {"cd", "pushd", "popd", "echo", "printf", "ls", "pwd", "date", "sha256sum", "cat", "test", "[", "true", ":", "set", "basename", "dirname"}
"""Commands that change no file, unless they send their output into one."""
_RELEASING = re.compile(r"\bgh\b.*\brelease\b.*\b(?:create|new|upload)\b", re.S)


def _gh_words(c: Command) -> tuple[list[str | None], dict[str, str | None]]:
    """What a `gh` command says beside its flags, and the values of its long flags."""
    said, flags, i = [], {}, 0
    while i < len(c.args):
        text = c.args[i].text
        i += 1
        if not text.startswith("-") or text == "-":
            said.append(literal(c.args[i - 1], c.known))
        elif text.startswith("--"):
            name, eq, value = text.partition("=")
            if eq or name not in GH_LONG:
                flags[name] = value
            elif i < len(c.args):
                flags[name] = literal(c.args[i], c.known)
                i += 1
        elif (letter := next((n for n, x in enumerate(text) if n and x in GH_SHORT), None)) and letter == len(text) - 1:
            i += 1
    return said, flags


def release_check(cfg, command: str, cwd: str | os.PathLike | None = None) -> str | None:
    """Why a `gh release create` or `upload` of datasets may not run: its files are not those that `factory data check
    --release` said yes to (gates.py). None for every other command."""
    from . import gates
    if cfg.comparison is None or not re.search(r"\bgh\b", command):
        return None
    before: list[str] = []  # what ran by then and could have changed a file
    try:
        for c in commands(command, Path(cwd) if cwd else None):
            text = " ".join(w.text for w in c.args)
            if (c.name in ("xargs", "parallel", "find") and _RELEASING.search(text)) or (c.name in SHELLS and " -c " not in f" {text} " and _RELEASING.search(command)):
                return f"a release through {c.name}: what goes out cannot be read from the command, run gh itself"
            if c.name is None and _RELEASING.search(f"gh {text}"):
                return "the name of the command cannot be read: write gh itself"
            said, flags = _gh_words(c) if c.name == "gh" else ([], {})
            if said[:1] == ["release"] and said[1:2] and said[1] in ("create", "new", "upload"):
                if reason := gates.may_go_out(cfg, said[2] if said[2:] else None, said[3:], c.at, before):
                    return reason
            elif said[:2] == ["release", "edit"] and "--tag" in flags and gates.is_dataset_tag(cfg, flags["--tag"]):
                return "a release does not become a dataset release by a new tag: create it under its own, once its data was checked"
            if c.writes or c.name not in READS and (c.name != "gh" or "download" in said):
                before.append(c.name or "a command whose name cannot be read")
    except Exception as exc:  # not foreseen: a release that nobody could read does not pass as one that was checked
        if re.search(r"\bgh\b.*\brelease\b", command, re.S):
            return f"the release command could not be read ({type(exc).__name__}: {exc}); write it plainly"
    return None


CHECKS = {"rm": lambda cfg, command, cwd: rm_check(command, cwd), "release": release_check}
"""Named checks a `[[guard.rules]]` entry can use instead of a pattern: name -> fn(cfg, command, cwd) -> reason."""
