#!/usr/bin/env python3
"""Validate the public documentation of this repository.

Checks (all blocking):

* links    Relative links, images and anchors in tracked Markdown files.
* svg      Tracked SVG files are well-formed and free of active content.
* csv      Example CSV files match their documented contract.
* privacy  High-confidence detection of secrets and data files.
* mermaid  Mermaid fence syntax, requested explicitly with --check mermaid.

Only regular files tracked by Git are inspected. Tracked symbolic links are
always rejected (reported as "files" findings) and never followed. No network
requests are made and no file is modified. Diagnostics on every channel are
sanitized so that credential-like values are never echoed.

Exit codes: 0 all checks passed, 1 validation errors, 2 usage or setup error.
"""

from __future__ import annotations

import argparse
import codecs
import csv
import io
import os
import posixpath
import re
import stat
import subprocess
import sys
import unicodedata
import xml.etree.ElementTree as ET
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import Path, PurePosixPath
from typing import Callable, TextIO
from urllib.parse import unquote, urlsplit

try:
    from markdown_it import MarkdownIt
    from markdown_it.token import Token
except ModuleNotFoundError:
    print(
        "error: markdown-it-py is not installed. Run:\n"
        "  python -m pip install --require-hashes --no-deps -r requirements-docs.txt",
        file=sys.stderr,
    )
    raise SystemExit(2)


EXIT_OK = 0
EXIT_FINDINGS = 1
EXIT_SETUP_ERROR = 2

ALL_CHECKS = ("links", "svg", "csv", "privacy")
SELECTABLE_CHECKS = (*ALL_CHECKS, "mermaid")


class SetupError(Exception):
    """Raised when the validator cannot run (not a findings problem)."""


@dataclass(frozen=True)
class Finding:
    check: str
    path: str
    line: int | None
    message: str

    def format(self) -> str:
        path = sanitize_diagnostic(self.path)
        location = f"{path}:{self.line}" if self.line else path
        return f"{location}: [{self.check}] {sanitize_diagnostic(self.message)}"

    def annotation(self) -> str:
        """Render as a GitHub Actions ::error workflow command."""
        properties = f"file={escape_annotation_property(sanitize_diagnostic(self.path))}"
        if self.line:
            properties += f",line={self.line}"
        properties += f",title={escape_annotation_property(self.check)}"
        return f"::error {properties}::{escape_annotation_data(sanitize_diagnostic(self.message))}"


@dataclass
class CheckResult:
    name: str
    files_checked: int = 0
    details: str = ""
    findings: list[Finding] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        return not self.findings


# ---------------------------------------------------------------------------
# Diagnostic safety
# ---------------------------------------------------------------------------


REDACTED = "[REDACTED]"
CONTROL_CHARACTERS = re.compile(r"[\x00-\x1f\x7f-\x9f\u2028\u2029]")
OPAQUE_VALUE = re.compile(
    r"(?<![A-Za-z0-9_+=])(?=[A-Za-z0-9_+=]*\d)(?=[A-Za-z0-9_+=]*[A-Za-z])"
    r"[A-Za-z0-9_+=]{24,}(?![A-Za-z0-9_+=])"
)


def _mask_url_password(match: re.Match[str]) -> str:
    start, end = match.start(1) - match.start(0), match.end(1) - match.start(0)
    return match.group(0)[:start] + REDACTED + match.group(0)[end:]


def redact_sensitive(text: str) -> str:
    """Mask credential-like values: known token formats, URL passwords and long opaque strings."""
    for _, pattern in SECRET_PATTERNS:
        text = pattern.sub(REDACTED, text)
    text = URL_CREDENTIALS.sub(_mask_url_password, text)
    return OPAQUE_VALUE.sub(REDACTED, text)


def sanitize_diagnostic(text: str) -> str:
    """Make text safe for any diagnostic channel: no raw control characters, no secrets."""
    escaped = CONTROL_CHARACTERS.sub(lambda match: match.group().encode("unicode_escape").decode("ascii"), text)
    return redact_sensitive(escaped)


