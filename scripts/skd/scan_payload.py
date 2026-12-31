#!/usr/bin/env python3
"""Scan a payload about to be published on GitHub for sensitive data.

Reads the payload on stdin and reports each finding as its line, column, category and a masked
excerpt. The matched value is never printed.
Exit status: 0 clean, 1 findings, 2 usage error. With --redact it prints the payload itself, each
finding replaced by `[redacted <category>]`, and exits 0: the text to publish once the owner said
yes to publishing it without those values (#1266).

Categories:
  token              known token and key prefixes, credentials in URLs and assignments to a key
                     holding a secret word, with any prefix or suffix (DB_PASSWORD, GITHUB_TOKEN)
                     and a quote before the : or = ({"password": ...}, #771), except a value made
                     only of placeholder words that holds a fake marker (fake, test, example,
                     dummy, value, placeholder, synthetic, fixture, mock, stub, demo, #2439), never
                     one that merely contains such a word, nor
                     one of secret words alone (apikey + digits, #814),
                     and, after a secret-named key, an unquoted reference: a selector or call
                     (a.b.c, f(...)) or a bare name that itself names a secret (#564), or a quoted
                     secret-named field name such as "access_token", a key mapping (#647), or a
                     parameter label in a signature: the key opens a list or follows a label and the
                     value is only label words ending in ")" (#1019), or a typed parameter,
                     `label name: Type`, whose value is only an UpperCamelCase type (#2435), or a Go
                     composite literal (&pkg.Type{...}), or a value holding a \\xNN escape of a control
                     or non-ASCII byte, as in a generated protobuf descriptor (#2439). An absolute file path after
                     a secret-named key is still a token: name the variable for the file instead
                     (ISSUE_DATE_FILE, owner D78 A, #1317). On a minified line of a source file
                     the commit hook scans (MINIFIED_LINE characters or more), an unquoted value is
                     cut at its first code delimiter (, ; ( ) { } [ ] ! = < > & | ? :) and is code
                     when the rest is under 8 characters or a reference, as in a minified
                     comparison of two token fields (#2116)
  private-key        PEM private-key headers
  email              e-mail addresses, except noreply, example domains, placeholder local parts
                     (you@, user@, name@), Google Cloud service accounts (*.iam.gserviceaccount.com,
                     identifiers Google documents as safe to share, #582) and file names such as
                     Package@swift-5.7.swift
                     or systemd template instances such as <unit>@<instance>.service, and an exact
                     address a line of the repository's .skd-scan-allow-hosts records (#2545). The commit
                     hooks also pass any address in the owner's own private repository whose policy
                     records `- Personal data in commits: addresses allowed` (#3393); never a GitHub text
  home-path          /Users/<name>, /home/<name>, C:\\Users\\<name>, except a home folder that the owner's
                     own private repository names on a line of its .skd-scan-allow-hosts, as a
                     machine's shortcut table holds full paths on purpose (#3157)
  private-ip         RFC 1918 addresses
  host-name          mDNS host names (*.local) and this machine's host name. A product's fixed
                     server name ending in .local (never a host of the owner's network) is allowed
                     with --allow-host or a line of .skd-scan-allow-hosts at the root of the
                     checkout whose origin is the target (#615), or else of the target itself,
                     read with gh (a renamed repository, another checkout, #664); the machine's
                     name still is not, except in the owner's own private repository whose
                     file names it on a line of its own, as a device registry does (#3154). Every other *.local name stays a finding: it can name a
                     device on the owner's network. In a source file the commit hook scans (Swift,
                     Kotlin, Java, JavaScript, TypeScript, Go, Rust, C-family, Python, ...), a
                     member access of a property named local, an identifier outside every string
                     and comment followed by the line's end, a space, a separator or an operator,
                     is code, not a host (#702); the same text in a string, a comment, a URL or a
                     configuration file still is.
  device             computer and phone details: models, chips, memory. An operating-system
                     version is allowed, as a public bug report needs it. A memory size beside
                     a cloud machine (vCPU, VM, instance, an e2-/n2-/t2- machine type) is a
                     server's size, not the owner's device, and is not a finding (#542).
  personal-name      the names given with --name, and the owner's own names (git user.name and
                     the GitHub profile name) unless the target belongs to the owner (--owner).
                     git user.name is skipped in a cloud session (session_env.is_cloud) and
                     when it is an agent's name, such as Claude (#930, #935)
  private-repo-link  links to a --private-repo repository when the target is --public
  portuguese         a line that reads as Portuguese prose: two or more of its common words that
                     are not also English (inline code and links skipped) and more of them than
                     common English words. The owner's chat and Inbox words are restated in English,
                     never quoted (#1527); a Portuguese product term in an English sentence passes.
                     On for the command line, which every GitHub writer calls; --allow-portuguese
                     turns it off for a text that is the owner's own card (the Inbox, a cloud
                     queue item), and the library's Options leave it off (commit hooks, audits).

Device details recorded in docs/owner-environment.md are allowed when the target is
martonpaulo/workbench (formerly martonpaulo/skill-deck), the one private repository where the owner decided they may appear.
A device model (a laptop or phone model) is also allowed in any private repository the owner
owns (D32); the chip and memory stay findings there, and a model stays a finding in a public
repository or one whose visibility is unknown.

Only the owner's own models are findings: those docs/owner-environment.md names. A model the owner
does not have, such as an old desktop model in a clip-art title, is third-party data and passes; a chip or
a memory size stays a finding wherever it appears. When that file cannot be read, every model is a
finding (owner decision D13, #1075).
"""

from __future__ import annotations

import argparse
import ast
import faulthandler
import json
import re
import socket
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import gh_rest  # noqa: E402  gh without a cloud session's GH_TOKEN (#918)
import github_port  # noqa: E402
import session_env  # noqa: E402  the one reader of the session's environment (#1223)

DEVICE_HOME_REPOSITORIES = {"martonpaulo/workbench", "martonpaulo/skill-deck"}  # one repository, renamed (#705)
ALLOW_HOSTS_FILE = ".skd-scan-allow-hosts"
OWNER_ENVIRONMENT = Path(__file__).resolve().parents[3] / "docs" / "owner-environment.md"

