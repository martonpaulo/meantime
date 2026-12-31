#!/usr/bin/env python3
"""Which commands and reads would show a secret in the conversation (#3166). Pure: it runs and reads nothing.

`judge(command)` gives the first part of a Bash command line whose output would show a secret, with the safe form to use
instead, or None. `judge_path(path)` does the same for a file the Read or Grep tool opens.

A secret comes from a command that prints one (`gh auth token`), from the whole environment (`env`), from a known
sign-in file (`.env`, `rclone.conf`, a private SSH key) or from a variable that holds one. It is shown when that output
reaches the conversation: directly, or through a program that prints what it reads (`cat`, `grep`, `jq`). It is not
shown when it goes into a variable, a file or any other program, so `x=$(gh auth token)` and `gh auth token | docker
login --password-stdin` pass. The command inside `ssh HOST '...'`, `bash -c '...'`, a here-document a shell reads,
`$(...)`, `<(...)` and `( ... )` is judged the same way.

shortcut: a script file, Python code and a file's own `source` are not read here; the mask after the command
(`secret_mask.py`) covers what they print. Extend this parser when a form that the mask cannot recognise is met.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import PurePosixPath

SHOWN = 160  # characters of the refused command the refusal repeats
DEPTH = 6  # nested commands read before the parser stops
SHELLS = {"sh", "bash", "zsh", "dash", "ksh"}
# Programs that print the text they read. Any other program takes the secret as its input, which is allowed.
FILTERS = {"cat", "grep", "egrep", "fgrep", "zgrep", "rg", "ag", "ack", "sed", "gsed", "awk", "gawk", "mawk", "head", "tail",
           "less", "more", "bat", "tee", "cut", "tr", "sort", "uniq", "nl", "tac", "rev", "fold", "fmt", "column", "paste",
           "jq", "yq", "strings", "base64", "xxd", "od", "hexdump", "diff", "comm", "sponge", "pbpaste"}
# Filters whose first operand is a pattern or a program, never a file, unless an option already gave it.
PATTERN_FIRST = {"grep", "egrep", "fgrep", "zgrep", "rg", "ag", "ack", "sed", "gsed", "awk", "gawk", "mawk", "jq", "yq", "tr"}
PATTERN_OPTION = re.compile(r"^(?:-[A-Za-z]*[ef]|--(?:regexp|file|expression|from-file)(?:=.*)?)$")
# A filter that prints a count, a file name or nothing. `-L` and `-l` name files, `-c` counts, `-q` is silent.
SILENT_SEARCH = re.compile(r"^(?:-[A-Za-z]*[cqlL][A-Za-z]*|--(?:count|quiet|silent|files-with-matches|files-without-match))$")
SEARCHES = {"grep", "egrep", "fgrep", "zgrep", "rg"}
PRINTERS = {"echo", "printf", "print"}
KEYWORDS = {"do", "then", "else", "elif", "if", "while", "until", "!", "{", "}", "time", "coproc"}
# Programs that run the command after them, with their options that take a value.
WRAPPERS = {"sudo": "ugChpRrTtUD", "command": "", "exec": "a", "nohup": "", "builtin": "", "nice": "n", "ionice": "cn", "stdbuf": "ioe",
            "timeout": "ks", "gtimeout": "ks", "caffeinate": "tw", "xargs": "nIiLPdEesaJRS", "env": "uCSP", "heavy.sh": ""}
TIMED = {"timeout", "gtimeout", "heavy.sh"}  # their first operand is a number of seconds
SSH_VALUE = set("BbcDEeFIiJLlmOoPpQRSWw")
SECRET_WORD = r"(?:TOKEN|SECRET|PASSWORD|PASSWD|PASSPHRASE|API_?KEY|ACCESS_?KEY|PRIVATE_?KEY|CREDENTIALS?)"
# Any case (#3305), but a lowercase name that starts with one plain secret word and ends in no other is a loop's
# `$token` or `$token_count`, never a secret: `$api_key`, `$secret_key` and `$gh_token_2` stay secret (#3307).
PLAIN_WORD = r"(?:token|secret|password|passwd|passphrase|credentials?)"
SECRET_NAME = re.compile(rf"(?!(?-i:{PLAIN_WORD}(?:_(?!(?:\w*_)?(?:key|{PLAIN_WORD})(?:_|$))[a-z0-9_]+)?$))"
                         rf"(?:^|.*_){SECRET_WORD}(?:_[A-Z0-9]+)?$", re.I)
SAFE_ENV_NAMES = 'the names alone, `env | cut -s -d= -f1`, or a test of one: `[ -n "$NAME" ] && echo set`'
SAFE_CAPTURE = ("hand it straight to the program that needs it, `x=$(COMMAND)` or `COMMAND | PROGRAM`, and never print it; "
                "to test that it exists, `COMMAND >/dev/null 2>&1 && echo present`")
SAFE_FILE = ("the names alone, `cut -s -d= -f1 FILE`; a count, `grep -c NAME FILE`; or let the program that needs the file "
             "read it itself")


@dataclass
class Word:
    """One shell word: its TEXT without quotes, the LIVE part a shell expands, and the commands inside `$(...)`."""
    text: str = ""
    live: str = ""
    inner: list[str] = field(default_factory=list)
    quoted: bool = False


@dataclass
class Command:
    words: list[Word] = field(default_factory=list)
    out: list[tuple[str, str]] = field(default_factory=list)  # (descriptor, target) of each output redirection
    reads: list[Word] = field(default_factory=list)  # `< FILE`
    given: list[Word] = field(default_factory=list)  # `<<< WORD`
    documents: list[tuple[bool, str]] = field(default_factory=list)  # (expands, body) of each here-document
    group: str | None = None  # the text of `( ... )`

    def filled(self) -> bool:
        return bool(self.words or self.group is not None or self.out or self.reads or self.given or self.documents)


def closing(text: str, index: int, end: str = ")") -> int:
    """The index of the `)` that closes what opened before INDEX, or the text's length."""
    depth, quote = 1, ""
    opener = "(" if end == ")" else "{"
    while index < len(text):
        char = text[index]
        if char == "\\" and quote != "'":
            index += 2
            continue
        if quote:
            quote = "" if char == quote else quote
        elif char in "'\"":
            quote = char
        elif char == opener:
            depth += 1
        elif char == end:
            depth -= 1
            if depth == 0:
                return index
        index += 1
    return len(text)