def escape_annotation_data(text: str) -> str:
    return text.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")


def escape_annotation_property(text: str) -> str:
    return escape_annotation_data(text).replace(":", "%3A").replace(",", "%2C")


def describe_read_error(exc: Exception) -> str:
    """Describe a read failure without echoing absolute paths or file content."""
    if isinstance(exc, UnicodeDecodeError):
        return f"file is not valid UTF-8 (byte offset {exc.start})"
    if isinstance(exc, OSError) and exc.strerror:
        return f"cannot read file: {exc.strerror}"
    return f"cannot read file: {type(exc).__name__}"


# ---------------------------------------------------------------------------
# File discovery
# ---------------------------------------------------------------------------


GIT_SYMLINK_MODE = "120000"
GIT_SUBMODULE_MODE = "160000"


@dataclass
class FileInventory:
    files: list[str]
    findings: list[Finding] = field(default_factory=list)


def git_index_entries(root: Path) -> dict[str, str]:
    """Return {path: mode} for every entry in the Git index."""
    try:
        completed = subprocess.run(
            ["git", "-C", str(root), "ls-files", "--stage", "-z"],
            check=True,
            capture_output=True,
        )
    except FileNotFoundError as exc:
        raise SetupError("git executable not found") from exc
    except subprocess.CalledProcessError as exc:
        stderr = exc.stderr.decode("utf-8", "replace").strip()
        raise SetupError(f"cannot list tracked files in {root}: {stderr}") from exc

    entries: dict[str, str] = {}
    for record in completed.stdout.decode("utf-8").split("\0"):
        metadata, _, path = record.partition("\t")
        if path:
            entries[path] = metadata.split(" ", 1)[0]
    return entries


def worktree_problem(root: Path, real_root: Path, path: str) -> str | None:
    """Return why a tracked path must not be read, or None if it is a safe regular file.

    Uses lstat and realpath only, so symbolic link targets are never opened.
    """
    full_path = root / path
    try:
        info = os.lstat(full_path)
    except (FileNotFoundError, NotADirectoryError):
        return None
    if stat.S_ISLNK(info.st_mode):
        return "tracked path is a symbolic link in the working tree (target not inspected)"
    if not stat.S_ISREG(info.st_mode):
        return "tracked path is not a regular file"
    if Path(os.path.realpath(full_path)) != real_root / path:
        return "tracked path is reached through a symbolic link directory (target not inspected)"
    return None


def list_tracked_files(root: Path) -> FileInventory:
    """Classify tracked paths into safe regular files and rejected entries.

    Tracked symbolic links are rejected by policy, whether they point inside or
    outside the repository or are broken. Paths missing from the working tree
    are skipped.
    """
    real_root = Path(os.path.realpath(root))
    inventory = FileInventory(files=[])
    for path, mode in sorted(git_index_entries(root).items()):
        if mode == GIT_SUBMODULE_MODE:
            continue
        if mode == GIT_SYMLINK_MODE:
            inventory.findings.append(
                Finding("files", path, None, "tracked symbolic link is not allowed (target not inspected)")
            )
            continue
        problem = worktree_problem(root, real_root, path)
        if problem:
            inventory.findings.append(Finding("files", path, None, problem))
        elif (root / path).exists():
            inventory.files.append(path)
    return inventory


def inventory_result(inventory: FileInventory) -> CheckResult:
    return CheckResult(
        name="files",
        files_checked=len(inventory.files),
        details=f"{len(inventory.files)} regular tracked files, {len(inventory.findings)} rejected",
        findings=list(inventory.findings),
    )


def read_tracked_bytes(root: Path, path: str) -> bytes:
    """Read a tracked file, refusing to follow a symbolic link at the final path component."""
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0)
    descriptor = os.open(root / path, flags)
    with os.fdopen(descriptor, "rb") as handle:
        return handle.read()