PLACEHOLDER_USERS = {
    "user", "username", "you", "yourname", "your-name", "me", "name", "example", "runner",
    "shared", "public", "default", "all users", "owner", "someone", "foo", "jdoe", "john",
}
EXAMPLE_DOMAINS = ("example.com", "example.org", "example.net")
EXAMPLE_SUFFIXES = (".example", ".test", ".invalid", ".localhost", ".local")
PLACEHOLDER_LOCAL_PARTS = {
    "you", "user", "name", "username", "yourname", "your-name", "your.name", "your_name",
    "me", "someone", "somebody", "email", "mail",
}
# A domain whose last label is a source-file extension is a file name, not an address.
FILE_EXTENSIONS = {
    "swift", "json", "js", "mjs", "ts", "tsx", "jsx", "py", "rb", "go", "rs", "kt", "kts", "java",
    "md", "txt", "yml", "yaml", "toml", "lock", "plist", "png", "jpg", "jpeg", "gif", "svg", "pdf",
    "html", "css", "scss", "sh", "xcconfig", "strings", "storyboard", "xib", "h", "m", "mm", "c",
    "cpp", "zip", "tar", "gz",
}
# A domain whose last label is a systemd unit type is a template instance such as
# <unit>@<instance>.service, not an address (#546). See systemd.unit(5).
SYSTEMD_UNIT_TYPES = {
    "service", "socket", "timer", "target", "mount", "path", "slice", "scope", "device", "swap",
    "automount",
}
# A placeholder value is made only of these words, `x` runs, digits and separators (#771), and
# holds at least one FAKE_MARKER: secret words alone (`apikey` + digits) are a real value's shape,
# which the scanner before #771 reported (#814).
# shortcut: a word list, not entropy; upgrade to an entropy check if real values made of these words appear.
# A synthetic fixture value names what it stands for (`synthetic-access-token`, `mock-refresh-token`)
# with a marker word of the kind tests use (#2439).
PLACEHOLDER_WORDS = re.compile(
    r"(?:fake|test|example|dummy|value|placeholder|sample|synthetic|fixture|mock|stub|demo"
    r"|token|key|secret|password|api|access|refresh|auth|bearer|oauth|client|x)+",
    re.I,
)
FAKE_MARKER = re.compile(r"fake|test|example|dummy|value|placeholder|synthetic|fixture|mock|stub|demo", re.I)
PLACEHOLDER_VALUE = re.compile(r"^(?:[<${\[(*]|x{3,}|\.\.\.|example|changeme|redacted|your)", re.I)

