import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { test } from "node:test";
import { fileURLToPath } from "node:url";
import { parseRequest, validateDiagrams } from "./check.mjs";

const CHECKER = fileURLToPath(new URL("./check.mjs", import.meta.url));

const FLOWCHART = `flowchart TD
    A["Inicio"] --> B["Fin"]`;
const SEQUENCE = `sequenceDiagram
    participant A as Usuario
    participant B as Sistema
    A->>B: Solicitud
    B-->>A: Respuesta`;
const ER = `erDiagram
    USERS ||--o{ MOVEMENTS : crea
    USERS {
        integer id PK
    }`;

function runChecker(input, { env } = {}) {
  return new Promise((resolve, reject) => {
    const child = spawn(process.execPath, [CHECKER], {
      stdio: ["pipe", "pipe", "pipe"],
      env: env ?? process.env,
    });
    let stdout = "";
    let stderr = "";
    child.stdout.setEncoding("utf8");
    child.stderr.setEncoding("utf8");
    child.stdout.on("data", (chunk) => {
      stdout += chunk;
    });
    child.stderr.on("data", (chunk) => {
      stderr += chunk;
    });
    child.on("error", reject);
    child.on("close", (code) => {
      resolve({ code, stdout, stderr });
    });
    child.stdin.end(input);
  });
}

test("accepts a valid flowchart", async () => {
  const payload = await validateDiagrams([{ id: 1, diagram: FLOWCHART }]);
  assert.deepEqual(payload, { results: [{ id: 1, ok: true }] });
});

test("accepts a valid sequence diagram", async () => {
  const payload = await validateDiagrams([{ id: 1, diagram: SEQUENCE }]);
  assert.equal(payload.results[0].ok, true);
});

test("accepts a valid ER diagram", async () => {
  const payload = await validateDiagrams([{ id: 1, diagram: ER }]);
  assert.equal(payload.results[0].ok, true);
});

test("reports invalid syntax with line and column", async () => {
  const payload = await validateDiagrams([{ id: 1, diagram: "flowchart TD\n    A -->" }]);
  const result = payload.results[0];
  assert.equal(result.ok, false);
  assert.equal(result.error_kind, "SYNTAX");
  assert.equal(result.line, 2);
  assert.equal(typeof result.column, "number");
  assert.equal(JSON.stringify(result).includes("A -->"), false);
});

test("rejects an empty diagram", async () => {
  const payload = await validateDiagrams([{ id: 1, diagram: "   \n" }]);
  assert.deepEqual(payload.results[0], { id: 1, ok: false, error_kind: "EMPTY" });
});

test("rejects an unsupported diagram type", async () => {
  const payload = await validateDiagrams([{ id: 1, diagram: "notADiagram\nvalue" }]);
  assert.equal(payload.results[0].ok, false);
  assert.equal(payload.results[0].error_kind, "UNSUPPORTED");
});

test("validates several diagrams in one request", async () => {
  const payload = await validateDiagrams([
    { id: 1, diagram: FLOWCHART },
    { id: 2, diagram: SEQUENCE },
    { id: 3, diagram: "flowchart TD\n    A -->" },
  ]);
  assert.deepEqual(
    payload.results.map((item) => [item.id, item.ok]),
    [
      [1, true],
      [2, true],
      [3, false],
    ],
  );
});

test("preserves accented UTF-8 labels", async () => {
  const payload = await validateDiagrams([
    { id: 1, diagram: 'flowchart TD\n    A["Visión"] --> B["Año"]' },
  ]);
  assert.equal(payload.results[0].ok, true);
});

test("rejects malformed JSON without echoing input", async () => {
  const secret = "flowchart TD\n    LEAKME --> B";
  const outcome = await runChecker(`{"diagrams":[${secret}`);
  assert.equal(outcome.code, 2);
  assert.equal(outcome.stdout, "");
  assert.equal(outcome.stderr.includes("LEAKME"), false);
  assert.match(outcome.stderr, /not valid JSON/);
});

test("rejects duplicate identifiers", async () => {
  const outcome = await runChecker(
    JSON.stringify({
      diagrams: [
        { id: 1, diagram: FLOWCHART },
        { id: 1, diagram: SEQUENCE },
      ],
    }),
  );
  assert.equal(outcome.code, 2);
  assert.equal(outcome.stdout, "");
  assert.match(outcome.stderr, /duplicate/);
});

test("CLI writes only JSON results to stdout", async () => {
  const outcome = await runChecker(
    JSON.stringify({ diagrams: [{ id: 7, diagram: FLOWCHART }] }),
  );
  assert.equal(outcome.code, 0);
  assert.equal(outcome.stderr, "");
  assert.deepEqual(JSON.parse(outcome.stdout), { results: [{ id: 7, ok: true }] });
});

test("parseRequest rejects unknown shapes", () => {
  assert.throws(() => parseRequest("[]"), /diagrams array/);
  assert.throws(() => parseRequest('{"diagrams":[{"id":0,"diagram":"x"}]}'), /positive integer/);
});