def substitution(text: str, index: int, word: Word) -> int | None:
    """Read `$(...)` or a backtick form at INDEX into WORD and give the index after it, or None for plain text."""
    if text.startswith("$(", index):
        end = closing(text, index + 2)
        word.inner.append(text[index + 2:end])
    elif text[index] == "`":
        end = text.find("`", index + 1)
        end = len(text) if end < 0 else end
        word.inner.append(text[index + 1:end])
    elif text.startswith("${", index):
        end = closing(text, index + 2, "}")
        word.text += text[index:end + 1]
        word.live += text[index:end + 1]
        return end + 1
    else:
        return None
    word.live += " "
    return end + 1


def read_word(text: str, index: int) -> tuple[Word, int]:
    word = Word()
    while index < len(text):
        char = text[index]
        if char in " \t\r\n;&|()<>":
            break
        if char == "\\":
            if text[index + 1:index + 2] != "\n":
                word.text += text[index + 1:index + 2]
            index += 2
        elif char == "'":
            end = text.find("'", index + 1)
            end = len(text) if end < 0 else end
            word.text += text[index + 1:end]
            word.quoted, index = True, end + 1
        elif char == '"':
            word.quoted = True
            index += 1
            while index < len(text) and text[index] != '"':
                if text[index] == "\\" and text[index + 1:index + 2] in tuple('$`"\\\n'):
                    word.text += text[index + 1].replace("\n", "")
                    index += 2
                    continue
                after = substitution(text, index, word)
                if after is None:
                    word.text += text[index]
                    word.live += text[index]
                    after = index + 1
                index = after
            index += 1
        else:
            after = substitution(text, index, word)
            if after is None:
                word.text += char
                word.live += char
                after = index + 1
            index = after
    return word, index