TOKEN_PATTERNS = [
    re.compile(r"(?<![A-Za-z0-9_])gh[pousr]_[A-Za-z0-9]{30,}"),
    # A stateless GitHub App installation token, `ghs_<APP ID>_<JWT>`, whose digits and `_` stop the line above (#2325).
    re.compile(r"(?<![A-Za-z0-9_])ghs_[0-9]+_[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}"),
    re.compile(r"(?<![A-Za-z0-9_])github_pat_[A-Za-z0-9_]{22,}"),
    re.compile(r"(?<![A-Za-z0-9_-])sk-(?:ant-|proj-)?[A-Za-z0-9_-]{20,}"),
    re.compile(r"(?<![A-Za-z0-9])(?:AKIA|ASIA)[0-9A-Z]{16}(?![A-Za-z0-9])"),
    re.compile(r"(?<![A-Za-z0-9])xox[abprse]-[A-Za-z0-9-]{10,}"),
    re.compile(r"(?<![A-Za-z0-9])glpat-[A-Za-z0-9_-]{20,}"),
    re.compile(r"(?<![A-Za-z0-9])AIza[0-9A-Za-z_-]{35}"),
    re.compile(r"(?<![A-Za-z0-9])npm_[A-Za-z0-9]{36}"),
    # Google's OAuth access token, refresh token and client secret, which carry no key name when printed alone (#3166).
    re.compile(r"(?<![A-Za-z0-9])ya29\.[A-Za-z0-9_-]{20,}"),
    re.compile(r"(?<![A-Za-z0-9/])1//0[A-Za-z0-9_-]{20,}"),
    re.compile(r"(?<![A-Za-z0-9])GOCSPX-[A-Za-z0-9_-]{20,}"),
    # An HTTP `Authorization:` header with the Bearer, token or Basic scheme, in any letter case,
    # with or without quotes (also JSON-escaped ones: the Inbox Worker tests a JSON text). Its value
    # has no known prefix (#1282). No flag, so the Worker reads it as Python does: letter case is
    # spelled out. Its one group is the value, which a placeholder (`$TOKEN`, `${GH_TOKEN}`,
    # `<token>`, `***`) never starts.
    re.compile(
        r"(?<![A-Za-z0-9_-])[Aa][Uu][Tt][Hh][Oo][Rr][Ii][Zz][Aa][Tt][Ii][Oo][Nn]\\?[\"']?\s*:\s*\\?[\"']?"
        r"(?:[Bb][Ee][Aa][Rr][Ee][Rr]|[Tt][Oo][Kk][Ee][Nn]|[Bb][Aa][Ss][Ii][Cc])\s+\\?[\"']?"
        r"([A-Za-z0-9._~+/=-]{16,})"
    ),
]
# A try starts only where a run of scheme characters starts: a try at every letter of a long run
# re-read the run each time, quadratic in the line's length (#1017). The scheme still begins at the
# run's first letter, as before.
URL_CREDENTIAL = re.compile(r"(?<![a-z0-9+.-])[0-9+.-]*[a-z][a-z0-9+.-]*://[^/\s:@]+:([^/\s@]+)@", re.I)
URL_USER_BEFORE = re.compile(r"://[^/\s:@]+:$")
# A key is an identifier holding a secret word, with any prefix or suffix (`DB_PASSWORD`,
# `AWS_SECRET_ACCESS_KEY`, `GITHUB_TOKEN`, #771). A quote may close it before the `:` or `=`, as
# in `{"password": "..."}`.
_SECRET_KEY = (
    r"(?<![A-Za-z0-9])(?:[A-Za-z0-9]+[_-])*"
    r"(?:password|passwd|secret|api[_-]?key|access[_-]?token|auth[_-]?token|client[_-]?secret|token)"
    r"(?:[_-][A-Za-z0-9]+)*"
)
ASSIGNED_SECRET = re.compile(_SECRET_KEY + r"[\"']?\s*[:=]\s*([\"']?)([^\s\"'`]{8,})", re.I)
SECRET_KEY = re.compile(_SECRET_KEY, re.I)
# A source line this long is a minified bundle's, written by a tool (#2116). There an unquoted value
# after a secret-named key runs on through code (a comparison of two token fields, an object literal's `!0`), so it is cut
# at the first code delimiter and judged by the part before it.
# shortcut: a value whose first 8 characters hold one of these delimiters is passed, so a password
# such as `ab!cdefgh` written unquoted on a minified line is missed; quoted values and known token
# prefixes are unaffected. Upgrade to a JavaScript lexer that knows regular-expression literals
# (code_lines does not, so its view of a bundle drifts) when such a value is seen.
MINIFIED_LINE = 1_000
CODE_DELIMITER = re.compile(r"[,;(){}\[\]!=<>&|?:]")
# The fixed start of a TOKEN_PATTERNS match with no group (with the kind of an Anthropic key, as sk-ant-api03-),
# dropped before a value is tested as a placeholder.
TOKEN_PREFIX = re.compile(
    r"^(?:ghs_[0-9]+_|gh[pousr]_|github_pat_|sk-(?:ant-(?:[a-z]+[0-9]{2}-)?|proj-)?|AKIA|ASIA|xox[abprse]-|glpat-|AIza|npm_|ya29\.|1//0|GOCSPX-)"
)
# A word-like part: letters and `_`, at most two trailing digits, so a dotted base64 value (a JSON
# Web Token) never reads as a selector (#571).
_WORD = r"[A-Za-z_]+[0-9]{0,2}"
SELECTOR_OR_CALL = re.compile(rf"{_WORD}(?:\.{_WORD})+(?:[(\[].*)?|{_WORD}[(\[].*")
# A Go composite literal, `&oauth2.Token{AccessToken: at}` or `Config{`, builds a value of a type (#2439).
COMPOSITE_LITERAL = re.compile(rf"&?{_WORD}(?:\.{_WORD})*\{{.*")
# A `\xNN` escape of a control or non-ASCII byte: a quoted binary string, such as a generated
# protobuf descriptor's `\fclient_secret:\x028\x01` (#2439), never a typed credential.
BINARY_ESCAPE = re.compile(r"\\x(?:[01][0-9a-fA-F]|[7-9a-fA-F][0-9a-fA-F])")
SECRET_NAME_END = re.compile(r"(?:token|secret|key|password)$", re.I)
# A quoted field name is a key mapping, not a value: a Swift CodingKeys case whose raw value is the
# JSON key access_token, or a JSON key in a dictionary literal (#647). Only the secret-named fields of OAuth 2.0
# (RFC 6749: access_token, refresh_token, client_secret), OpenID Connect (id_token) and API-key
# headers, in snake, kebab or camel case; letters and single separators only, so a token value,
# which carries digits or runs of mixed characters, never matches.
FIELD_NAME_SHAPE = re.compile(r"[A-Za-z]+(?:[_-][A-Za-z]+)*")
SECRET_FIELD_NAMES = frozenset(
    {"accesstoken", "refreshtoken", "idtoken", "authtoken", "clientsecret", "apikey", "xapikey"}
)
# A signature's parameter labels (#1019): the key opens the list, `(`, or follows another label, and
# the value is label words of letters and `_` only, ending in `)`.
PARAMETER_LIST_BEFORE = re.compile(r"(?:\(|(?<![A-Za-z0-9])[A-Za-z_]+:)$")
PARAMETER_LABELS = re.compile(r"(?:[A-Za-z_]+:)+\)")
# A typed parameter, Swift's `label name: Type` or Kotlin's `name: Type` (#2435): the key opens the list or
# follows a comma, after at most one external label, and the value is an UpperCamelCase type, optional
# or generic, that ends the parameter. shortcut: a type that opens with an acronym (`URLSession`) keeps
# the finding; widen TYPE_NAME's words when one is met.
TYPED_PARAMETER_BEFORE = re.compile(r"[(,]\s*(?:[A-Za-z_][A-Za-z0-9_]*\s+)?$")
TYPE_NAME = re.compile(r"(?:[A-Z][a-z]+[0-9]{0,2})+(?:<[A-Za-z0-9_., ]*>)?[?!]?(?:[),]|$)")
PRIVATE_KEY = re.compile(r"-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY(?: BLOCK)?-----")
EMAIL = re.compile(r"(?<![\w.+-])([A-Za-z0-9._%+-]+)@([A-Za-z][A-Za-z0-9-]*(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,})(?![\w-])")
HOME_PATH = re.compile(r"(?:(?<![\w.~])/(?:Users|home)/|(?<![\w])[A-Za-z]:\\Users\\)([A-Za-z0-9._-][A-Za-z0-9._ -]*?)(?=[/\\]|[\s`'\")\]:,;]|$)")
IPV4 = re.compile(r"(?<![\d.])(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})(?![\d]|\.\d)")
# A name followed by "(" is a call in source code, such as a static method named local (#649). A dot
# after it ends the name only when a letter, digit, `_` or `-` follows: `<a>.local.<b>` is a member
# chain and `settings.local.json` a file name, but a full stop that ends a sentence is not (#720).
MDNS_HOST = re.compile(r"(?<![\w.-])([A-Za-z0-9][A-Za-z0-9-]*)\.local(?![\w(-]|\.[\w-])")
# A line of ALLOW_HOSTS_FILE that names a device of the owner by its registry name (#3154).
DEVICE_NAME = re.compile(r"[a-z][a-z0-9-]{2,62}")
# Source files whose unquoted `<identifier>.local` is a member access, not a host (#702): the
# extension's line-comment marker and whether `/* */` block comments exist. Shell scripts, Ruby
# (its =begin blocks) and configuration formats are left out: an unquoted name there can be a host.
SOURCE_LANGUAGES = {
    **dict.fromkeys(
        ("swift", "kt", "kts", "java", "scala", "dart", "js", "mjs", "cjs", "ts", "tsx", "jsx", "go", "rs",
         "c", "h", "cc", "cpp", "hpp", "m", "mm", "cs"),
        ("//", True),
    ),
    "py": ("#", False),
}
IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
# What may follow a member access: the end of the line, a space, a separator or an operator.
MEMBER_FOLLOW = frozenset(" \t,)]};:=!<>+*/%&|^?~")
LINE_BREAKS = "\n\r\x0b\x0c\x1c\x1d\x1e\x85  "
NOT_CODE = "\x00"
DEVICE_MODEL_PATTERNS = [
    # The model words are written with a bracket in them, so this file holds no model name for the scan of a public repository (#3277).
    re.compile(r"\bMac[B]ook(?: (?:Air|Pro))?(?: \([^)\n]{1,40}\))?"),
    re.compile(r"\b(?:i[M]ac|Mac[ ]mini|Mac[ ]Studio|Mac[ ]Pro)\b(?: \([^)\n]{1,40}\))?"),
    re.compile(r"\biPhone (?:\d{1,2}|SE|XR|XS|X)(?: (?:Pro Max|Pro|Plus|mini|e))?\b"),
    re.compile(r"\biPad (?:Pro|Air|mini)(?: \d{1,2}(?:\.\d)?-inch)?\b"),
]
DEVICE_DETAIL_PATTERNS = [
    re.compile(r"\b\d{1,3} ?GB (?:of )?(?:RAM|memory|unified memory)\b", re.I),
    re.compile(r"\bApple M[1-9](?: (?:Pro|Max|Ultra))?\b"),
    re.compile(r"(?<![\w-])M[1-9] (?:Pro|Max|Ultra)\b"),
    re.compile(r"\bIntel Core i[3579]\b"),
]
SIMULATOR_CONTEXT = re.compile(r"simulator|destination|name=", re.I)
MEMORY_SIZE = DEVICE_DETAIL_PATTERNS[0]
# A cloud machine's size names the server, never the owner's computer (#542).
CLOUD_MACHINE_CONTEXT = re.compile(
    r"\bv?CPUs?\b|\bVMs?\b|virtual machine|\binstances?\b|machine type|droplet|\bEC2\b"
    r"|(?<![\w-])(?:e2|n1|n2|n2d|n4|c2|c3|c4|t2a|t2d|m1|m3)-(?:micro|small|medium|standard|highmem|highcpu)",
    re.I,
)
REPO_LINK = re.compile(r"github\.com/([A-Za-z0-9-]+/[A-Za-z0-9._-]+?)(?:\.git)?(?=[/#?\s)\]>'\"`]|$)", re.I)
SHORT_REPO_REF = re.compile(r"(?<![\w/.-])([A-Za-z0-9-]+/[A-Za-z0-9._-]+)#\d+")