def files_with_suffix(files: Iterable[str], suffixes: set[str]) -> list[str]:
    return [path for path in files if PurePosixPath(path).suffix.lower() in suffixes]


def tracked_directories(files: Iterable[str]) -> set[str]:
    directories = {"."}
    for path in files:
        parent = posixpath.dirname(path)
        while parent:
            directories.add(parent)
            parent = posixpath.dirname(parent)
    return directories


def read_text(root: Path, path: str) -> str:
    return read_tracked_bytes(root, path).decode("utf-8")


# ---------------------------------------------------------------------------
# Markdown: anchors
# ---------------------------------------------------------------------------


def slugify(text: str) -> str:
    """Approximate GitHub's heading id algorithm (github-slugger).

    Lowercases, keeps Unicode letters, marks, numbers, connector punctuation,
    spaces and hyphens, then replaces each space with a hyphen.
    """
    kept = []
    for char in text.lower():
        category = unicodedata.category(char)
        if char in " -" or category[0] in "LMN" or category == "Pc":
            kept.append(char)
    return "".join(kept).replace(" ", "-")


class HeadingSlugger:
    """Generate unique slugs, suffixing duplicates with -1, -2, ..."""

    def __init__(self) -> None:
        self._occurrences: dict[str, int] = {}

    def slug(self, text: str) -> str:
        base = slugify(text)
        result = base
        while result in self._occurrences:
            self._occurrences[base] += 1
            result = f"{base}-{self._occurrences[base]}"
        self._occurrences[result] = 0
        return result


def heading_text(inline: Token) -> str:
    parts: list[str] = []
    for child in inline.children or []:
        if child.type in ("text", "code_inline"):
            parts.append(child.content)
        elif child.type in ("softbreak", "hardbreak"):
            parts.append(" ")
    return "".join(parts).strip()


# ---------------------------------------------------------------------------
# Markdown: references
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Reference:
    target: str
    line: int | None
    kind: str