def parse(text: str) -> list[list[Command]]:
    """The pipelines of TEXT, each a list of its commands."""
    pipelines: list[list[Command]] = []
    line, now = [], Command()
    waiting: list[tuple[Command, str, bool, bool]] = []  # here-documents whose body starts at the next line
    index = 0

    def close(piped: bool) -> None:
        nonlocal line, now
        if now.filled():
            line.append(now)
        now = Command()
        if not piped and line:
            pipelines.append(line)
            line = []

    while index < len(text):
        char = text[index]
        if char in " \t\r":
            index += 1
        elif char == "\\" and text[index + 1:index + 2] == "\n":
            index += 2
        elif char == "\n":
            index += 1
            for command, delimiter, tabs, expands in waiting:
                body = []
                while index < len(text):
                    end = text.find("\n", index)
                    end = len(text) if end < 0 else end
                    row, index = text[index:end], end + 1
                    if (row.lstrip("\t") if tabs else row).strip() == delimiter:
                        break
                    body.append(row)
                command.documents.append((expands, "\n".join(body)))
            waiting = []
            if not (line and not now.filled()):  # a line that ends in `|` goes on
                close(False)
        elif char == "#" and (index == 0 or text[index - 1] in " \t\n;&|("):
            end = text.find("\n", index)
            index = len(text) if end < 0 else end
        elif text.startswith("&>", index) or text.startswith(">&", index) or char == ">" or \
                (char.isdigit() and re.match(r"\d+>", text[index:]) and (index == 0 or text[index - 1] in " \t\n;&|()")):
            found = re.match(r"(&>>?|\d*>>?[&|]?)", text[index:])
            mark = found.group(1)
            index += len(mark)
            if text.startswith("(", index):  # `>(program)`: the output goes into that program
                end = closing(text, index + 1)
                now.out.append(("1", f">({text[index + 1:end]})"))
                index = end + 1
                continue
            while text[index:index + 1] in (" ", "\t"):
                index += 1
            word, index = read_word(text, index)
            digits = re.match(r"\d*", mark).group(0) or "1"
            both = mark.startswith("&") or (mark.endswith("&") and not word.text.isdigit() and word.text != "-")
            target = f"&{word.text}" if mark.endswith("&") and word.text.isdigit() else word.text
            now.out += [("1", target), ("2", target)] if both else [(digits, target)]
        elif char == "<":
            if text.startswith("<(", index):
                end = closing(text, index + 2)
                now.words.append(Word(inner=[text[index + 2:end]], live=" "))
                index = end + 1
                continue
            mark = re.match(r"<<<|<<-?|<[&>]?", text[index:]).group(0)
            index += len(mark)
            while text[index:index + 1] in (" ", "\t"):
                index += 1
            word, index = read_word(text, index)
            if mark == "<<<":
                now.given.append(word)
            elif mark.startswith("<<"):
                waiting.append((now, word.text, mark == "<<-", not word.quoted))
            elif mark == "<":
                now.reads.append(word)
        elif char == "(":
            end = closing(text, index + 1)
            if now.words and not text[index + 1:end].strip():  # `name()` opens a function
                now = Command()
            elif now.words:  # an array, a pattern or arithmetic: its text runs nothing by itself
                now.words.append(Word(inner=[text[index + 1:end]] if now.words[-1].text.endswith("=") else [], live=" "))
            else:
                now.group = text[index + 1:end]
            index = end + 1
        elif char == ")":  # the end of a `case` pattern
            now = Command()
            index += 1
        elif char == "|" and not text.startswith("||", index):
            index += 2 if text.startswith("|&", index) else 1
            close(True)
        elif char in ";&|":
            index += 1
            close(False)
        else:
            word, after = read_word(text, index)
            index = max(after, index + 1)
            if not now.words and now.group is None and word.text in KEYWORDS and not word.quoted:
                continue
            now.words.append(word)
    close(False)
    return pipelines