@dataclass(frozen=True)
class Finding:
    line: int
    column: int
    category: str
    value: str

    def excerpt(self) -> str:
        return mask(self.value)

    def render(self) -> str:
        return f"{self.line}:{self.column} {self.category} {self.excerpt()}"


@dataclass
class Options:
    target: str | None = None
    owner: str | None = None
    public: bool = False
    private: bool = False
    private_repos: frozenset[str] = frozenset()
    names: tuple[str, ...] = ()
    hosts: tuple[str, ...] = ()
    allowed_device_text: str = ""
    allowed_hosts: frozenset[str] = frozenset()
    # Exact public addresses the target's ALLOW_HOSTS_FILE records, lowercase (#2545).
    allowed_addresses: frozenset[str] = frozenset()
    # Every address passes: only the commit hooks of a project whose policy records it ask for this (#3393).
    any_address: bool = False
    # Exact home folders the owner's own private target's ALLOW_HOSTS_FILE records (#3157).
    allowed_homes: frozenset[str] = frozenset()
    # The owner's device models, lowercase, from docs/owner-environment.md; None flags every model (#1075).
    owner_models: frozenset[str] | None = None
    # The Portuguese prose check (#1527): on for a GitHub text, off for an owner card.
    portuguese: bool = False


# Common words of each language, the one list (#1111, #1527): a cloud queue item is the owner's card,
# so it reads as Portuguese, and a GitHub text never does.
PORTUGUESE = frozenset("de que não para com uma um os as do da no na se ou é você agora seu sua pode deve "
                       "fazer isso esta este mais sem quando como ainda depois por mas também porque então "
                       "já está estão tem ter vai aqui muito só pra pelo pela dos das mesmo sempre nunca "
                       "onde quero preciso acho".split())
ENGLISH = frozenset("the and should would this that with for from your you it is are be not now "
                    "when how which".split())
# Short words English text also holds (do, no, as, de facto): a line check counts only the rest.
AMBIGUOUS = frozenset("de um os as do da no na se como sem este".split())
PROSE_SKIP = re.compile(r"`[^`]*`|https?://\S+|\]\([^)]*\)")
WORD_EDGES = "\"'«»“”‘’()[]{}*_.,;:!?"


def in_portuguese(text: str) -> bool:
    """Whether a text reads as Portuguese rather than English, by its common words."""
    words = re.findall(r"[a-zà-ú]+", text.lower())
    return sum(word in PORTUGUESE for word in words) >= sum(word in ENGLISH for word in words)


def portuguese_line(line: str) -> bool:
    """Whether one line is Portuguese prose (#1527): two or more common Portuguese words no English
    text holds, and more of them than common English words; inline code, links and every token that
    is not a plain word are skipped."""
    # A word stands alone between spaces: a part of an address, a path or a name (noreply.com) is none.
    words = [token.strip(WORD_EDGES).lower() for token in PROSE_SKIP.sub(" ", line).split()]
    words = [word for word in words if word.isalpha()]
    portuguese = sum(word in PORTUGUESE and word not in AMBIGUOUS for word in words)
    return portuguese >= 2 and portuguese > sum(word in ENGLISH for word in words)


def split_lines(text: str) -> list[str]:
    """The lines of text split on `\\n` only, a trailing `\\r` dropped: a form feed or a Unicode line
    separator inside a line neither hides what follows it nor shifts a line number (#771)."""
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    return [line[:-1] if line.endswith("\r") else line for line in lines]


def mask(value: str) -> str:
    """Keep the first and last two characters; never reveal the length."""
    value = " ".join(value.split())
    if len(value) <= 6:
        return "***"
    return f"{value[:2]}***{value[-2:]}"


def _is_placeholder(value: str) -> bool:
    """A whole value made of placeholder words (`fake-token-123`, `test_value`), never one that only
    contains such a word (`9fTestq81x...`, #771), and only with a fake marker, never secret words
    alone (`tokensecret_9931`, #814). A known token prefix is not part of the test, and a value with
    no letters is not a placeholder."""
    stripped = TOKEN_PREFIX.sub("", value)
    runs = re.findall(r"[A-Za-z]+", stripped)
    return (
        bool(runs)
        and all(PLACEHOLDER_WORDS.fullmatch(run) for run in runs)
        and bool(FAKE_MARKER.search(stripped))
    )


def _is_reference(value: str) -> bool:
    """An unquoted value after a secret-named key that names something instead of holding it (#564).

    A selector or call (`cfg.Installed.ClientSecret`, `google_token.load(path`), or a bare name that
    itself names a secret (`access_token`, passing the variable on). Any other bare word, such as
    a `.env` value, is a literal.
    """
    value = value.rstrip("),;]")
    if SELECTOR_OR_CALL.fullmatch(value) or COMPOSITE_LITERAL.fullmatch(value):
        return True
    return bool(re.fullmatch(_WORD, value)) and bool(SECRET_KEY.search(value) or SECRET_NAME_END.search(value))


