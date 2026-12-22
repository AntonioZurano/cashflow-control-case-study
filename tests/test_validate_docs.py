"""Tests for scripts/validate_docs.py using synthetic fixtures only.

Fake secrets are assembled at runtime so that this file never contains a
literal match for the privacy patterns it exercises.
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "scripts"))

import mermaid_check  # noqa: E402
import validate_docs as vd  # noqa: E402

VALID_SVG = (
    '<?xml version="1.0" encoding="UTF-8"?>\n'
    '<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" '
    'width="10" height="10" viewBox="0 0 10 10">\n'
    '  <defs><linearGradient id="g"><stop offset="0" stop-color="#fff"/></linearGradient></defs>\n'
    '  <rect width="10" height="10" fill="url(#g)" style="stroke: #000"/>\n'
    '  <use xlink:href="#g"/>\n'
    "</svg>\n"
)
VALID_CSV = "fecha;operacion;importe;notas\n2026-01-02;Compra;-12,50;demo\n2026-01-03;Abono;30,00;\n"


def fake_github_token() -> str:
    return "gh" + "p_" + "A1b2C3d4E5" * 4


def fake_aws_key() -> str:
    return "AK" + "IA" + "ZZZZEXAMPLE77777"


def fake_private_key() -> str:
    dashes = "-" * 5
    return (
        f"{dashes}BEGIN " + "PRIVATE KEY" + f"{dashes}\n"
        "MIIBVQIBADANBgkqhkiG9w0BAQEFAASCAT8wggE7AgEAAkEA\n"
        f"{dashes}END " + "PRIVATE KEY" + f"{dashes}\n"
    )


def fake_secret_value() -> str:
    return "Zq8v" + "N2pLr5tWx9"


class RepoFixture:
    """Temporary directory holding a synthetic repository."""

    def __init__(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.files: list[str] = []

    def write(self, path: str, content: str | bytes) -> None:
        target = self.root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            target.write_bytes(content)
        else:
            target.write_text(content, encoding="utf-8")
        if path not in self.files:
            self.files.append(path)

    def cleanup(self) -> None:
        self._tmp.cleanup()


class FixtureTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.repo = RepoFixture()
        self.addCleanup(self.repo.cleanup)

    def links(self) -> vd.CheckResult:
        return vd.check_links(self.repo.root, sorted(self.repo.files))

    def messages(self, result: vd.CheckResult) -> list[str]:
        return [finding.format() for finding in result.findings]


class SlugTests(unittest.TestCase):
    def test_slugify_handles_accents_punctuation_and_case(self) -> None:
        self.assertEqual(vd.slugify("Visión general"), "visión-general")
        self.assertEqual(vd.slugify("API: códigos & errores"), "api-códigos--errores")
        self.assertEqual(vd.slugify("snake_case y 2 espacios"), "snake_case-y-2-espacios")

    def test_slugger_suffixes_duplicates(self) -> None:
        slugger = vd.HeadingSlugger()
        self.assertEqual([slugger.slug("Intro"), slugger.slug("Intro"), slugger.slug("Intro")],
                         ["intro", "intro-1", "intro-2"])


class LinkTests(FixtureTestCase):
    def test_valid_links_and_images(self) -> None:
        self.repo.write("README.md", "# T\n\n[Doc](docs/guide.md) ![Img](assets/a.svg) [Dir](docs/)\n")
        self.repo.write("docs/guide.md", "# Guide\n")
        self.repo.write("assets/a.svg", VALID_SVG)
        result = self.links()
        self.assertEqual(result.findings, [])
        self.assertIn("3 internal references", result.details)

    def test_broken_link_is_reported_with_line(self) -> None:
        self.repo.write("README.md", "# T\n\nIntro\n[Missing](docs/missing.md)\n")
        result = self.links()
        self.assertEqual(len(result.findings), 1)
        self.assertEqual(result.findings[0].line, 4)
        self.assertIn("link target not found: docs/missing.md", result.findings[0].message)

    def test_missing_image_is_reported(self) -> None:
        self.repo.write("README.md", "![Shot](assets/missing.svg)\n")
        self.assertIn("image target not found", self.messages(self.links())[0])

    def test_missing_html_image_is_reported(self) -> None:
        self.repo.write("README.md", '<p align="center"><img src="assets/missing.png" alt="x"></p>\n')
        self.assertIn("image target not found", self.messages(self.links())[0])

    def test_untracked_file_does_not_satisfy_link(self) -> None:
        self.repo.write("README.md", "[Local](notes.md)\n")
        (self.repo.root / "notes.md").write_text("untracked\n", encoding="utf-8")
        self.assertEqual(len(self.links().findings), 1)

    def test_relative_links_resolve_from_source_directory(self) -> None:
        self.repo.write("docs/incidents/case.md", "[CSV](../../assets/demo.csv) [Sibling](other.md)\n")
        self.repo.write("docs/incidents/other.md", "# Other\n")
        self.repo.write("assets/demo.csv", VALID_CSV)
        self.assertEqual(self.links().findings, [])

    def test_root_relative_path_from_subdirectory_is_broken(self) -> None:
        self.repo.write("docs/case.md", "[CSV](assets/demo.csv)\n")
        self.repo.write("assets/demo.csv", VALID_CSV)
        self.assertEqual(len(self.links().findings), 1)

    def test_leading_slash_resolves_from_repository_root(self) -> None:
        self.repo.write("docs/case.md", "[Readme](/README.md)\n")
        self.repo.write("README.md", "# Readme\n")
        self.assertEqual(self.links().findings, [])

    def test_paths_with_spaces_and_encoded_characters(self) -> None:
        self.repo.write("README.md", "[A](<docs/my file.md>) [B](docs/my%20file.md) [C](docs/visi%C3%B3n.md)\n")
        self.repo.write("docs/my file.md", "# File\n")
        self.repo.write("docs/visión.md", "# Visión\n")
        self.assertEqual(self.links().findings, [])

    def test_local_anchor_valid_and_missing(self) -> None:
        self.repo.write("README.md", "# Visión general\n\n## Datos\n\n[ok](#visión-general) [enc](#visi%C3%B3n-general) [bad](#nada)\n")
        messages = self.messages(self.links())
        self.assertEqual(len(messages), 1)
        self.assertIn("anchor not found: #nada", messages[0])

    def test_cross_document_anchor_valid_and_missing(self) -> None:
        self.repo.write("README.md", "[ok](docs/api.md#errores) [bad](docs/api.md#missing)\n")
        self.repo.write("docs/api.md", "# API\n\n## Errores\n")
        messages = self.messages(self.links())
        self.assertEqual(len(messages), 1)
        self.assertIn("#missing in docs/api.md", messages[0])

    def test_repeated_headings_get_numbered_anchors(self) -> None:
        self.repo.write("README.md", "# Notas\n\n# Notas\n\n[1](#notas) [2](#notas-1) [3](#notas-2)\n")
        messages = self.messages(self.links())
        self.assertEqual(len(messages), 1)
        self.assertIn("#notas-2", messages[0])

    def test_heading_with_inline_code_and_link(self) -> None:
        self.repo.write("README.md", "## Uso de `npm ci` y [Git](https://git-scm.com)\n\n[x](#uso-de-npm-ci-y-git)\n")
        self.assertEqual(self.links().findings, [])

    def test_html_anchor_is_a_valid_target(self) -> None:
        self.repo.write("README.md", '<a id="custom-anchor"></a>\n\n[x](#custom-anchor)\n')
        self.assertEqual(self.links().findings, [])

    def test_links_inside_code_are_ignored(self) -> None:
        self.repo.write("README.md", "```md\n[broken](missing.md)\n```\n\nInline `[x](missing.md)` text.\n\n    [indented](missing.md)\n")
        self.assertEqual(self.links().findings, [])

    def test_reference_style_link_is_checked(self) -> None:
        self.repo.write("README.md", "See [guide][g].\n\n[g]: docs/missing.md\n")
        self.assertEqual(len(self.links().findings), 1)

    def test_link_escaping_repository_is_reported(self) -> None:
        self.repo.write("docs/a.md", "[out](../../outside.md)\n")
        self.assertIn("outside the repository", self.messages(self.links())[0])

    def test_external_links_are_not_fetched(self) -> None:
        self.repo.write("README.md", "[ext](https://invalid.example/x) <https://invalid.example> [mail](mailto:a@example.com)\n")
        result = self.links()
        self.assertEqual(result.findings, [])
        self.assertIn("3 external references not fetched", result.details)

    def test_empty_link_target_is_reported(self) -> None:
        self.repo.write("README.md", "[empty]()\n")
        self.assertIn("empty link target", self.messages(self.links())[0])

    def test_unclosed_fence_is_reported(self) -> None:
        self.repo.write("README.md", "# T\n\n```sql\nSELECT 1;\n")
        result = self.links()
        self.assertEqual(len(result.findings), 1)
        self.assertEqual(result.findings[0].line, 3)
        self.assertIn("not closed", result.findings[0].message)

    def test_closed_fences_pass(self) -> None:
        self.repo.write("README.md", "```sql\nSELECT 1;\n```\n\n~~~~text\n```\n~~~~\n\n> ```\n> quoted\n> ```\n")
        self.assertEqual(self.links().findings, [])


class SvgTests(FixtureTestCase):
    def svg_findings(self, content: str) -> list[str]:
        self.repo.write("a.svg", content)
        return self.messages(vd.check_svgs(self.repo.root, self.repo.files))

    def test_valid_svg_passes_and_namespace_is_not_external(self) -> None:
        self.assertEqual(self.svg_findings(VALID_SVG), [])

    def test_malformed_svg(self) -> None:
        self.assertIn("not well-formed XML", self.svg_findings('<svg xmlns="http://www.w3.org/2000/svg"><rect></svg>')[0])

    def test_non_svg_root(self) -> None:
        self.assertIn("root element", self.svg_findings("<html><body/></html>")[0])

    def test_script_element(self) -> None:
        content = '<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>'
        self.assertIn("<script>", self.svg_findings(content)[0])

    def test_event_handler(self) -> None:
        content = '<svg xmlns="http://www.w3.org/2000/svg" onload="alert(1)"><rect/></svg>'
        self.assertIn("event handler", self.svg_findings(content)[0])

    def test_foreign_object(self) -> None:
        content = '<svg xmlns="http://www.w3.org/2000/svg"><foreignObject><div/></foreignObject></svg>'
        self.assertIn("foreignObject", self.svg_findings(content)[0])

    def test_external_and_javascript_references(self) -> None:
        content = (
            '<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink">'
            '<image href="https://invalid.example/x.png"/><a xlink:href="javascript:alert(1)"><rect/></a></svg>'
        )
        findings = self.svg_findings(content)
        self.assertEqual(len(findings), 2)
        self.assertTrue(all("external or active reference" in item for item in findings))

    def test_external_css_url(self) -> None:
        content = '<svg xmlns="http://www.w3.org/2000/svg"><style>rect { fill: url(https://invalid.example/a) }</style></svg>'
        self.assertIn("url()", self.svg_findings(content)[0])

    def test_doctype_and_entities_are_rejected(self) -> None:
        content = '<?xml version="1.0"?><!DOCTYPE svg [<!ENTITY x "y">]><svg xmlns="http://www.w3.org/2000/svg">&x;</svg>'
        self.assertIn("DOCTYPE or ENTITY", self.svg_findings(content)[0])


class CsvTests(FixtureTestCase):
    CONTRACT = vd.CsvContract("data.csv", ";", ("fecha", "operacion", "importe", "notas"))

    def csv_findings(self, content: str | bytes) -> list[str]:
        self.repo.write("data.csv", content)
        return self.messages(vd.check_csv(self.repo.root, self.repo.files, (self.CONTRACT,)))

    def test_valid_csv(self) -> None:
        self.assertEqual(self.csv_findings(VALID_CSV), [])

    def test_more_records_are_allowed(self) -> None:
        rows = "".join(f"2026-01-{day:02d};Compra;-1,00;demo\n" for day in range(1, 12))
        self.assertEqual(self.csv_findings("fecha;operacion;importe;notas\n" + rows), [])

    def test_wrong_delimiter(self) -> None:
        findings = self.csv_findings("fecha,operacion,importe,notas\n2026-01-02,Compra,-12.50,demo\n")
        self.assertIn("delimiter other than ';'", findings[0])

    def test_inconsistent_columns(self) -> None:
        findings = self.csv_findings("fecha;operacion;importe;notas\n2026-01-02;Compra;-12,50\n")
        self.assertEqual(len(findings), 2)
        self.assertIn("data.csv:2: [csv] expected 4 fields, found 3", findings[0])

    def test_empty_file(self) -> None:
        self.assertIn("file is empty", self.csv_findings("")[0])

    def test_header_only(self) -> None:
        self.assertIn("at least 1 data record", self.csv_findings("fecha;operacion;importe;notas\n")[0])

    def test_wrong_header(self) -> None:
        self.assertIn("header must be exactly", self.csv_findings("date;op;amount;notes\na;b;c;d\n")[0])

    def test_invalid_utf8_and_bom(self) -> None:
        self.assertIn("not valid UTF-8", self.csv_findings(b"fecha;operacion;importe;notas\n\xff;b;c;d\n")[0])
        self.assertIn("without BOM", self.csv_findings(b"\xef\xbb\xbf" + VALID_CSV.encode())[0])

    def test_missing_contract_file(self) -> None:
        result = vd.check_csv(self.repo.root, [], (self.CONTRACT,))
        self.assertIn("not tracked", result.findings[0].message)


class PrivacyTests(FixtureTestCase):
    def privacy(self) -> vd.CheckResult:
        return vd.check_privacy(self.repo.root, self.repo.files)

    def assert_detects(self, path: str, content: str | bytes, kind: str) -> vd.CheckResult:
        self.repo.write(path, content)
        result = self.privacy()
        self.assertTrue(any(kind in item.message for item in result.findings), self.messages(result))
        return result

    def test_detects_private_key(self) -> None:
        result = self.assert_detects("docs/key.md", "Text\n" + fake_private_key(), "PEM private key")
        self.assertEqual(result.findings[0].line, 2)

    def test_detects_tokens(self) -> None:
        self.assert_detects("notes.txt", f"token: {fake_github_token()}\n", "GitHub token")
        self.assert_detects("cfg.yml", f"key: {fake_aws_key()}\n", "AWS access key id")

    def test_detects_url_credentials(self) -> None:
        url = "postgres://app:" + fake_secret_value() + "@db.invalid/app"
        self.assert_detects("docs/db.md", f"`{url}`\n", "credentials embedded in URL")

    def test_detects_env_file(self) -> None:
        self.assert_detects(".env", "DEBUG=1\n", "environment file")
        self.assert_detects("config/.env.production", "DEBUG=1\n", "environment file")

    def test_env_example_with_real_value_is_detected(self) -> None:
        self.assert_detects(".env.example", f"API_TOKEN={fake_secret_value()}\n", "secret value in environment file")

    def test_env_example_with_placeholders_passes(self) -> None:
        self.repo.write(".env.example", "DB_PASSWORD=\nAPI_TOKEN=<token>\nJWT_SECRET=changeme\nSESSION_SECRET=${SESSION_SECRET}\nPORT=3000\n")
        self.assertEqual(self.privacy().findings, [])

    def test_detects_database_and_backup_files(self) -> None:
        self.assert_detects("data/app.sqlite", b"irrelevant", "database file")
        self.assert_detects("blob.bin", b"SQLite format 3\x00" + b"\x00" * 32, "SQLite database content")
        self.assert_detects("backups/2026.bak", "x", "backup or data dump")
        self.assert_detects("export.sql", "-- PostgreSQL database dump\nCREATE TABLE t();\n", "database dump header")

    def test_narrative_documentation_has_no_false_positives(self) -> None:
        self.repo.write(
            "README.md",
            "# Seguridad\n\n"
            "La tabla `usuarios` guarda `password_hash`, nunca la password en claro.\n"
            "El token de sesión y el secret JWT se leen de `JWT_SECRET` y `DB_PASSWORD`.\n"
            "Ejemplo: `postgres://user:password@localhost/db` o `https://<user>:<token>@host`.\n\n"
            "```sql\nCREATE TABLE usuarios (id INTEGER, password_hash TEXT NOT NULL);\n```\n",
        )
        self.repo.write("assets/demo.csv", VALID_CSV)
        self.assertEqual(self.privacy().findings, [])

    def test_findings_redact_sensitive_values(self) -> None:
        token = fake_github_token()
        secret = fake_secret_value()
        self.repo.write("leak.md", f"{token}\n")
        self.repo.write(".env.example", f"DB_PASSWORD={secret}\n")
        result = self.privacy()
        self.assertEqual(len(result.findings), 2)
        rendered = "\n".join(self.messages(result))
        self.assertNotIn(token, rendered)
        self.assertNotIn(secret, rendered)
        self.assertIn("content redacted", rendered)

    def test_validator_sources_have_no_privacy_findings(self) -> None:
        own_files = ["scripts/validate_docs.py", "tests/test_validate_docs.py"]
        result = vd.check_privacy(REPO_ROOT, own_files)
        self.assertEqual(result.findings, [], [item.format() for item in result.findings])


GIT_AVAILABLE = subprocess.run(["git", "--version"], capture_output=True).returncode == 0


class GitRepoTestCase(FixtureTestCase):
    def git_repo(self) -> None:
        subprocess.run(["git", "init", "-q", str(self.repo.root)], check=True)
        self.repo.write("README.md", "# Demo\n\n[CSV](assets/examples/card-import-demo.csv)\n")
        self.repo.write("assets/examples/card-import-demo.csv", VALID_CSV)
        self.repo.write("assets/shot.svg", VALID_SVG)

    def run_main(self, *args: str, github_actions: bool = False, stage: bool = True) -> tuple[int, str]:
        if stage:
            subprocess.run(["git", "-C", str(self.repo.root), "add", "-A"], check=True)
        out, err = io.StringIO(), io.StringIO()
        env = {key: value for key, value in os.environ.items() if key != "GITHUB_ACTIONS"}
        if github_actions:
            env["GITHUB_ACTIONS"] = "true"
        with mock.patch.dict(os.environ, env, clear=True):
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = vd.main(["--root", str(self.repo.root), *args])
        return code, out.getvalue() + err.getvalue()


@unittest.skipUnless(GIT_AVAILABLE, "git required")
class CliTests(GitRepoTestCase):
    def test_valid_repository_exits_zero(self) -> None:
        self.git_repo()
        code, output = self.run_main()
        self.assertEqual(code, vd.EXIT_OK, output)
        self.assertIn("Result: PASS", output)

    def test_broken_link_exits_one(self) -> None:
        self.git_repo()
        self.repo.write("docs/a.md", "[x](missing.md)\n")
        code, output = self.run_main()
        self.assertEqual(code, vd.EXIT_FINDINGS)
        self.assertIn("docs/a.md:1: [links]", output)

    def test_secret_exits_one_without_leaking(self) -> None:
        self.git_repo()
        token = fake_github_token()
        self.repo.write("docs/leak.md", f"value {token}\n")
        code, output = self.run_main("--check", "privacy")
        self.assertEqual(code, vd.EXIT_FINDINGS)
        self.assertNotIn(token, output)
        self.assertIn("docs/leak.md:1: [privacy] GitHub token detected", output)

    def test_check_selection_runs_only_requested_checks(self) -> None:
        self.git_repo()
        self.repo.write("docs/a.md", "[x](missing.md)\n")
        code, output = self.run_main("--check", "svg", "--check", "csv")
        self.assertEqual(code, vd.EXIT_OK, output)
        self.assertNotIn("links", output)

    def test_not_a_git_repository_exits_two(self) -> None:
        err = io.StringIO()
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
            code = vd.main(["--root", str(self.repo.root)])
        self.assertEqual(code, vd.EXIT_SETUP_ERROR)
        self.assertIn("cannot list tracked files", err.getvalue())


ANNOTATION = re.compile(r"^::error file=(?P<file>[^,:]*)(?:,line=\d+)?,title=(?P<title>[^,:]*)::(?P<message>.*)$")


class DiagnosticRedactionTests(FixtureTestCase):
    """Diagnostics of every check must never echo sensitive values."""

    def assert_redacted(self, result: vd.CheckResult, *values: str) -> str:
        self.assertTrue(result.findings, "expected the problem to still be detected")
        rendered = "\n".join(
            [item.format() for item in result.findings] + [item.annotation() for item in result.findings]
        )
        for value in values:
            self.assertEqual(rendered.count(value), 0, "sensitive value leaked into diagnostics")
        return rendered

    def test_broken_link_with_token_in_path(self) -> None:
        token = fake_github_token()
        self.repo.write("README.md", f"[x](docs/{token}.md)\n")
        rendered = self.assert_redacted(self.links(), token)
        self.assertIn("README.md:1: [links] link target not found", rendered)

    def test_broken_link_query_parameters_are_omitted(self) -> None:
        secret = fake_secret_value()
        self.repo.write("README.md", f"[x](docs/missing.md?api_key={secret}&mode=raw)\n")
        rendered = self.assert_redacted(self.links(), secret, "api_key")
        self.assertIn("docs/missing.md", rendered)
        self.assertIn("query omitted", rendered)

    def test_missing_image_with_credentials(self) -> None:
        key = fake_aws_key()
        self.repo.write("docs/a.md", f"![shot](../assets/{key}.png)\n")
        rendered = self.assert_redacted(self.links(), key)
        self.assertIn("image target not found", rendered)

    def test_missing_local_and_cross_document_anchor_with_token(self) -> None:
        token, secret = fake_github_token(), fake_secret_value()
        self.repo.write("README.md", f"# T\n\n[a](#{token}) [b](docs/a.md#token={secret})\n")
        self.repo.write("docs/a.md", "# A\n")
        result = self.links()
        self.assertEqual(len(result.findings), 2)
        rendered = self.assert_redacted(result, token, secret)
        self.assertIn("anchor not found", rendered)
        self.assertIn("in docs/a.md", rendered)

    def test_link_outside_repository_with_token(self) -> None:
        token = fake_github_token()
        self.repo.write("docs/a.md", f"[x](../../{token}/notes.md)\n")
        rendered = self.assert_redacted(self.links(), token)
        self.assertIn("outside the repository", rendered)

    def test_long_opaque_value_in_path_is_redacted(self) -> None:
        opaque = "Q7w" + "E9r2T4y6U8i0O1p3A5s7D9f2G4h6J8k0"
        self.repo.write("README.md", f"[x](exports/{opaque}/report.md)\n")
        rendered = self.assert_redacted(self.links(), opaque)
        self.assertIn("exports/", rendered)

    def test_read_errors_do_not_expose_local_paths(self) -> None:
        (self.repo.root / "a.svg").mkdir()
        result = vd.check_svgs(self.repo.root, ["a.svg"])
        rendered = self.assert_redacted(result, str(self.repo.root))
        self.assertIn("a.svg: [svg] cannot read file", rendered)

    def test_control_characters_cannot_forge_output_lines(self) -> None:
        self.repo.write("README.md", "[x](missing%0A::error%20file=forged::fake%0D.md)\n")
        result = self.links()
        for line in "\n".join(item.format() for item in result.findings).splitlines():
            self.assertFalse(line.startswith("::"), line)
        for item in result.findings:
            self.assertEqual(item.annotation().count("\n"), 0)
            self.assertRegex(item.annotation(), ANNOTATION)

    def test_annotation_escaping_follows_workflow_command_rules(self) -> None:
        self.assertEqual(vd.escape_annotation_data("50% done\r\nnext"), "50%25 done%0D%0Anext")
        self.assertEqual(vd.escape_annotation_property("docs/a,b:c.md"), "docs/a%2Cb%3Ac.md")
        finding = vd.Finding("links", "docs/a,b:c.md", 3, "100% broken: x, y")
        self.assertEqual(
            finding.annotation(),
            "::error file=docs/a%2Cb%3Ac.md,line=3,title=links::100%25 broken: x, y",
        )

    def test_useful_messages_are_preserved(self) -> None:
        self.repo.write("README.md", "[x](docs/missing.md) [y](#nada)\n")
        rendered = "\n".join(item.format() for item in self.links().findings)
        self.assertIn("link target not found: docs/missing.md", rendered)
        self.assertIn("anchor not found: #nada", rendered)


@unittest.skipUnless(GIT_AVAILABLE, "git required")
class RedactionCliTests(GitRepoTestCase):
    def sensitive_repo(self) -> tuple[str, str]:
        self.git_repo()
        token, secret = fake_github_token(), fake_secret_value()
        self.repo.write(
            "docs/a.md",
            f"[l](missing-{token}.md) ![i](img/{token}.png) [q](x.md?password={secret}) [f](#{token})\n",
        )
        return token, secret

    def assert_safe_output(self, output: str, *values: str) -> None:
        for value in values:
            self.assertEqual(output.count(value), 0, "sensitive value leaked into CLI output")
        annotations = [line for line in output.splitlines() if line.startswith("::")]
        for line in annotations:
            self.assertRegex(line, ANNOTATION)

    def test_links_check_alone_redacts_plain_output(self) -> None:
        token, secret = self.sensitive_repo()
        code, output = self.run_main("--check", "links")
        self.assertEqual(code, vd.EXIT_FINDINGS)
        self.assert_safe_output(output, token, secret)
        self.assertEqual(output.count("docs/a.md:1: [links]"), 4)

    def test_links_check_alone_redacts_github_annotations(self) -> None:
        token, secret = self.sensitive_repo()
        code, output = self.run_main("--check", "links", github_actions=True)
        self.assertEqual(code, vd.EXIT_FINDINGS)
        self.assert_safe_output(output, token, secret)
        self.assertEqual(sum(line.startswith("::error file=docs/a.md,line=1,title=links::") for line in output.splitlines()), 4)

    def test_all_checks_redact_output(self) -> None:
        token, secret = self.sensitive_repo()
        code, output = self.run_main(github_actions=True)
        self.assertEqual(code, vd.EXIT_FINDINGS)
        self.assert_safe_output(output, token, secret)
        self.assertIn("[privacy] GitHub token detected", output)


@unittest.skipUnless(hasattr(os, "symlink"), "symlinks required")
@unittest.skipUnless(GIT_AVAILABLE, "git required")
class SymlinkTests(GitRepoTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.outside = tempfile.TemporaryDirectory()
        self.addCleanup(self.outside.cleanup)
        self.outside_path = Path(self.outside.name)
        self.git_repo()

    def external_target(self) -> tuple[Path, str]:
        token = fake_github_token()
        target = self.outside_path / "external-notes.md"
        target.write_text(f"{token}\n[x](missing.md)\n", encoding="utf-8")
        return target, token

    def link(self, name: str, target: str | Path) -> None:
        path = self.repo.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        os.symlink(target, path)

    def assert_rejected(self, output: str, name: str) -> None:
        self.assertIn(f"{name}: [files] tracked symbolic link is not allowed", output)
        self.assertNotIn(str(self.outside_path), output)

    def test_regular_tracked_files_still_pass(self) -> None:
        code, output = self.run_main()
        self.assertEqual(code, vd.EXIT_OK, output)
        self.assertIn("files    PASS", output)

    def test_internal_symlink_is_rejected(self) -> None:
        self.link("docs/alias.md", "../README.md")
        code, output = self.run_main()
        self.assertEqual(code, vd.EXIT_FINDINGS)
        self.assert_rejected(output, "docs/alias.md")

    def test_external_symlink_is_rejected_without_reading_target(self) -> None:
        target, token = self.external_target()
        self.link("docs/external.md", target)
        with mock.patch.object(vd, "read_tracked_bytes", wraps=vd.read_tracked_bytes) as reader:
            code, output = self.run_main()
        self.assertEqual(code, vd.EXIT_FINDINGS)
        self.assert_rejected(output, "docs/external.md")
        self.assertNotIn(token, output)
        self.assertNotIn("missing.md", output)
        read_paths = [call.args[1] for call in reader.call_args_list]
        self.assertNotIn("docs/external.md", read_paths)
        self.assertIn("README.md", read_paths)

    def test_broken_symlink_is_rejected(self) -> None:
        self.link("assets/broken.svg", self.outside_path / "does-not-exist.svg")
        code, output = self.run_main("--check", "svg")
        self.assertEqual(code, vd.EXIT_FINDINGS)
        self.assert_rejected(output, "assets/broken.svg")

    def test_rejection_applies_to_every_check_selection(self) -> None:
        target, _ = self.external_target()
        self.link("notes.md", target)
        for check in vd.ALL_CHECKS:
            code, output = self.run_main("--check", check)
            self.assertEqual(code, vd.EXIT_FINDINGS, check)
            self.assert_rejected(output, "notes.md")

    def test_worktree_symlink_replacing_tracked_regular_file(self) -> None:
        target, token = self.external_target()
        subprocess.run(["git", "-C", str(self.repo.root), "add", "-A"], check=True)
        readme = self.repo.root / "README.md"
        readme.unlink()
        os.symlink(target, readme)
        code, output = self.run_main(stage=False)
        self.assertEqual(code, vd.EXIT_FINDINGS)
        self.assertIn("README.md: [files] tracked path is a symbolic link in the working tree", output)
        self.assertNotIn(token, output)
        self.assertNotIn(str(self.outside_path), output)

    def test_reader_refuses_symlinks(self) -> None:
        target, _ = self.external_target()
        self.link("direct.md", target)
        with self.assertRaises(OSError):
            vd.read_tracked_bytes(self.repo.root, "direct.md")


VALID_FLOWCHART = 'flowchart TD\n    A["Inicio"] --> B["Fin"]\n'
VALID_SEQUENCE = (
    "sequenceDiagram\n"
    "    participant A as Usuario\n"
    "    participant B as Sistema\n"
    "    A->>B: Solicitud\n"
    "    B-->>A: Respuesta\n"
)
VALID_ER = "erDiagram\n    USERS ||--o{ MOVEMENTS : crea\n    USERS {\n        integer id PK\n    }\n"
MERMAID_READY = bool(shutil.which("node")) and (
    REPO_ROOT / "tools" / "mermaid-check" / "node_modules" / "mermaid"
).exists()
MERMAID_INTEGRATION_REQUIRED = os.environ.get("MERMAID_INTEGRATION") == "1"


def mermaid_fence(content: str, info: str = "mermaid") -> str:
    return f"```{info}\n{content}```\n"


class MermaidExtractionTests(FixtureTestCase):
    def document(self, path: str, text: str) -> vd.MarkdownDocument:
        self.repo.write(path, text)
        return vd.parse_markdown(path, text, vd.make_markdown_parser())

    def test_extracts_fenced_mermaid_diagrams(self) -> None:
        document = self.document(
            "README.md",
            "# T\n\n" + mermaid_fence(VALID_FLOWCHART) + "\n" + mermaid_fence(VALID_SEQUENCE, "Mermaid"),
        )
        diagrams = mermaid_check.extract_diagrams(document)
        self.assertEqual([item.content.strip().splitlines()[0] for item in diagrams], ["flowchart TD", "sequenceDiagram"])
        self.assertEqual([item.fence_line for item in diagrams], [3, 8])
        self.assertEqual([item.content_line for item in diagrams], [4, 9])

    def test_info_string_accepts_extra_text_and_ignores_case(self) -> None:
        self.assertTrue(mermaid_check.is_mermaid_fence("mermaid extra"))
        self.assertTrue(mermaid_check.is_mermaid_fence("MERMAID"))
        self.assertFalse(mermaid_check.is_mermaid_fence("sql"))
        self.assertFalse(mermaid_check.is_mermaid_fence("notmermaid"))

    def test_ignores_inline_indented_and_other_language_blocks(self) -> None:
        text = (
            "Mermaid is mentioned in prose.\n\n"
            "`mermaid`\n\n"
            "    flowchart TD\n"
            "    A --> B\n\n"
            "```sql\nSELECT 1;\n```\n\n"
            "```javascript\nconsole.log('mermaid')\n```\n\n"
            "```text\n```mermaid\nflowchart TD\n```\n```\n"
        )
        diagrams = mermaid_check.extract_diagrams(self.document("notes.md", text))
        self.assertEqual(diagrams, [])

    def test_markdown_without_diagrams_passes_without_node(self) -> None:
        self.repo.write("README.md", "# T\n\nNo diagrams here.\n")
        with mock.patch.object(mermaid_check, "invoke_checker", side_effect=AssertionError("node should not run")):
            result = vd.check_mermaid(self.repo.root, ["README.md"])
        self.assertEqual(result.findings, [])
        self.assertIn("0 Mermaid diagrams", result.details)


class MermaidProtocolTests(unittest.TestCase):
    def test_rejects_invalid_json(self) -> None:
        with self.assertRaises(vd.SetupError):
            mermaid_check.parse_checker_response(b"not-json", [1])

    def test_rejects_incomplete_results(self) -> None:
        payload = json.dumps({"results": [{"id": 1, "ok": True}]}).encode()
        with self.assertRaises(vd.SetupError):
            mermaid_check.parse_checker_response(payload, [1, 2])

    def test_rejects_duplicate_identifiers(self) -> None:
        payload = json.dumps({"results": [{"id": 1, "ok": True}, {"id": 1, "ok": True}]}).encode()
        with self.assertRaises(vd.SetupError):
            mermaid_check.parse_checker_response(payload, [1])

    def test_rejects_unknown_identifiers(self) -> None:
        payload = json.dumps({"results": [{"id": 9, "ok": True}]}).encode()
        with self.assertRaises(vd.SetupError):
            mermaid_check.parse_checker_response(payload, [1])

    def test_rejects_partial_success_shape(self) -> None:
        payload = json.dumps({"results": [{"id": 1, "ok": True, "diagram": "secret"}]}).encode()
        with self.assertRaises(vd.SetupError):
            mermaid_check.parse_checker_response(payload, [1])

    def assert_invalid_protocol(self, payload: object, expected_ids: list[int] | None = None) -> None:
        raw = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
        with self.assertRaises(vd.SetupError) as raised:
            mermaid_check.parse_checker_response(raw, expected_ids or [1])
        message = str(raised.exception)
        self.assertNotIn("SYNTAX", message)
        self.assertNotIn("secret", message)
        self.assertNotRegex(message, r"[\{\[]")

    def test_rejects_error_kind_list(self) -> None:
        self.assert_invalid_protocol({"results": [{"id": 1, "ok": False, "error_kind": ["SYNTAX"]}]})

    def test_rejects_error_kind_object(self) -> None:
        self.assert_invalid_protocol({"results": [{"id": 1, "ok": False, "error_kind": {"code": "SYNTAX"}}]})

    def test_rejects_error_kind_null(self) -> None:
        self.assert_invalid_protocol({"results": [{"id": 1, "ok": False, "error_kind": None}]})

    def test_rejects_error_kind_boolean(self) -> None:
        self.assert_invalid_protocol({"results": [{"id": 1, "ok": False, "error_kind": True}]})

    def test_rejects_error_kind_number(self) -> None:
        self.assert_invalid_protocol({"results": [{"id": 1, "ok": False, "error_kind": 7}]})

    def test_rejects_boolean_identifiers(self) -> None:
        self.assert_invalid_protocol({"results": [{"id": True, "ok": True}]})

    def test_rejects_unexpected_properties(self) -> None:
        self.assert_invalid_protocol({"results": [{"id": 1, "ok": False, "error_kind": "SYNTAX", "detail": "secret"}]})

    def test_rejects_incomplete_json_bytes(self) -> None:
        self.assert_invalid_protocol(b'{"results":[{"id":1,"ok":')

    def test_rejects_incorrect_result_types(self) -> None:
        self.assert_invalid_protocol({"results": [{"id": "1", "ok": True}]})
        self.assert_invalid_protocol({"results": "nope"})
        self.assert_invalid_protocol({"results": [{"id": 1, "ok": "yes"}]})


class MermaidCheckTests(FixtureTestCase):
    def write_diagram(self, content: str, path: str = "README.md", info: str = "mermaid") -> None:
        self.repo.write(path, "# T\n\n" + mermaid_fence(content, info))

    def test_valid_diagrams_use_checker_results(self) -> None:
        self.write_diagram(VALID_FLOWCHART)
        response = json.dumps({"results": [{"id": 1, "ok": True}]}).encode()
        with mock.patch.object(mermaid_check, "invoke_checker", return_value=response) as checker:
            result = vd.check_mermaid(self.repo.root, ["README.md"])
        self.assertEqual(result.findings, [])
        sent = checker.call_args.args[0]
        self.assertEqual(sent, [{"id": 1, "diagram": VALID_FLOWCHART}])
        self.assertNotIn("README.md", json.dumps(sent))

    def test_syntax_error_maps_to_document_line_and_column(self) -> None:
        self.write_diagram("flowchart TD\n    A -->\n")
        response = json.dumps(
            {"results": [{"id": 1, "ok": False, "error_kind": "SYNTAX", "line": 2, "column": 10}]}
        ).encode()
        with mock.patch.object(mermaid_check, "invoke_checker", return_value=response):
            result = vd.check_mermaid(self.repo.root, ["README.md"])
        self.assertEqual(len(result.findings), 1)
        finding = result.findings[0]
        self.assertEqual(finding.line, 5)
        self.assertIn("invalid Mermaid syntax at column 10", finding.message)
        self.assertNotIn("A -->", finding.format())

    def test_empty_diagram_is_a_content_error(self) -> None:
        self.write_diagram("\n")
        with mock.patch.object(mermaid_check, "invoke_checker", side_effect=AssertionError("empty diagrams stay local")):
            result = vd.check_mermaid(self.repo.root, ["README.md"])
        self.assertEqual(result.findings[0].message, "empty Mermaid diagram")
        self.assertEqual(result.findings[0].line, 3)

    def test_accented_content_is_preserved_for_the_checker(self) -> None:
        content = 'flowchart TD\n    A["Visión"] --> B["Año"]\n'
        self.write_diagram(content)
        response = json.dumps({"results": [{"id": 1, "ok": True}]}).encode()
        with mock.patch.object(mermaid_check, "invoke_checker", return_value=response) as checker:
            result = vd.check_mermaid(self.repo.root, ["README.md"])
        self.assertEqual(result.findings, [])
        self.assertEqual(checker.call_args.args[0][0]["diagram"], content)

    def test_multiple_diagrams_are_sent_together(self) -> None:
        self.repo.write("README.md", mermaid_fence(VALID_FLOWCHART) + "\n" + mermaid_fence(VALID_ER))
        response = json.dumps({"results": [{"id": 1, "ok": True}, {"id": 2, "ok": True}]}).encode()
        with mock.patch.object(mermaid_check, "invoke_checker", return_value=response) as checker:
            result = vd.check_mermaid(self.repo.root, ["README.md"])
        self.assertEqual(result.findings, [])
        self.assertEqual(len(checker.call_args.args[0]), 2)

    def test_sensitive_diagram_text_is_not_published(self) -> None:
        token = fake_github_token()
        self.write_diagram(f"flowchart TD\n    A[{token}] -->\n")
        response = json.dumps(
            {"results": [{"id": 1, "ok": False, "error_kind": "SYNTAX", "line": 2, "column": 6}]}
        ).encode()
        with mock.patch.object(mermaid_check, "invoke_checker", return_value=response):
            result = vd.check_mermaid(self.repo.root, ["README.md"])
        rendered = "\n".join(item.format() + item.annotation() for item in result.findings)
        self.assertNotIn(token, rendered)
        self.assertIn("invalid Mermaid syntax", rendered)

    def test_missing_node_is_an_infrastructure_error(self) -> None:
        self.write_diagram(VALID_FLOWCHART)
        with mock.patch.object(mermaid_check.shutil, "which", return_value=None):
            with self.assertRaises(vd.SetupError) as raised:
                vd.check_mermaid(self.repo.root, ["README.md"])
        self.assertIn("Node.js executable not found", str(raised.exception))

    def test_missing_dependencies_are_an_infrastructure_error(self) -> None:
        self.write_diagram(VALID_FLOWCHART)
        with mock.patch.object(mermaid_check.shutil, "which", return_value="/usr/bin/node"):
            with mock.patch.object(mermaid_check.Path, "is_file", return_value=True):
                with mock.patch.object(mermaid_check.Path, "exists", return_value=False):
                    with self.assertRaises(vd.SetupError) as raised:
                        vd.check_mermaid(self.repo.root, ["README.md"])
        self.assertIn("dependencies are not installed", str(raised.exception))

    def test_timeout_is_an_infrastructure_error(self) -> None:
        self.write_diagram(VALID_FLOWCHART)
        with mock.patch.object(mermaid_check.shutil, "which", return_value="/usr/bin/node"):
            with mock.patch.object(mermaid_check, "CHECKER_PATH", REPO_ROOT / "tools" / "mermaid-check" / "check.mjs"):
                with mock.patch.object(
                    mermaid_check.subprocess,
                    "run",
                    side_effect=subprocess.TimeoutExpired(cmd=["node"], timeout=1),
                ):
                    with mock.patch.object(Path, "exists", return_value=True):
                        with self.assertRaises(vd.SetupError) as raised:
                            mermaid_check.invoke_checker([{"id": 1, "diagram": VALID_FLOWCHART}])
        self.assertIn("timed out", str(raised.exception))


@unittest.skipUnless(GIT_AVAILABLE, "git required")
class MermaidCliTests(GitRepoTestCase):
    def test_default_command_keeps_existing_checks(self) -> None:
        self.git_repo()
        with mock.patch.object(vd, "check_mermaid", side_effect=AssertionError("default run must stay Node-free")):
            code, output = self.run_main()
        self.assertEqual(code, vd.EXIT_OK, output)
        self.assertNotIn("mermaid", output)
        self.assertEqual(vd.ALL_CHECKS, ("links", "svg", "csv", "privacy"))

    def test_mermaid_check_reports_syntax_errors(self) -> None:
        self.git_repo()
        self.repo.write("README.md", "# Demo\n\n" + mermaid_fence("flowchart TD\n    A -->\n"))
        response = json.dumps(
            {"results": [{"id": 1, "ok": False, "error_kind": "SYNTAX", "line": 2, "column": 10}]}
        ).encode()
        with mock.patch.object(mermaid_check, "invoke_checker", return_value=response):
            code, output = self.run_main("--check", "mermaid")
        self.assertEqual(code, vd.EXIT_FINDINGS)
        self.assertIn("README.md:5: [mermaid] invalid Mermaid syntax at column 10", output)
        self.assertNotIn("A -->", output)

    def test_mermaid_annotations_are_emitted_in_github_actions(self) -> None:
        self.git_repo()
        token = fake_github_token()
        self.repo.write("README.md", "# Demo\n\n" + mermaid_fence(f"flowchart TD\n    A[{token}] -->\n"))
        response = json.dumps(
            {"results": [{"id": 1, "ok": False, "error_kind": "SYNTAX", "line": 2, "column": 6}]}
        ).encode()
        with mock.patch.object(mermaid_check, "invoke_checker", return_value=response):
            code, output = self.run_main("--check", "mermaid", github_actions=True)
        self.assertEqual(code, vd.EXIT_FINDINGS)
        self.assertNotIn(token, output)
        self.assertTrue(any(line.startswith("::error file=README.md,line=5,title=mermaid::") for line in output.splitlines()))

    def test_missing_node_exits_two(self) -> None:
        self.git_repo()
        self.repo.write("README.md", "# Demo\n\n" + mermaid_fence(VALID_FLOWCHART))
        with mock.patch.object(mermaid_check.shutil, "which", return_value=None):
            code, output = self.run_main("--check", "mermaid")
        self.assertEqual(code, vd.EXIT_SETUP_ERROR)
        self.assertIn("Node.js executable not found", output)


@unittest.skipUnless(MERMAID_READY or MERMAID_INTEGRATION_REQUIRED, "Node.js and Mermaid checker dependencies required")
class MermaidIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        if MERMAID_INTEGRATION_REQUIRED and not MERMAID_READY:
            raise AssertionError("Node.js and Mermaid checker dependencies are required")

    def test_readme_diagrams_parse(self) -> None:
        inventory = vd.list_tracked_files(REPO_ROOT)
        result = vd.check_mermaid(REPO_ROOT, inventory.files)
        self.assertEqual(result.findings, [], [item.format() for item in result.findings])
        diagrams = []
        parser = vd.make_markdown_parser()
        markdown_files = vd.files_with_suffix(inventory.files, vd.MARKDOWN_SUFFIXES)
        for path in markdown_files:
            document = vd.parse_markdown(path, vd.read_text(REPO_ROOT, path), parser)
            diagrams.extend(mermaid_check.extract_diagrams(document, start_id=len(diagrams) + 1))
        self.assertTrue(diagrams, "expected real Mermaid diagrams in tracked Markdown")
        kinds = {item.content.strip().splitlines()[0].split()[0] for item in diagrams if item.content.strip()}
        self.assertTrue({"flowchart", "sequenceDiagram", "erDiagram"} <= kinds)
        self.assertEqual(result.files_checked, len(markdown_files))
        self.assertIn(f"{len(diagrams)} Mermaid diagrams", result.details)
        self.assertIn(f"{len(markdown_files)} Markdown files", result.details)

    def test_invalid_copied_diagram_exits_one(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            subprocess.run(["git", "init", "-q", str(root)], check=True)
            (root / "README.md").write_text("# Demo\n\n" + mermaid_fence("flowchart TD\n    A -->\n"), encoding="utf-8")
            subprocess.run(["git", "-C", str(root), "add", "-A"], check=True)
            out, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = vd.main(["--root", str(root), "--check", "mermaid"])
            output = out.getvalue() + err.getvalue()
        self.assertEqual(code, vd.EXIT_FINDINGS, output)
        self.assertIn("[mermaid] invalid Mermaid syntax", output)
        self.assertNotIn("A -->", output)

    def test_additional_valid_diagram_does_not_fail_the_suite(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            subprocess.run(["git", "init", "-q", str(root)], check=True)
            content = (
                mermaid_fence(VALID_FLOWCHART)
                + mermaid_fence(VALID_SEQUENCE)
                + mermaid_fence(VALID_ER)
                + mermaid_fence('flowchart TD\n    Extra["Nuevo"] --> Done["Listo"]\n')
            )
            (root / "README.md").write_text("# Demo\n\n" + content, encoding="utf-8")
            subprocess.run(["git", "-C", str(root), "add", "-A"], check=True)
            inventory = vd.list_tracked_files(root)
            result = vd.check_mermaid(root, inventory.files)
        self.assertEqual(result.findings, [], [item.format() for item in result.findings])
        self.assertIn("4 Mermaid diagrams", result.details)


def git_only_path(directory: Path) -> str:
    git = shutil.which("git")
    if git is None:
        raise unittest.SkipTest("git required")
    bindir = directory / "bin"
    bindir.mkdir()
    os.symlink(git, bindir / "git")
    return str(bindir)


def run_validator_cli(
    *args: str,
    root: Path | None = None,
    script: Path | None = None,
    env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    command = [sys.executable, str(script or (REPO_ROOT / "scripts" / "validate_docs.py"))]
    if root is not None:
        command.extend(["--root", str(root)])
    command.extend(args)
    return subprocess.run(command, capture_output=True, text=True, env=env, check=False)


def assert_safe_cli_output(test: unittest.TestCase, completed: subprocess.CompletedProcess[str], *forbidden: str) -> str:
    output = completed.stdout + completed.stderr
    test.assertNotIn("Traceback", output)
    test.assertNotIn(str(REPO_ROOT), output)
    for value in forbidden:
        test.assertNotIn(value, output)
    return output


@unittest.skipUnless(GIT_AVAILABLE, "git required")
class MermaidSubprocessCliTests(unittest.TestCase):
    def fixture_repo(self, content: str) -> tempfile.TemporaryDirectory[str]:
        tmp = tempfile.TemporaryDirectory()
        root = Path(tmp.name)
        subprocess.run(["git", "init", "-q", str(root)], check=True)
        (root / "README.md").write_text(content, encoding="utf-8")
        subprocess.run(["git", "-C", str(root), "add", "-A"], check=True)
        return tmp

    def test_default_cli_succeeds_without_node(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env = os.environ.copy()
            env["PATH"] = git_only_path(Path(tmp))
            env.pop("GITHUB_ACTIONS", None)
            completed = run_validator_cli(env=env)
        output = assert_safe_cli_output(self, completed)
        self.assertEqual(completed.returncode, vd.EXIT_OK, output)
        self.assertIn("Result: PASS", output)
        self.assertNotIn("mermaid", output)

    def test_missing_node_cli_exits_two_without_traceback(self) -> None:
        with self.fixture_repo("# Demo\n\n" + mermaid_fence(VALID_FLOWCHART)) as tmp:
            with tempfile.TemporaryDirectory() as bindir:
                env = os.environ.copy()
                env["PATH"] = git_only_path(Path(bindir))
                completed = run_validator_cli("--check", "mermaid", root=Path(tmp), env=env)
        output = assert_safe_cli_output(self, completed, tmp)
        self.assertEqual(completed.returncode, vd.EXIT_SETUP_ERROR, output)
        self.assertIn("Node.js executable not found", completed.stderr)
        self.assertEqual(completed.stdout, "")

    def test_missing_dependencies_cli_exits_two_without_traceback(self) -> None:
        node = shutil.which("node")
        if node is None:
            self.skipTest("Node.js required to exercise missing Mermaid dependencies")
        installed = REPO_ROOT / "tools" / "mermaid-check" / "node_modules" / "mermaid"
        installed_before = installed.exists()
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            scripts = base / "scripts"
            checker = base / "tools" / "mermaid-check"
            scripts.mkdir(parents=True)
            checker.mkdir(parents=True)
            for name in ("validate_docs.py", "mermaid_check.py", "validator_errors.py"):
                source = REPO_ROOT / "scripts" / name
                if source.exists():
                    shutil.copy(source, scripts / name)
            shutil.copy(REPO_ROOT / "tools" / "mermaid-check" / "check.mjs", checker / "check.mjs")
            repo = base / "repo"
            repo.mkdir()
            subprocess.run(["git", "init", "-q", str(repo)], check=True)
            (repo / "README.md").write_text("# Demo\n\n" + mermaid_fence(VALID_FLOWCHART), encoding="utf-8")
            subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True)
            env = os.environ.copy()
            env["PATH"] = str(Path(node).resolve().parent) + os.pathsep + env.get("PATH", "")
            completed = run_validator_cli(
                "--check",
                "mermaid",
                root=repo,
                script=scripts / "validate_docs.py",
                env=env,
            )
        output = assert_safe_cli_output(self, completed, tmp, VALID_FLOWCHART.strip())
        self.assertEqual(completed.returncode, vd.EXIT_SETUP_ERROR, output)
        self.assertIn("dependencies are not installed", completed.stderr)
        self.assertEqual(installed.exists(), installed_before)


@unittest.skipUnless(GIT_AVAILABLE, "git required")
@unittest.skipUnless(MERMAID_READY or MERMAID_INTEGRATION_REQUIRED, "Node.js and Mermaid checker dependencies required")
class MermaidSubprocessIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        if MERMAID_INTEGRATION_REQUIRED and not MERMAID_READY:
            raise AssertionError("Node.js and Mermaid checker dependencies are required")

    def fixture_repo(self, content: str) -> tempfile.TemporaryDirectory[str]:
        tmp = tempfile.TemporaryDirectory()
        root = Path(tmp.name)
        subprocess.run(["git", "init", "-q", str(root)], check=True)
        (root / "README.md").write_text(content, encoding="utf-8")
        subprocess.run(["git", "-C", str(root), "add", "-A"], check=True)
        return tmp

    def test_valid_diagram_cli_exits_zero(self) -> None:
        with self.fixture_repo("# Demo\n\n" + mermaid_fence(VALID_FLOWCHART)) as tmp:
            completed = run_validator_cli("--check", "mermaid", root=Path(tmp))
        output = assert_safe_cli_output(self, completed, tmp)
        self.assertEqual(completed.returncode, vd.EXIT_OK, output)
        self.assertIn("1 Mermaid diagrams", output)

    def test_invalid_diagram_cli_exits_one(self) -> None:
        with self.fixture_repo("# Demo\n\n" + mermaid_fence("flowchart TD\n    A -->\n")) as tmp:
            completed = run_validator_cli("--check", "mermaid", root=Path(tmp))
        output = assert_safe_cli_output(self, completed, tmp, "A -->")
        self.assertEqual(completed.returncode, vd.EXIT_FINDINGS, output)
        self.assertIn("[mermaid] invalid Mermaid syntax", output)

    def test_github_actions_cli_annotations_stay_safe(self) -> None:
        token = fake_github_token()
        with self.fixture_repo("# Demo\n\n" + mermaid_fence(f"flowchart TD\n    A[{token}] -->\n")) as tmp:
            env = os.environ.copy()
            env["GITHUB_ACTIONS"] = "true"
            completed = run_validator_cli("--check", "mermaid", root=Path(tmp), env=env)
        output = assert_safe_cli_output(self, completed, tmp, token, "A[")
        self.assertEqual(completed.returncode, vd.EXIT_FINDINGS, output)
        self.assertTrue(any(line.startswith("::error file=README.md,") and "title=mermaid::" in line for line in output.splitlines()))


if __name__ == "__main__":
    unittest.main()