ASSIGNMENT = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)\+?=")


def assigned(words: list[Word]) -> int:
    """How many leading words are `NAME=value`."""
    count = 0
    while count < len(words) and ASSIGNMENT.match(words[count].text):
        count += 1
    return count


def unwrapped(words: list[Word]) -> list[Word]:
    """The words of the command itself, without assignments and wrappers. `env` alone stays: it prints."""
    while True:
        words = words[assigned(words):]
        if not words:
            return []
        name = PurePosixPath(words[0].text).name
        if name not in WRAPPERS:
            return words
        values, index = WRAPPERS[name], 1
        while index < len(words) and words[index].text.startswith("-") and words[index].text != "-":
            option = words[index].text
            index += 2 if len(option) == 2 and option[1] in values else 1
        if name in TIMED:
            index += 1
        rest = words[index:]
        if name == "env" and not rest[assigned(rest):]:
            return words[:1]
        if name == "command" and any(word.text in ("-v", "-V") for word in words[1:index]):
            return []
        words = rest


def plain(texts: list[str]) -> list[str]:
    """The words that are not options."""
    return [text for text in texts if not text.startswith("-")]


def has(texts: list[str], letters: str, *names: str) -> bool:
    return any(text in names or (re.match(r"^-[A-Za-z]+$", text) and set(text[1:]) & set(letters)) for text in texts)


def prints_secret(texts: list[str]) -> str | None:
    """The kind of secret a command prints, or None. The one list of such commands."""
    name, rest = PurePosixPath(texts[0]).name, texts[1:]
    if "--help" in rest or "-h" in rest:
        return None
    bare = plain(rest)
    joined = " ".join(bare)
    if name == "env" and not rest:
        return "environment"
    if name == "printenv":
        return "environment" if not bare or any(SECRET_NAME.match(text) for text in bare) else None
    if name in {"export", "declare", "typeset"} and not bare and set("".join(rest)) <= set("-px"):
        return "environment"
    if name == "set" and not rest:
        return "environment"
    if name == "rclone":
        return "command" if re.search(r"\bconfig (?:show|dump)\b|^reveal\b", joined) else None
    if name == "security":
        if bare[:1] and re.fullmatch(r"find-(?:generic|internet)-password", bare[0]) and has(rest, "wg"):
            return "command"
        return "command" if bare[:1] == ["dump-keychain"] and has(rest, "d") else None
    if name == "gh":
        if bare[:2] == ["auth", "token"] or joined.startswith("auth git-credential get"):
            return "command"
        return "command" if bare[:2] == ["auth", "status"] and has(rest, "t", "--show-token") else None
    if name == "git":
        return "command" if "credential fill" in joined else None
    if name == "gcloud":
        return "command" if re.search(r"\bprint-(?:access|identity|refresh)-token\b|\bconfig-helper\b"
                                      r"|\bsecrets versions access\b", joined) else None
    if name == "op":
        return "command" if bare[:1] == ["read"] or (bare[:2] == ["item", "get"] and "--reveal" in rest) else None
    if name == "bw":
        return "command" if bare[:1] == ["get"] else None
    if name == "bws":  # Secrets Manager prints each value its token reads (#3271)
        pairs = zip(bare, bare[1:])  # anywhere: an option's value, `--output json`, may stand before the pair
        return "command" if any(pair in BWS_READS for pair in pairs) else None
    if name == "aws":
        return "command" if re.search(r"\bsecretsmanager get-secret-value\b|\becr get-login-password\b"
                                      r"|\bconfigure get \S*(?:secret|token)|\bconfigure export-credentials\b", joined) else None
    if name == "az":
        return "command" if "account get-access-token" in joined else None
    if name == "secret-tool":
        return "command" if bare[:1] == ["lookup"] else None
    if name == "pass":
        return "command" if bare[:1] == ["show"] else None
    if name in {"gpg", "gpg2"}:
        return "command" if any(text.startswith("--export-secret") for text in rest) else None
    return None