def _minified_expression(line: str, match: re.Match[str]) -> bool:
    """An unquoted value on a minified source line that is code, not a literal (#2116): the part
    before its first code delimiter is under 8 characters or a reference (`e.secret`)."""
    if len(line) < MINIFIED_LINE or match.group(1) != "":
        return False
    head = CODE_DELIMITER.split(match.group(2), maxsplit=1)[0]
    return len(head) < 8 or _is_reference(head)


def _is_parameter_label(line: str, match: re.Match[str]) -> bool:
    """A secret-named parameter label in a call or declaration signature, as Swift's
    `init(<key>:transport:)` (#1019): the key opens a parameter list or follows another label, a
    bare `:` comes next, and the value is only label words ending in `)`. A space, `=`, quote, digit
    or symbol, or text after the `)`, keeps the finding."""
    key_and_colon = line[match.start(): match.start(2)]
    return (
        key_and_colon.endswith(":")
        and SECRET_KEY.fullmatch(key_and_colon[:-1]) is not None
        and PARAMETER_LIST_BEFORE.search(line[: match.start()]) is not None
        and PARAMETER_LABELS.fullmatch(match.group(2)) is not None
    )


def _is_typed_parameter(line: str, match: re.Match[str]) -> bool:
    """A secret-named parameter declared with a type, as Swift's `readPage(before <key>: PageToken?)` (#2435):
    an unquoted value after `: ` that is only a type name closing the parameter."""
    key_and_colon = line[match.start(): match.start(2)].rstrip()
    return (
        match.group(1) == ""
        and key_and_colon.endswith(":")
        and SECRET_KEY.fullmatch(key_and_colon[:-1].rstrip()) is not None
        and TYPED_PARAMETER_BEFORE.search(line[: match.start()]) is not None
        and TYPE_NAME.match(line, match.start(2)) is not None
    )


def _is_field_name(value: str, quote: str, rest: str) -> bool:
    """A quoted literal that is exactly a secret-named field's name, closed by its own quote (#647)."""
    if not quote or not rest.startswith(quote) or not FIELD_NAME_SHAPE.fullmatch(value):
        return False
    return value.replace("_", "").replace("-", "").lower() in SECRET_FIELD_NAMES


def _email_allowed(local: str, domain: str) -> bool:
    local_l, domain_l = local.lower(), domain.lower()
    if local_l in PLACEHOLDER_LOCAL_PARTS:
        return True
    labels = domain_l.split(".")
    if labels[-1] in FILE_EXTENSIONS or labels[-1] in SYSTEMD_UNIT_TYPES:
        return True
    if any(label.isdigit() for label in labels):
        return True
    if "noreply" in local_l or "no-reply" in local_l or "noreply" in domain_l:
        return True
    if local_l == "git":
        return True
    if domain_l.endswith(".iam.gserviceaccount.com"):
        return True
    if domain_l in EXAMPLE_DOMAINS or any(domain_l.endswith("." + d) for d in EXAMPLE_DOMAINS):
        return True
    return domain_l.endswith(EXAMPLE_SUFFIXES)


WHY_MACHINE = re.compile(r"\(why: machine (\S+?)\)\s*$")


def _is_private_ip(octets: list[int]) -> bool:
    if any(o > 255 for o in octets):
        return False
    a, b = octets[0], octets[1]
    return a == 10 or (a == 172 and 16 <= b <= 31) or (a == 192 and b == 168)


STRING_DELIMITERS = ('"""', "'''", '"', "'", "`")


def source_language(path: str | None) -> tuple[str, bool] | None:
    """The line-comment marker and block-comment support of a source file's language, else None."""
    name = Path(path).name if path else ""
    return SOURCE_LANGUAGES.get(name.rsplit(".", 1)[1].lower()) if "." in name else None


def code_lines(text: str, path: str | None) -> list[str] | None:
    """Each line of a source file with its string-literal and comment characters replaced by NOT_CODE,
    aligned with `split_lines(text)`; None when the path is not in SOURCE_LANGUAGES (#702).

    Strings in `"`, `'` and backticks, `\"\"\"` and `'''` across lines, line comments and `/* */`
    across lines are blanked, `\\` escapes included. An unclosed `"` or `'` ends at the line break.
    shortcut: string interpolation (`\\(...)`, `${...}`) stays part of its string, so a member access
    inside one is still reported; teach the lexer interpolation when that false positive is seen.
    """
    language = source_language(path)
    if language is None:
        return None
    line_comment, block_comments = language
    out, n = list(text), len(text)

    def blank(start: int, end: int) -> None:
        for k in range(start, min(end, n)):
            if text[k] not in LINE_BREAKS:
                out[k] = NOT_CODE

    state: str | None = None  # None in code, "line" in a line comment, else the closing delimiter
    i = 0
    while i < n:
        ch = text[i]
        if state is None:
            if ch in LINE_BREAKS:
                i += 1
                continue
            if text.startswith(line_comment, i):
                state, step = "line", len(line_comment)
            elif block_comments and text.startswith("/*", i):
                state, step = "*/", 2
            else:
                opener = next((d for d in STRING_DELIMITERS if text.startswith(d, i)), None)
                if opener is None:
                    i += 1
                    continue
                state, step = opener, len(opener)
            blank(i, i + step)
            i += step
        elif ch in LINE_BREAKS:
            if state in ("line", '"', "'"):
                state = None
            i += 1
        elif state != "line" and state != "*/" and ch == "\\":
            blank(i, i + 2)
            i += 2
        elif state != "line" and text.startswith(state, i):
            blank(i, i + len(state))
            i += len(state)
            state = None
        else:
            blank(i, i + 1)
            i += 1
    return split_lines("".join(out))


def _member_access(line: str, code: str, match: re.Match[str]) -> bool:
    """An mDNS-shaped match that is a source-code member access, `<identifier>.local` (#702): wholly in
    code, an identifier before the dot, no `/` or `@` before it, and the line's end, a space, a
    separator or an operator after it."""
    start, end = match.span()
    return (
        code[start:end] == match.group(0)
        and IDENTIFIER.fullmatch(match.group(1)) is not None
        and line[start - 1: start] not in ("/", "@")
        and (end == len(line) or line[end] in MEMBER_FOLLOW)
    )


def may_hold_token(text: str) -> bool:
    """A fast first look at a whole text: False means `token_hits` finds nothing in any of its lines (#3166)."""
    return any(pattern.search(text) for pattern in (*TOKEN_PATTERNS, URL_CREDENTIAL, ASSIGNED_SECRET, PRIVATE_KEY))


