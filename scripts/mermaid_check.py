"""Extract Mermaid fences and validate them with the isolated Node checker.

Diagram bodies are sent to Node.js as JSON on stdin. Diagnostics keep only
controlled fields: relative path, document line, optional column, error kind
and a short safe message. Parser text, diagram source and subprocess output
are never copied into findings.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Sequence

import validate_docs as vd
from validator_errors import SetupError

CHECKER_PATH = Path(__file__).resolve().parent.parent / "tools" / "mermaid-check" / "check.mjs"
TIMEOUT_SECONDS = 30
MAX_DIAGRAMS = 100
MAX_DIAGRAM_CHARS = 100_000
MAX_INPUT_BYTES = 1_500_000
MAX_OUTPUT_BYTES = 500_000
ALLOWED_ERROR_KINDS = frozenset({"EMPTY", "SYNTAX", "UNSUPPORTED", "PARSE"})
SAFE_MESSAGES = {
    "EMPTY": "empty Mermaid diagram",
    "SYNTAX": "invalid Mermaid syntax",
    "UNSUPPORTED": "unsupported Mermaid diagram type",
    "PARSE": "Mermaid parser failed",
}


@dataclass(frozen=True)
class MermaidDiagram:
    id: int
    path: str
    fence_line: int
    content_line: int
    content: str


def fence_language(info: str) -> str:
    parts = info.strip().split(None, 1)
    return parts[0].lower() if parts else ""


def is_mermaid_fence(info: str) -> bool:
    return fence_language(info) == "mermaid"


def extract_diagrams(document: vd.MarkdownDocument, start_id: int = 1) -> list[MermaidDiagram]:
    diagrams: list[MermaidDiagram] = []
    next_id = start_id
    for token in document.tokens:
        if token.type != "fence" or not token.map or not is_mermaid_fence(token.info):
            continue
        fence_line = token.map[0] + 1
        diagrams.append(
            MermaidDiagram(
                id=next_id,
                path=document.path,
                fence_line=fence_line,
                content_line=fence_line + 1,
                content=token.content,
            )
        )
        next_id += 1
    return diagrams


def document_line(diagram: MermaidDiagram, relative_line: int | None) -> int:
    if isinstance(relative_line, int) and relative_line >= 1:
        return diagram.content_line + relative_line - 1
    return diagram.fence_line


def safe_message(error_kind: str, column: int | None) -> str:
    message = SAFE_MESSAGES[error_kind]
    if error_kind == "SYNTAX" and isinstance(column, int) and column >= 1:
        return f"{message} at column {column}"
    return message


def _require_positive_int(value: Any, label: str) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or value < 1:
        raise SetupError(f"mermaid checker returned an invalid {label}")
    return value


def parse_checker_response(raw: bytes, expected_ids: Sequence[int]) -> dict[int, dict[str, Any]]:
    if len(raw) > MAX_OUTPUT_BYTES:
        raise SetupError("mermaid checker output exceeds size limit")
    try:
        payload = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise SetupError("mermaid checker returned invalid JSON") from exc
    if not isinstance(payload, dict) or set(payload) != {"results"} or not isinstance(payload["results"], list):
        raise SetupError("mermaid checker returned an invalid result object")

    expected = list(expected_ids)
    seen: dict[int, dict[str, Any]] = {}
    for item in payload["results"]:
        if not isinstance(item, dict):
            raise SetupError("mermaid checker returned an invalid result object")
        identifier = _require_positive_int(item.get("id"), "diagram identifier")
        if identifier in seen:
            raise SetupError("mermaid checker returned duplicate diagram identifiers")
        if identifier not in expected:
            raise SetupError("mermaid checker returned an unknown diagram identifier")
        ok = item.get("ok")
        if not isinstance(ok, bool):
            raise SetupError("mermaid checker returned an invalid result object")
        if ok:
            if set(item) != {"id", "ok"}:
                raise SetupError("mermaid checker returned an invalid result object")
        else:
            allowed = {"id", "ok", "error_kind", "line", "column"}
            kind = item.get("error_kind")
            if set(item) - allowed or not isinstance(kind, str) or kind not in ALLOWED_ERROR_KINDS:
                raise SetupError("mermaid checker returned an invalid result object")
            if "line" in item:
                _require_positive_int(item["line"], "line")
            if "column" in item:
                _require_positive_int(item["column"], "column")
        seen[identifier] = item

    missing = [identifier for identifier in expected if identifier not in seen]
    if missing or len(seen) != len(expected):
        raise SetupError("mermaid checker returned incomplete results")
    return seen


def invoke_checker(diagrams: Sequence[dict[str, Any]]) -> bytes:
    node = shutil.which("node")
    if not node:
        raise SetupError("Node.js executable not found")
    if not CHECKER_PATH.is_file():
        raise SetupError("Mermaid checker script not found")
    if not (CHECKER_PATH.parent / "node_modules" / "mermaid").exists():
        raise SetupError("Mermaid checker dependencies are not installed")

    payload = json.dumps({"diagrams": list(diagrams)}, ensure_ascii=False).encode("utf-8")
    if len(payload) > MAX_INPUT_BYTES:
        raise SetupError("Mermaid checker input exceeds size limit")
    try:
        completed = subprocess.run(
            [node, str(CHECKER_PATH)],
            input=payload,
            capture_output=True,
            timeout=TIMEOUT_SECONDS,
            check=False,
            cwd=str(CHECKER_PATH.parent),
        )
    except subprocess.TimeoutExpired as exc:
        raise SetupError("Mermaid checker timed out") from exc
    except OSError as exc:
        raise SetupError("Mermaid checker could not be started") from exc
    if completed.returncode != 0:
        raise SetupError("Mermaid checker failed")
    return completed.stdout


def check_mermaid(root: Path, files: Sequence[str]) -> vd.CheckResult:
    result = vd.CheckResult("mermaid")
    parser = vd.make_markdown_parser()
    markdown_files = vd.files_with_suffix(files, vd.MARKDOWN_SUFFIXES)
    diagrams: list[MermaidDiagram] = []

    for path in markdown_files:
        try:
            document = vd.parse_markdown(path, vd.read_text(root, path), parser)
        except (OSError, UnicodeDecodeError) as exc:
            result.findings.append(vd.Finding("mermaid", path, None, vd.describe_read_error(exc)))
            continue
        diagrams.extend(extract_diagrams(document, start_id=len(diagrams) + 1))

    result.files_checked = len(markdown_files)
    result.details = f"{len(markdown_files)} Markdown files, {len(diagrams)} Mermaid diagrams"

    if len(diagrams) > MAX_DIAGRAMS:
        raise SetupError("too many Mermaid diagrams to validate")

    pending: list[MermaidDiagram] = []
    for diagram in diagrams:
        if diagram.content.strip() == "":
            result.findings.append(
                vd.Finding("mermaid", diagram.path, diagram.fence_line, SAFE_MESSAGES["EMPTY"])
            )
            continue
        if len(diagram.content) > MAX_DIAGRAM_CHARS:
            result.findings.append(
                vd.Finding("mermaid", diagram.path, diagram.fence_line, "Mermaid diagram exceeds size limit")
            )
            continue
        pending.append(diagram)

    if not pending:
        return result

    raw = invoke_checker([{"id": diagram.id, "diagram": diagram.content} for diagram in pending])
    parsed = parse_checker_response(raw, [diagram.id for diagram in pending])
    for diagram in pending:
        item = parsed[diagram.id]
        if item["ok"]:
            continue
        kind = item["error_kind"]
        column = item.get("column")
        result.findings.append(
            vd.Finding(
                "mermaid",
                diagram.path,
                document_line(diagram, item.get("line")),
                safe_message(kind, column if isinstance(column, int) else None),
            )
        )
    return result