BWS_READS = {("secret", "get"), ("secret", "list"), ("get", "secret"), ("list", "secrets")}
EXAMPLE = re.compile(r"\.(?:example|sample|template|dist|defaults?|schema)$", re.I)
SSH_PUBLIC = re.compile(r"^(?:.*\.pub|.*known_hosts.*|config(?:\..*)?|config\.d|authorized_keys.*|allowed_signers|environment|rc|README.*)$")
KEY_NAME = re.compile(r"^id_(?:rsa|dsa|ecdsa|ed25519)(?:[_-].*)?$")
SIGN_IN_NAMES = {"rclone.conf", ".netrc", "_netrc", ".git-credentials", ".pgpass", ".credentials.json",
                 "application_default_credentials.json"}
SIGN_IN_ENDS = ("/gh/hosts.yml", "/.aws/credentials", "/.docker/config.json", "/gcloud/credentials.db")


def sign_in_file(path: str) -> bool:
    """Whether PATH, as written, is a file that holds a sign-in. Nothing on disk is read."""
    path = path.split("::")[0].rstrip("/")
    name = PurePosixPath(path).name
    if not name or EXAMPLE.search(name):
        return False
    if name == ".env" or name.startswith(".env.") or name in SIGN_IN_NAMES or name.endswith(".p8"):
        return True
    if any(("/" + path).endswith(end) for end in SIGN_IN_ENDS):
        return True
    if KEY_NAME.match(name) and not name.endswith(".pub"):
        return True
    return "/.ssh/" in "/" + path and not SSH_PUBLIC.match(name) and "/config.d/" not in path


def names_only(words: list[Word]) -> bool:
    """`cut -s -d= -f1`: only the names of `NAME=value` lines."""
    texts = [word.text for word in words]
    if PurePosixPath(texts[0]).name != "cut":
        return False
    joined = " ".join(texts[1:])
    return bool(re.search(r"(?:^|\s)-s\b|--only-delimited", joined) and re.search(r"-s?d ?=(?:\s|$)", joined + " ")
                and re.search(r"-f ?1(?:\s|$)", joined + " "))


def silent(words: list[Word]) -> bool:
    """A filter that prints no text of what it reads."""
    name = PurePosixPath(words[0].text).name
    texts = [word.text for word in words[1:]]
    return names_only(words) or (name in SEARCHES and any(SILENT_SEARCH.match(text) for text in texts)) or \
        (name in {"sed", "gsed"} and any(re.match(r"^(?:-[A-Za-z]*i.*|--in-place.*)$", text) for text in texts))


def files_read(words: list[Word]) -> list[str]:
    """The files a filter opens, as written."""
    name = PurePosixPath(words[0].text).name
    texts = [word.text for word in words[1:]]
    found, options = [], True
    for text in texts:
        if options and text == "--":
            options = False
        elif not options or not text.startswith("-"):
            found.append(text)
    if name in PATTERN_FIRST and not any(PATTERN_OPTION.match(text) for text in texts):
        found = found[1:]
    return found


def remote(words: list[Word]) -> tuple[str, bool] | None:
    """The command text `ssh` sends to the other computer, and whether a shell there reads stdin instead."""
    index = 1
    while index < len(words) and words[index].text.startswith("-"):
        option = words[index].text
        index += 2 if len(option) == 2 and option[1] in SSH_VALUE else 1
    rest = words[index + 1:]
    return (" ".join(word.text for word in rest), not rest) if index < len(words) else None


def shell_text(words: list[Word]) -> str | None:
    """The text of `bash -c TEXT`, also `-lc`."""
    for index, word in enumerate(words[1:], 1):
        if not word.text.startswith("-") or word.text.startswith("--"):
            return None
        if "c" in word.text[1:]:
            return words[index + 1].text if index + 1 < len(words) else None
    return None