def token_hits(line: str, code: str | None = None) -> list[tuple[int, str, str]]:
    """The secrets of one line as (column, category, value): the one rule of this scan and of the mask that hides a
    secret in a conversation (`packages/guardrails/src/secret_mask.py`, #3166)."""
    hits: list[tuple[int, str, str]] = []

    for pattern in TOKEN_PATTERNS:
        for m in pattern.finditer(line):
            if pattern.groups:  # the header pattern: its group is the value (#1282)
                value = m.group(1)
                if not PLACEHOLDER_VALUE.match(value) and not _is_placeholder(value):
                    hits.append((m.start(1), "token", value))
            elif not _is_placeholder(m.group(0)):
                hits.append((m.start(), "token", m.group(0)))
    for m in URL_CREDENTIAL.finditer(line):
        value = m.group(1)
        if not PLACEHOLDER_VALUE.match(value) and not _is_placeholder(value):
            hits.append((m.start(1), "token", value))
    for m in ASSIGNED_SECRET.finditer(line):
        value = m.group(2)
        if m.group(1) == "" and _is_reference(value):
            continue
        if code is not None and _minified_expression(line, m):
            continue
        if _is_field_name(value, m.group(1), line[m.end(2):]):
            continue
        if _is_parameter_label(line, m) or _is_typed_parameter(line, m):
            continue
        if BINARY_ESCAPE.search(value):
            continue
        if not PLACEHOLDER_VALUE.match(value) and not _is_placeholder(value):
            hits.append((m.start(2), "token", value))
    for m in PRIVATE_KEY.finditer(line):
        hits.append((m.start(), "private-key", m.group(0)))
    return hits


def _scan_line(line: str, options: Options, code: str | None = None) -> list[tuple[int, str, str]]:
    hits = token_hits(line, code)

    for m in () if options.any_address else EMAIL.finditer(line):
        if URL_USER_BEFORE.search(line[: m.start()]):
            continue  # the password of a URL credential, already reported as a token
        if not _email_allowed(m.group(1), m.group(2)) and m.group(0).lower() not in options.allowed_addresses:
            hits.append((m.start(), "email", m.group(0)))

    for m in HOME_PATH.finditer(line):
        user = m.group(1).strip()
        if user and user.lower() not in PLACEHOLDER_USERS and m.group(0) not in options.allowed_homes:
            hits.append((m.start(), "home-path", m.group(0)))

    for m in IPV4.finditer(line):
        if _is_private_ip([int(g) for g in m.groups()]):
            hits.append((m.start(), "private-ip", m.group(0)))

    for m in MDNS_HOST.finditer(line):
        if code is not None and _member_access(line, code, m):
            continue
        if m.group(0).lower() not in options.allowed_hosts:
            hits.append((m.start(), "host-name", m.group(0)))
    for host in options.hosts:
        for m in re.finditer(rf"(?<![\w-]){re.escape(host)}(?![\w-])", line, re.I):
            why = WHY_MACHINE.search(line)
            if options.private and why and why.start(1) == m.start():
                continue  # the `(why: machine NAME)` suffix of a State's run line names the computer on purpose (#3287)
            hits.append((m.start(), "host-name", m.group(0)))

    models_allowed = options.private and owns(options.target, options.owner)
    for pattern in DEVICE_MODEL_PATTERNS + DEVICE_DETAIL_PATTERNS:
        if models_allowed and pattern in DEVICE_MODEL_PATTERNS:
            continue
        for m in pattern.finditer(line):
            around = line[max(0, m.start() - 30): m.end() + 30]
            if SIMULATOR_CONTEXT.search(around):
                continue
            if pattern is MEMORY_SIZE and CLOUD_MACHINE_CONTEXT.search(line[max(0, m.start() - 60): m.end() + 60]):
                continue
            if options.allowed_device_text and m.group(0).lower() in options.allowed_device_text:
                continue
            if (pattern in DEVICE_MODEL_PATTERNS and options.owner_models is not None
                    and not owner_model(model_name(m.group(0)), options.owner_models)):
                continue  # a model the owner does not have is third-party data (#1075)
            hits.append((m.start(), "device", m.group(0)))

    for name in options.names:
        words = r"\s+".join(re.escape(part) for part in name.split())
        for m in re.finditer(rf"(?<!\w){words}(?!\w)", line, re.I):
            hits.append((m.start(), "personal-name", m.group(0)))

    if options.public and options.private_repos:
        for pattern in (REPO_LINK, SHORT_REPO_REF):
            for m in pattern.finditer(line):
                if m.group(1).lower() in options.private_repos:
                    hits.append((m.start(), "private-repo-link", m.group(0)))

    if options.portuguese and portuguese_line(line):
        start = len(line) - len(line.lstrip())
        hits.append((start, "portuguese", line[start:].rstrip()))

    return hits


def scan(text: str, options: Options, code: list[str] | None = None) -> list[Finding]:
    """The findings in text. `code` is each line's view from code_lines(); a line whose view is
    missing or of another length is scanned without it."""
    findings: list[Finding] = []
    seen: set[tuple[int, int, str]] = set()
    for number, line in enumerate(split_lines(text), start=1):
        view = code[number - 1] if code is not None and number <= len(code) else None
        if view is not None and len(view) != len(line):
            view = None
        for start, category, value in sorted(_scan_line(line, options, view)):
            key = (number, start, category)
            if key in seen:
                continue
            seen.add(key)
            findings.append(Finding(number, start + 1, category, value))
    return findings


# Names a coding agent signs its commits with. In a Claude Code cloud session `git user.name` is
# the agent's own name, the same word as its `claude/*` branch prefix, never the owner's (#930, #935).
AGENT_GIT_NAMES = frozenset({"claude", "claude code"})


def git_user_name() -> str | None:
    """This machine's git user.name when it can be the owner's; None in a cloud session or for an agent."""
    if session_env.is_cloud():
        return None
    try:
        result = subprocess.run(
            ["git", "config", "user.name"], capture_output=True, text=True, check=False, timeout=5
        )
    except (OSError, subprocess.SubprocessError):
        return None
    name = result.stdout.strip()
    if not name or name.lower() in AGENT_GIT_NAMES:
        return None
    return name


def machine_host_names() -> list[str]:
    try:
        host = socket.gethostname()
    except OSError:
        return []
    base = host.split(".")[0]
    if len(base) < 4 or base.lower() in {"localhost", "runner"} or registry_machine(base):
        return []
    return [base]


CATALOG_FOLDER = Path(__file__).resolve().parents[3] / "scripts" / "bench"  # Workbench's registry reader