class _HtmlCollector(HTMLParser):
    """Collect anchors and link targets from raw HTML embedded in Markdown."""

    REFERENCE_ATTRIBUTES = {("a", "href"): "link", ("img", "src"): "image"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.anchors: list[str] = []
        self.references: list[tuple[str, str]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        for name, value in attrs:
            if value is None:
                continue
            if name == "id" or (tag == "a" and name == "name"):
                self.anchors.append(value)
            kind = self.REFERENCE_ATTRIBUTES.get((tag, name))
            if kind:
                self.references.append((value, kind))

    handle_startendtag = handle_starttag


def collect_html(content: str) -> _HtmlCollector:
    collector = _HtmlCollector()
    collector.feed(content)
    collector.close()
    return collector


@dataclass
class MarkdownDocument:
    path: str
    lines: list[str]
    tokens: list[Token]
    anchors: set[str]
    references: list[Reference]


def make_markdown_parser() -> MarkdownIt:
    return MarkdownIt("commonmark").enable(["table", "strikethrough"])


def normalize_newlines(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n")


def parse_markdown(path: str, text: str, parser: MarkdownIt) -> MarkdownDocument:
    source = normalize_newlines(text)
    tokens = parser.parse(source)
    anchors: set[str] = set()
    references: list[Reference] = []
    slugger = HeadingSlugger()

    for index, token in enumerate(tokens):
        start_line = token.map[0] + 1 if token.map else None
        if token.type == "heading_open" and index + 1 < len(tokens):
            slug = slugger.slug(heading_text(tokens[index + 1]))
            if slug:
                anchors.add(slug)
        elif token.type == "inline":
            anchors.update(_inline_references(token, start_line, references))
        elif token.type == "html_block":
            collector = collect_html(token.content)
            anchors.update(collector.anchors)
            references.extend(
                Reference(target, start_line, kind) for target, kind in collector.references
            )

    return MarkdownDocument(path, source.split("\n"), tokens, anchors, references)


def _inline_references(
    inline: Token, start_line: int | None, references: list[Reference]
) -> list[str]:
    """Append link/image references of an inline token; return HTML anchors found."""
    anchors: list[str] = []
    offset = 0
    for child in inline.children or []:
        line = start_line + offset if start_line is not None else None
        if child.type in ("softbreak", "hardbreak"):
            offset += 1
        elif child.type == "link_open":
            references.append(Reference(str(child.attrGet("href") or ""), line, "link"))
        elif child.type == "image":
            references.append(Reference(str(child.attrGet("src") or ""), line, "image"))
        elif child.type == "html_inline":
            collector = collect_html(child.content)
            anchors.extend(collector.anchors)
            references.extend(
                Reference(target, line, kind) for target, kind in collector.references
            )
    return anchors


_FENCE_LINE_PREFIX = re.compile(r"^[\s>]*")


def unclosed_fence_lines(document: MarkdownDocument) -> list[int]:
    """Return 1-based opening lines of fenced code blocks without a closing fence."""
    unclosed: list[int] = []
    for token in document.tokens:
        if token.type != "fence" or not token.map:
            continue
        start, end = token.map
        closing = _FENCE_LINE_PREFIX.sub("", document.lines[end - 1]).rstrip()
        marker = token.markup
        is_closed = (
            end - start >= 2
            and len(closing) >= len(marker)
            and set(closing) == {marker[0]}
        )
        if not is_closed:
            unclosed.append(start + 1)
    return unclosed


# ---------------------------------------------------------------------------
# Check: links
# ---------------------------------------------------------------------------


MARKDOWN_SUFFIXES = {".md", ".markdown"}


@dataclass
class _LinkContext:
    files: set[str]
    directories: set[str]
    documents: dict[str, MarkdownDocument]


def check_links(root: Path, files: Sequence[str]) -> CheckResult:
    result = CheckResult("links")
    parser = make_markdown_parser()
    markdown_files = files_with_suffix(files, MARKDOWN_SUFFIXES)
    documents: dict[str, MarkdownDocument] = {}

    for path in markdown_files:
        try:
            documents[path] = parse_markdown(path, read_text(root, path), parser)
        except (OSError, UnicodeDecodeError) as exc:
            result.findings.append(Finding("links", path, None, describe_read_error(exc)))

    context = _LinkContext(set(files), tracked_directories(files), documents)
    internal = external = 0

    for document in documents.values():
        for line in unclosed_fence_lines(document):
            result.findings.append(
                Finding("links", document.path, line, "fenced code block is not closed")
            )
        for reference in document.references:
            finding, is_external = _check_reference(document, reference, context)
            if is_external:
                external += 1
                continue
            internal += 1
            if finding:
                result.findings.append(finding)

    result.files_checked = len(documents)
    result.details = (
        f"{len(documents)} Markdown files, {internal} internal references, "
        f"{external} external references not fetched"
    )
    return result


def _check_reference(
    document: MarkdownDocument, reference: Reference, context: _LinkContext
) -> tuple[Finding | None, bool]:
    def finding(message: str) -> Finding:
        return Finding("links", document.path, reference.line, message)

    target = reference.target.strip()
    if not target:
        return finding(f"empty {reference.kind} target"), False

    parts = urlsplit(target)
    if parts.scheme or parts.netloc:
        return None, True

    raw_path = unquote(parts.path)
    fragment = unquote(parts.fragment)

    if not raw_path:
        destination = document.path
    else:
        if raw_path.startswith("/"):
            joined = raw_path.lstrip("/")
        else:
            joined = posixpath.join(posixpath.dirname(document.path), raw_path)
        destination = posixpath.normpath(joined) if joined else "."
        shown = describe_link_path(raw_path, bool(parts.query))
        if destination == ".." or destination.startswith("../"):
            return finding(f"{reference.kind} target points outside the repository: {shown}"), False
        if destination not in context.files and destination not in context.directories:
            return finding(f"{reference.kind} target not found: {shown}"), False

    if fragment and destination in context.documents:
        if fragment not in context.documents[destination].anchors:
            return finding(f"anchor not found: {describe_fragment(fragment)} in {destination}"), False

    return None, False


SAFE_FRAGMENT = re.compile(r"^[\w.-]{1,100}$")


def describe_link_path(path: str, has_query: bool) -> str:
    """Show a link path for diagnostics, omitting query strings and parameter-like segments."""
    segments = ["[omitted]" if "=" in segment or "@" in segment else segment for segment in path.split("/")]
    shown = "/".join(segments)
    return f"{shown} (query omitted)" if has_query else shown


def describe_fragment(fragment: str) -> str:
    return f"#{fragment}" if SAFE_FRAGMENT.match(fragment) else "#[fragment omitted]"


# ---------------------------------------------------------------------------
# Check: SVG
# ---------------------------------------------------------------------------


SVG_NAMESPACE = "http://www.w3.org/2000/svg"
FORBIDDEN_SVG_ELEMENTS = {"script", "foreignobject", "iframe", "embed", "object", "handler"}
REFERENCE_ATTRIBUTES = {"href", "src"}
SAFE_DATA_URI = re.compile(r"^data:image/(?:png|jpeg|gif|webp);base64,", re.IGNORECASE)
CSS_URL = re.compile(r"url\(\s*(['\"]?)(.*?)\1\s*\)", re.IGNORECASE)
JAVASCRIPT_URI = re.compile(r"javascript\s*:", re.IGNORECASE)
UNSAFE_XML_DECLARATION = re.compile(rb"<!DOCTYPE|<!ENTITY", re.IGNORECASE)
PROCESSING_INSTRUCTION = re.compile(rb"<\?(?!xml[\s?])", re.IGNORECASE)


def local_name(qualified: str) -> str:
    return qualified.rsplit("}", 1)[-1]


def is_safe_reference(value: str) -> bool:
    stripped = value.strip()
    return not stripped or stripped.startswith("#") or bool(SAFE_DATA_URI.match(stripped))


def check_svgs(root: Path, files: Sequence[str]) -> CheckResult:
    result = CheckResult("svg")
    svg_files = files_with_suffix(files, {".svg"})
    for path in svg_files:
        result.findings.extend(validate_svg(root, path))
    result.files_checked = len(svg_files)
    result.details = f"{len(svg_files)} SVG files"
    return result


def validate_svg(root: Path, path: str) -> list[Finding]:
    def finding(message: str, line: int | None = None) -> Finding:
        return Finding("svg", path, line, message)

    try:
        raw = read_tracked_bytes(root, path)
    except OSError as exc:
        return [finding(describe_read_error(exc))]

    if UNSAFE_XML_DECLARATION.search(raw):
        return [finding("DOCTYPE or ENTITY declarations are not allowed")]
    if PROCESSING_INSTRUCTION.search(raw):
        return [finding("XML processing instructions other than the XML declaration are not allowed")]

    try:
        svg_root = ET.fromstring(raw)
    except ET.ParseError as exc:
        line = exc.position[0] if exc.position else None
        return [finding(f"not well-formed XML: {exc}", line)]

    if svg_root.tag != f"{{{SVG_NAMESPACE}}}svg":
        return [finding(f"root element must be <svg> in the {SVG_NAMESPACE} namespace")]

    findings: list[Finding] = []
    for element in svg_root.iter():
        findings.extend(_svg_element_findings(element, finding))
    return findings


FindingFactory = Callable[[str], Finding]


def _svg_element_findings(element: ET.Element, finding: FindingFactory) -> list[Finding]:
    findings: list[Finding] = []
    name = local_name(element.tag)

    if name.lower() in FORBIDDEN_SVG_ELEMENTS:
        findings.append(finding(f"active element <{name}> is not allowed"))
    if name == "style" and element.text:
        findings.extend(_css_findings(element.text, f"<{name}>", finding))
    if name in ("animate", "set") and local_name(element.get("attributeName", "")).lower() in REFERENCE_ATTRIBUTES:
        findings.append(finding(f"<{name}> must not animate link attributes"))

    for attribute, value in element.attrib.items():
        attribute_name = local_name(attribute).lower()
        if attribute_name.startswith("on"):
            findings.append(finding(f"event handler attribute '{attribute_name}' on <{name}> is not allowed"))
        elif attribute_name in REFERENCE_ATTRIBUTES and not is_safe_reference(value):
            findings.append(finding(f"external or active reference in <{name}> {attribute_name}"))
        elif attribute_name == "style":
            findings.extend(_css_findings(value, f"<{name}> style", finding))
        elif JAVASCRIPT_URI.search(value):
            findings.append(finding(f"javascript: URI in <{name}> {attribute_name}"))
    return findings


def _css_findings(css: str, where: str, finding: FindingFactory) -> list[Finding]:
    findings: list[Finding] = []
    if "@import" in css.lower():
        findings.append(finding(f"CSS @import is not allowed in {where}"))
    for match in CSS_URL.finditer(css):
        if not is_safe_reference(match.group(2)):
            findings.append(finding(f"external CSS url() reference in {where}"))
    return findings


# ---------------------------------------------------------------------------
# Check: CSV
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class CsvContract:
    path: str
    delimiter: str
    header: tuple[str, ...]
    min_data_rows: int = 1


CSV_CONTRACTS: tuple[CsvContract, ...] = (
    CsvContract(
        path="assets/examples/card-import-demo.csv",
        delimiter=";",
        header=("fecha", "operacion", "importe", "notas"),
    ),
)


def check_csv(
    root: Path, files: Sequence[str], contracts: Sequence[CsvContract] = CSV_CONTRACTS
) -> CheckResult:
    result = CheckResult("csv")
    tracked = set(files)
    for contract in contracts:
        if contract.path not in tracked:
            result.findings.append(Finding("csv", contract.path, None, "required CSV file is not tracked"))
            continue
        result.findings.extend(validate_csv(root, contract))

    covered = {contract.path for contract in contracts}
    uncovered = [path for path in files_with_suffix(files, {".csv"}) if path not in covered]
    result.files_checked = len(contracts)
    result.details = f"{len(contracts)} CSV contracts"
    if uncovered:
        result.details += f", {len(uncovered)} CSV files without contract (not validated)"
    return result


def validate_csv(root: Path, contract: CsvContract) -> list[Finding]:
    def finding(message: str, line: int | None = None) -> Finding:
        return Finding("csv", contract.path, line, message)

    try:
        raw = read_tracked_bytes(root, contract.path)
    except OSError as exc:
        return [finding(describe_read_error(exc))]

    if raw.startswith(codecs.BOM_UTF8):
        return [finding("file must be UTF-8 without BOM")]
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        return [finding(f"file is not valid UTF-8 (byte offset {exc.start})")]
    if not text.strip():
        return [finding("file is empty")]

    reader = csv.reader(io.StringIO(text, newline=""), delimiter=contract.delimiter, strict=True)
    rows: list[tuple[int, list[str]]] = []
    try:
        for row in reader:
            rows.append((reader.line_num, row))
    except csv.Error as exc:
        return [finding(f"malformed CSV: {exc}", reader.line_num)]

    header_line, header = rows[0]
    if tuple(header) != contract.header:
        return [finding(_header_mismatch_message(header, contract), header_line)]

    findings: list[Finding] = []
    expected = len(contract.header)
    data_rows = 0
    for line, row in rows[1:]:
        if not row:
            findings.append(finding("empty record", line))
        elif len(row) != expected:
            findings.append(finding(f"expected {expected} fields, found {len(row)}", line))
        else:
            data_rows += 1
    if data_rows < contract.min_data_rows:
        findings.append(finding(f"expected at least {contract.min_data_rows} data record(s), found {data_rows}"))
    return findings


def _header_mismatch_message(header: list[str], contract: CsvContract) -> str:
    expected = contract.delimiter.join(contract.header)
    message = f"header must be exactly '{expected}'"
    if len(header) == 1 and any(sep in header[0] for sep in (",", "\t", "|")):
        message += f"; the file appears to use a delimiter other than '{contract.delimiter}'"
    return message


# ---------------------------------------------------------------------------
# Check: privacy
# ---------------------------------------------------------------------------


ENV_TEMPLATE_NAMES = {".env.example", ".env.sample", ".env.template", ".env.dist"}
SSH_KEY_NAMES = {"id_rsa", "id_dsa", "id_ecdsa", "id_ed25519"}
FORBIDDEN_SUFFIXES: tuple[tuple[tuple[str, ...], str], ...] = (
    ((".pem", ".key", ".p12", ".pfx", ".jks", ".keystore"), "private key or certificate store"),
    (
        (".db", ".sqlite", ".sqlite3", ".db-journal", ".db-wal", ".db-shm", ".sqlite-wal", ".sqlite-shm"),
        "database file",
    ),
    ((".bak", ".backup", ".dump", ".sql.gz", ".sql.bz2", ".sql.xz"), "backup or data dump"),
)

SECRET_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("PEM private key", re.compile(r"-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY(?: BLOCK)?-----")),
    ("AWS access key id", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("GitHub token", re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{36,}|github_pat_[A-Za-z0-9_]{22,})\b")),
    ("Slack token", re.compile(r"\bxox[abposr]-[A-Za-z0-9-]{10,}")),
    ("Google API key", re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b")),
    ("Stripe live key", re.compile(r"\b(?:sk|rk)_live_[0-9A-Za-z]{20,}\b")),
    ("npm token", re.compile(r"\bnpm_[A-Za-z0-9]{36}\b")),
    ("JSON Web Token", re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}")),
)
DUMP_HEADER = re.compile(r"^-- (?:PostgreSQL database dump|MySQL dump)", re.MULTILINE)
URL_CREDENTIALS = re.compile(r"\b[a-z][a-z0-9+.-]*://[^/\s:@'\"]+:([^/\s@'\"]+)@", re.IGNORECASE)
ENV_ASSIGNMENT = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*?)\s*$")
SECRET_KEY_NAME = re.compile(r"PASSWORD|PASSWD|SECRET|TOKEN|API_?KEY|PRIVATE_?KEY|CREDENTIAL", re.IGNORECASE)
PLACEHOLDER = re.compile(
    r"^(?:<[^>]*>|\$\{[^}]*\}|\$[A-Za-z_][A-Za-z0-9_]*|\{\{[^}]*\}\}|x+|\*+|\.{3}|"
    r"changeme|change[-_]me|replace[-_]?me|example|placeholder|dummy|password|pass|secret|"
    r"your[-_][A-Za-z0-9_-]*)$",
    re.IGNORECASE,
)
SQLITE_MAGIC = b"SQLite format 3\x00"
MIN_SECRET_VALUE_LENGTH = 8


def is_placeholder(value: str) -> bool:
    stripped = value.strip().strip("'\"")
    return len(stripped) < MIN_SECRET_VALUE_LENGTH or bool(PLACEHOLDER.match(stripped))


def is_env_file(name: str) -> bool:
    return name == ".env" or name.startswith(".env.")


def classify_path(path: str) -> str | None:
    """Return the kind of forbidden file a tracked path represents, if any."""
    name = PurePosixPath(path).name.lower()
    if is_env_file(name) and name not in ENV_TEMPLATE_NAMES:
        return "environment file"
    if name in SSH_KEY_NAMES:
        return "SSH private key"
    if name == "credentials.json":
        return "credentials file"
    for suffixes, kind in FORBIDDEN_SUFFIXES:
        if name.endswith(suffixes):
            return kind
    return None


def check_privacy(root: Path, files: Sequence[str]) -> CheckResult:
    result = CheckResult("privacy")
    for path in files:
        result.findings.extend(scan_file_privacy(root, path))
    result.files_checked = len(files)
    result.details = f"{len(files)} tracked files"
    return result


def scan_file_privacy(root: Path, path: str) -> list[Finding]:
    def finding(kind: str, line: int | None = None) -> Finding:
        return Finding("privacy", path, line, f"{kind} detected (content redacted)")

    findings: list[Finding] = []
    kind = classify_path(path)
    if kind:
        findings.append(finding(kind))

    try:
        raw = read_tracked_bytes(root, path)
    except OSError as exc:
        return [*findings, Finding("privacy", path, None, describe_read_error(exc))]

    if raw.startswith(SQLITE_MAGIC):
        return [*findings, finding("SQLite database content")]
    if b"\x00" in raw[:8192]:
        return findings

    text = normalize_newlines(raw.decode("utf-8", errors="replace"))
    if DUMP_HEADER.search(text):
        findings.append(finding("database dump header"))

    check_env_values = is_env_file(PurePosixPath(path).name.lower())
    for number, line in enumerate(text.split("\n"), start=1):
        findings.extend(finding(kind, number) for kind in secret_kinds_in_line(line, check_env_values))
    return findings


def secret_kinds_in_line(line: str, check_env_values: bool = False) -> list[str]:
    kinds = [name for name, pattern in SECRET_PATTERNS if pattern.search(line)]
    for match in URL_CREDENTIALS.finditer(line):
        if not is_placeholder(unquote(match.group(1))):
            kinds.append("credentials embedded in URL")
    if check_env_values:
        assignment = ENV_ASSIGNMENT.match(line)
        if assignment and SECRET_KEY_NAME.search(assignment.group(1)) and not is_placeholder(assignment.group(2)):
            kinds.append("secret value in environment file")
    return kinds


# ---------------------------------------------------------------------------
# Runner and CLI
# ---------------------------------------------------------------------------


def check_mermaid(root: Path, files: Sequence[str]) -> CheckResult:
    from mermaid_check import check_mermaid as run_mermaid_check

    return run_mermaid_check(root, files)


CHECKS = {
    "links": check_links,
    "svg": check_svgs,
    "csv": check_csv,
    "privacy": check_privacy,
    "mermaid": check_mermaid,
}


def run_checks(root: Path, files: Sequence[str], selected: Sequence[str]) -> list[CheckResult]:
    return [CHECKS[name](root, files) for name in selected]


def report(results: Sequence[CheckResult], stream: TextIO | None = None) -> None:
    stream = stream or sys.stdout
    annotate = os.environ.get("GITHUB_ACTIONS") == "true"
    for result in results:
        for item in result.findings:
            print(item.format(), file=stream)
            if annotate:
                print(item.annotation(), file=stream)

    total = sum(len(result.findings) for result in results)
    print("\nDocumentation validation summary", file=stream)
    for result in results:
        status = "PASS" if result.passed else f"FAIL ({len(result.findings)} errors)"
        print(f"  {result.name:<8} {status:<16} {result.details}", file=stream)
    print(f"Result: {'PASS' if total == 0 else 'FAIL'} ({total} errors)", file=stream)


def parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Validate repository documentation.")
    parser.add_argument(
        "--root",
        type=Path,
        default=Path(__file__).resolve().parent.parent,
        help="repository root (default: parent of the scripts directory)",
    )
    parser.add_argument(
        "--check",
        action="append",
        choices=SELECTABLE_CHECKS,
        help="run only the given check; may be repeated (default: all checks)",
    )
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    selected = args.check or list(ALL_CHECKS)
    root = args.root.resolve()
    try:
        inventory = list_tracked_files(root)
        results = [inventory_result(inventory), *run_checks(root, inventory.files, selected)]
    except SetupError as exc:
        print(f"error: {sanitize_diagnostic(str(exc))}", file=sys.stderr)
        return EXIT_SETUP_ERROR

    report(results)
    return EXIT_OK if all(result.passed for result in results) else EXIT_FINDINGS


if __name__ == "__main__":
    sys.exit(main())