def visible(command: Command, after: bool, descriptor: str = "1") -> bool:
    """Whether what COMMAND writes to DESCRIPTOR reaches the conversation, AFTER being that of its stdout."""
    places = {"1": after, "2": True}
    for number, target in command.out:
        if target in ("/dev/stdout", "/dev/stderr", "/dev/tty"):
            target = {"/dev/stdout": "&1", "/dev/stderr": "&2", "/dev/tty": "&2"}[target]
        if target.startswith(">("):
            places[number] = _shown(target[2:-1], True, 0, set(), piped=True) is not None
        else:
            places[number] = places.get(target[1:], True) if target.startswith("&") else False
    return places.get(descriptor, True)




def shows_variable(live: str, tainted: set[str]) -> str | None:
    """The variable whose value LIVE expands and that holds a secret. `${#x}` and `${x:+set}` show none."""
    for found in re.finditer(r"\$(?:\{(?P<braced>[A-Za-z_][A-Za-z0-9_]*)(?P<how>[^}]*)\}|(?P<plain>[A-Za-z_][A-Za-z0-9_]*))", live):
        name, how = found["braced"] or found["plain"], found["how"] or ""
        if not how.startswith((":+", "+")) and (name in tainted or SECRET_NAME.match(name)):
            return name
    return None


Found = tuple[str, str]  # (the part that shows a secret, the safe form)


def _command(command: Command, shown: bool, depth: int, tainted: set[str], piped: bool) -> tuple[Found | None, bool]:
    """What COMMAND shows itself, and whether its stdout carries a secret into the next command.
    PIPED: a secret arrives on its stdin."""
    out, err = visible(command, shown), visible(command, shown, "2")
    if command.group is not None:
        found = _shown(command.group, out, depth + 1, tainted, piped)
        return found, not out and _shown(command.group, True, depth + 1, tainted, piped) is not None
    for word in command.words + command.given:
        for inner in word.inner:  # what `$(...)` writes to stderr is shown, whatever takes its stdout
            found = _shown(inner, False, depth + 1, set(tainted))
            if found:
                return found, True
    leading = assigned(command.words)
    words = unwrapped(command.words)
    line = " ".join(word.text for word in command.words)
    if not words:
        for word in command.words[:leading]:
            if any(_shown(inner, True, depth + 1, set(tainted)) for inner in word.inner) or \
                    (shows_variable(word.live, tainted) and word.inner == []):
                tainted.add(ASSIGNMENT.match(word.text).group(1))
        words = [Word("cat")] if command.reads or command.documents or command.given else []
        if not words or command.words:
            return None, False
    name = PurePosixPath(words[0].text).name
    texts = [word.text for word in words]
    if name in {"export", "local", "declare", "typeset", "readonly"}:
        for word in words[1:]:
            if ASSIGNMENT.match(word.text) and any(_shown(inner, True, depth + 1, set(tainted)) for inner in word.inner):
                tainted.add(ASSIGNMENT.match(word.text).group(1))
    carried: Found | None = None
    inline, stdin_code = None, False
    if name in SHELLS:
        inline = shell_text(words)
        stdin_code = inline is None and not [text for text in plain(texts[1:]) if text != "-"]
    elif name in {"ssh", "autossh"}:
        sent = remote(words)
        if sent:
            inline, stdin_code = (None, True) if sent[1] else (sent[0], False)
            if inline:
                first = unwrapped((parse(inline) or [[Command()]])[0][0].words)
                stdin_code = bool(first) and PurePosixPath(first[0].text).name in SHELLS and shell_text(first) is None
    elif name == "eval":
        inline = " ".join(texts[1:])
    if inline:
        carried = _shown(inline, True, depth + 1, set(tainted), piped)
    if stdin_code and carried is None:
        for expands, body in command.documents:
            carried = carried or _shown(body, True, depth + 1, set(tainted))
        for word in command.given:
            carried = carried or _shown(word.text, True, depth + 1, set(tainted))
    kind = prints_secret(texts)
    if kind:
        safe = SAFE_ENV_NAMES if kind == "environment" else SAFE_CAPTURE
        carried = (line, safe)
        if name == "security" and has(texts[1:], "g") and err:  # `-g` writes the password to stderr
            return carried, True
    if name in PRINTERS:
        for word in words[1:]:
            for inner in word.inner:
                carried = carried or _shown(inner, True, depth + 1, set(tainted))
            variable = shows_variable(word.live, tainted)
            if variable and carried is None:
                carried = (line, f'`[ -n "${variable}" ] && echo set`, which tells that it exists and never prints it')
    if name in FILTERS and not silent(words):
        if piped:
            carried = carried or (line, SAFE_CAPTURE)
        for path in files_read(words) + [word.text for word in command.reads]:
            if carried is None and sign_in_file(path):
                carried = (line, SAFE_FILE)
        for word in words[1:] + command.given:
            for inner in word.inner:
                carried = carried or _shown(inner, True, depth + 1, set(tainted))
        if any(shows_variable(word.live, tainted) for word in command.given):
            carried = carried or (line, SAFE_CAPTURE)
        for expands, body in command.documents:
            if expands and carried is None:
                document = Word()
                index = 0
                while index < len(body):
                    after = substitution(body, index, document)
                    if after is None:
                        document.live += body[index]
                        after = index + 1
                    index = after
                for inner in document.inner:
                    carried = carried or _shown(inner, True, depth + 1, set(tainted))
                if shows_variable(document.live, tainted):
                    carried = carried or (line, SAFE_CAPTURE)
    if carried and out:
        return carried, True
    into = visible(command, True)  # without the conversation: does stdout still reach the next command?
    return None, carried is not None and into