def registry_machine(host: str) -> bool:
    """True when the device registry's `machines.toml` names this host: the owner publishes those names on purpose, so
    they are no leaked host name, while a host outside the registry is still one (owner BNCH-118 A, #3300). A copy
    without the registry reader, or a registry it cannot read, names no machine."""
    if not (CATALOG_FOLDER / "catalog.py").is_file():
        return False
    try:
        if str(CATALOG_FOLDER) not in sys.path:
            sys.path.append(str(CATALOG_FOLDER))
        import catalog  # noqa: PLC0415  only where Workbench's registry reader sits beside this script
        return catalog.resolve(catalog.machines(), host) is not None
    except Exception:  # noqa: BLE001  any unreadable registry keeps the host name a finding
        return False


def github_identity() -> tuple[str | None, str | None]:
    """The authenticated GitHub login and profile name, read with a GET; (None, None) on failure."""
    try:
        return github_port.identity()
    except github_port.Failed:
        return None, None


def repository_is_private(target: str) -> bool | None:
    """The target's visibility read with a GET; None when it cannot be read."""
    try:
        return github_port.is_private(target)
    except github_port.Failed:
        return None


def remote_target(remote: str = "origin") -> str | None:
    """OWNER/NAME of the current checkout's GitHub remote, for the commit hooks; None without one."""
    try:
        result = subprocess.run(
            ["git", "remote", "get-url", remote], capture_output=True, text=True, check=False, timeout=5
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return gh_rest.origin_name(result.stdout) if result.returncode == 0 else None


def owns(target: str | None, owner: str | None) -> bool:
    return bool(target and owner and target.split("/")[0].lower() == owner.lower())


def checkout_allowed_hosts(target: str | None) -> list[str]:
    """The .local names the target allows: the current checkout's ALLOW_HOSTS_FILE when its origin is
    the target (or no target is given), else the target's own file read with `gh`, so a renamed
    repository or a run from another checkout still finds its list (#664)."""
    if target and (remote_target() or "").lower() != target.lower():
        return target_allowed_hosts(target)
    try:
        result = subprocess.run(
            ["git", "rev-parse", "--show-toplevel"], capture_output=True, text=True, check=False, timeout=5
        )
        if result.returncode != 0:
            return []
        text = (Path(result.stdout.strip()) / ALLOW_HOSTS_FILE).read_text(encoding="utf-8")
    except (OSError, subprocess.SubprocessError):
        return []
    return allowed_names(text)


def target_allowed_hosts(target: str) -> list[str]:
    """The .local names in ALLOW_HOSTS_FILE on the target's default branch; none when it cannot be read."""
    try:
        return allowed_names(github_port.raw_file(target, ALLOW_HOSTS_FILE))
    except github_port.Failed:
        return []


def allowed_names(text: str) -> list[str]:
    """The `<label>.local` lines, the whole e-mail address lines (#2545), the bare lower-case device names
    (#3154) and the home folder lines (#3157, a trailing separator dropped) of an ALLOW_HOSTS_FILE; `#`
    starts a comment, any other line is ignored."""
    names = (line.split("#", 1)[0].strip() for line in text.splitlines())
    return [name for name in (_home_folder(n) or n for n in names)
            if MDNS_HOST.fullmatch(name) or EMAIL.fullmatch(name) or DEVICE_NAME.fullmatch(name) or _home_folder(name)]


def _home_folder(line: str) -> str | None:
    """The home folder a whole line names, without a trailing separator, or None (#3157)."""
    folder = line.rstrip("/\\")
    match = HOME_PATH.fullmatch(folder)
    return folder if match and match.group(1).strip() else None


def model_name(text: str) -> str:
    """A device model without its parenthesis, lowercase: «Model One (M1, 2020)» is «model one»."""
    return re.sub(r"\s*\([^)]*\)\s*$", "", text).strip().lower()


def owner_model(name: str, models: frozenset[str]) -> bool:
    """True when `name` is one of the owner's models or names part of one, word by word: a
    shorter name still points at a longer model, and a longer one at a shorter model (review of #1075)."""
    return any(name == model or model.startswith(name + " ") or name.startswith(model + " ") for model in models)


def owner_models(environment: Path = OWNER_ENVIRONMENT) -> frozenset[str] | None:
    """The device models docs/owner-environment.md names, or None when it cannot be read or names
    none, so every model stays a finding (#1075)."""
    try:
        text = environment.read_text(encoding="utf-8")
    except OSError:
        return None
    found = frozenset(model_name(m.group(0)) for pattern in DEVICE_MODEL_PATTERNS for m in pattern.finditer(text))
    return found or None


def allowed_device_text(target: str | None, environment: Path = OWNER_ENVIRONMENT) -> str:
    if not target or target.lower() not in DEVICE_HOME_REPOSITORIES:
        return ""
    try:
        return environment.read_text(encoding="utf-8").lower()
    except OSError:
        return ""


def build_options(
    *,
    target: str | None,
    public: bool,
    private_repos: list[str],
    names: list[str],
    hosts: list[str],
    use_machine: bool,
    owner: str | None = None,
    owner_names: list[str] | None = None,
    private: bool = False,
    allow_hosts: list[str] | None = None,
    portuguese: bool = False,
    commit_addresses: bool = False,
) -> Options:
    """Build scan options.

    The owner's own names (owner_names, plus git user.name and the GitHub profile name when
    use_machine) are flagged only when the target does not belong to the owner. Names given in
    `names` are always flagged. `commit_addresses` is the commit hooks' word that the project's policy lets
    its commits hold e-mail addresses; it counts only in the owner's own repository read as private (#3393).
    """
    all_names = [n for n in names if len(n.strip()) >= 3]
    own_names = list(owner_names or [])
    all_hosts = list(hosts)
    allowed = [h for h in (allow_hosts or []) if MDNS_HOST.fullmatch(h)]
    addresses: list[str] = []
    devices: set[str] = set()
    homes: set[str] = set()
    machine: list[str] = []
    if use_machine:
        listed = checkout_allowed_hosts(target)
        addresses = [entry for entry in listed if "@" in entry]
        allowed.extend(entry for entry in listed if MDNS_HOST.fullmatch(entry))
        devices = {entry for entry in listed if DEVICE_NAME.fullmatch(entry)}
        homes = {folder for folder in map(_home_folder, listed) if folder}
        git_name = git_user_name()
        if git_name:
            own_names.append(git_name)
        if target and owner is None:
            owner, profile_name = github_identity()
            if profile_name:
                own_names.append(profile_name)
        machine = machine_host_names()
        if target and not public and not private:
            visibility = repository_is_private(target)
            public = visibility is False
            private = visibility is True
    # This machine's name stays a finding, except in the owner's own private repository whose ALLOW_HOSTS_FILE names it:
    # there the device registry names each machine on purpose (#3154).
    named = devices if private and owns(target, owner) else set()
    # A home folder path is a finding too, but where that same repository names the folder: a machine's own tables hold
    # full paths, as GNOME runs a shortcut's command with no shell (#3157).
    homes = homes if private and owns(target, owner) else set()
    all_hosts.extend(host for host in machine if host.lower() not in named)
    if not owns(target, owner):
        all_names.extend(n for n in own_names if len(n.strip()) >= 3)
    return Options(
        target=target,
        owner=owner,
        public=public,
        private=private,
        private_repos=frozenset(r.lower() for r in private_repos),
        names=tuple(dict.fromkeys(all_names)),
        hosts=tuple(dict.fromkeys(h for h in all_hosts if h)),
        allowed_device_text=allowed_device_text(target),
        allowed_hosts=frozenset(h.lower() for h in allowed),
        allowed_addresses=frozenset(a.lower() for a in addresses),
        allowed_homes=frozenset(homes),
        owner_models=owner_models(),
        portuguese=portuguese,
        any_address=commit_addresses and private and owns(target, owner),
    )


def repository(value: str) -> str:
    if not re.fullmatch(r"[A-Za-z0-9-]+/[A-Za-z0-9._-]+", value):
        raise argparse.ArgumentTypeError(f"expected OWNER/NAME, got {value!r}")
    return value


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter, allow_abbrev=False)
    parser.add_argument("--target", type=repository, help="OWNER/NAME the payload is published to")
    visibility = parser.add_mutually_exclusive_group()
    visibility.add_argument("--public", action="store_true", help="the target is public")
    visibility.add_argument(
        "--private", action="store_true",
        help="the target is private; default: read with gh when --target is given",
    )
    parser.add_argument(
        "--owner", metavar="LOGIN",
        help="the owner's GitHub login; default: read with gh when --target is given",
    )
    parser.add_argument(
        "--owner-name", action="append", default=[], metavar="NAME",
        help="the owner's own name, allowed only in the owner's repositories (repeatable)",
    )
    parser.add_argument(
        "--private-repo", type=repository, action="append", default=[], metavar="OWNER/NAME",
        help="a private repository whose links must not reach a public target (repeatable)",
    )
    parser.add_argument("--name", action="append", default=[], help="a personal name to flag (repeatable)")
    parser.add_argument("--host", action="append", default=[], help="a host name to flag (repeatable)")
    parser.add_argument(
        "--redact", action="store_true",
        help="print the payload with each finding replaced by [redacted <category>] and exit 0 (#1266)",
    )
    parser.add_argument(
        "--allow-host", action="append", default=[], metavar="<name>.local",
        help="a product's fixed .local server name to allow, never the owner's host (repeatable)",
    )
    parser.add_argument(
        "--allow-portuguese", action="store_true",
        help="skip the Portuguese prose check: the text is the owner's own card (#1527)",
    )
    parser.add_argument(
        "--no-machine", action="store_true",
        help="do not add this machine's git user.name, host name and GitHub profile name",
    )
    parser.add_argument(
        "--stack-after", type=float, metavar="SECONDS",
        help="print every thread's Python stack to stderr after SECONDS and each SECONDS after, so a "
        "caller's time limit names where a stalled scan waits (#2244)",
    )
    return parser.parse_args(argv)


def token_patterns_of(source: str) -> list[str]:
    """The TOKEN_PATTERNS list a scan_payload.py source holds, evaluated by Python itself (#1222).

    The Inbox Worker's send check reads this, so a pattern Python compiles differently (a flag, a
    concatenation) is never dropped by a second parser: a flag the Worker's `new RegExp(source)`
    would lose is an error, never a silent omission.
    """
    tree = ast.parse(source)
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(getattr(target, "id", None) == "TOKEN_PATTERNS" for target in node.targets):
            patterns = eval(compile(ast.Expression(node.value), "TOKEN_PATTERNS", "eval"), {"re": re, "__builtins__": {}})
            break
    else:
        raise ValueError("no TOKEN_PATTERNS list")
    flagged = [pattern.pattern for pattern in patterns if pattern.flags & ~re.UNICODE]
    if flagged:
        raise ValueError(f"{len(flagged)} pattern(s) carry a flag the Worker's RegExp would drop")
    return [pattern.pattern for pattern in patterns]


def redact(text: str, findings: list[Finding]) -> str:
    """The text with each finding's value replaced by `[redacted <category>]`, every other byte kept (#1266)."""
    lines = text.split("\n")
    by_line: dict[int, list[Finding]] = {}
    for finding in findings:
        by_line.setdefault(finding.line, []).append(finding)
    for number, found in by_line.items():
        # Overlapping or nested findings merge into one span, labelled by its widest finding (#1485).
        merged: list[tuple[int, int, str, int]] = []  # start, stop, category, width of the labelling finding
        for finding in sorted(found, key=lambda f: (f.column, -len(f.value))):
            start = finding.column - 1
            stop = start + len(finding.value)
            if merged and start < merged[-1][1]:
                first, last, category, width = merged.pop()
                if stop - start > width:
                    category, width = finding.category, stop - start
                merged.append((first, max(last, stop), category, width))
            else:
                merged.append((start, stop, finding.category, stop - start))
        line = lines[number - 1]
        # From the right, so each earlier column still points at its value.
        for start, stop, category, _ in reversed(merged):
            line = line[:start] + f"[redacted {category}]" + line[stop:]
        lines[number - 1] = line
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if argv == ["--token-patterns"]:
        # A scan_payload.py source on stdin (this file's, or a committed one): its TOKEN_PATTERNS as JSON (#1222).
        try:
            patterns = token_patterns_of(sys.stdin.read())
        except (SyntaxError, ValueError, TypeError, AttributeError) as error:
            print(f"scan_payload.py --token-patterns: {error}", file=sys.stderr)
            return 2
        print(json.dumps({"patterns": patterns}))
        return 0
    args = parse_args(argv)
    if args.stack_after:
        faulthandler.dump_traceback_later(args.stack_after, repeat=True)
    options = build_options(
        target=args.target,
        public=args.public,
        private=args.private,
        private_repos=args.private_repo,
        names=args.name,
        hosts=args.host,
        use_machine=not args.no_machine,
        owner=args.owner,
        owner_names=args.owner_name,
        allow_hosts=args.allow_host,
        portuguese=not args.allow_portuguese,
    )
    data = sys.stdin.buffer.read().decode("utf-8", errors="replace")
    findings = scan(data, options)
    if args.redact:
        sys.stdout.write(redact(data, findings))
        return 0
    for finding in findings:
        print(finding.render())
    if findings:
        print(f"{len(findings)} finding(s); values are masked. Stop the publication.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