def _shown(text: str, shown: bool, depth: int, tainted: set[str], piped: bool = False) -> Found | None:
    if depth > DEPTH:
        return None
    for pipeline in parse(text):
        source: Found | None = None
        carries = piped
        for index, command in enumerate(pipeline):
            last = index == len(pipeline) - 1
            found, carries = _command(command, shown and last, depth, tainted, carries)
            if found:
                return source or found
            if carries and source is None:
                part = " ".join(word.text for word in command.words) or "( ... )"
                source = _part(command, part, depth, tainted)
            if not carries:
                source = None
    return None


def _part(command: Command, part: str, depth: int, tainted: set[str]) -> Found:
    """The refusal of a secret that starts in COMMAND and is shown further down its pipe."""
    found, _ = _command(command, True, depth, set(tainted), False)
    return found or (part, SAFE_CAPTURE)


# A command line without any of these holds nothing to judge: most calls stop here.
TRIGGER = re.compile(
    r"\b(?:printenv|env|export|declare|typeset|rclone|security|secret-tool|gcloud|op|bws?|aws|az|pass|gpg2?)\b|\bset\s*(?:$|[|;&\n])"
    r"|\bauth\b|credential|\.env\b|hosts\.yml|\.ssh\b|\bid_(?:rsa|dsa|ecdsa|ed25519)|netrc|\.pgpass|\.p8\b|\.docker/config\.json"
    r"|\$\{?[A-Za-z_0-9]*(?i:" + SECRET_WORD + ")")  # `credential` after `_` and a lowercase name too (#3305)


def judge(command: str) -> Found | None:
    """The part of COMMAND that would show a secret in the conversation, and the safe form, or None."""
    return _shown(command, True, 0, set()) if TRIGGER.search(command) else None


def judge_path(path: str) -> Found | None:
    return (path, SAFE_FILE) if sign_in_file(path) else None


def refusal(found: Found) -> str:
    shown = " ".join(found[0].split())
    shown = shown if len(shown) <= SHOWN else shown[:SHOWN] + "..."
    return (f"Refused: `{shown}` would show a secret in this conversation, where it stays saved (#3166). No bypass lets it"
            f" through.\n  instead: {found[1]}.\n")
