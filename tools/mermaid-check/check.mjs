#!/usr/bin/env node
/**
 * Validate Mermaid diagram syntax from a JSON payload on stdin.
 *
 * stdout is reserved for the JSON protocol. Diagram source, parser messages
 * and stack traces are never written to stdout or stderr.
 */

import { pathToFileURL } from "node:url";

export const LIMITS = Object.freeze({
  maxInputBytes: 1_500_000,
  maxDiagrams: 100,
  maxDiagramChars: 100_000,
});

const ALLOWED_ERROR_KINDS = new Set(["EMPTY", "SYNTAX", "UNSUPPORTED", "PARSE"]);

class ProtocolError extends Error {
  constructor(message) {
    super(message);
    this.name = "ProtocolError";
  }
}

function isPlainObject(value) {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}

function isPositiveInt(value) {
  return Number.isInteger(value) && value >= 1;
}

export function parseRequest(text) {
  let payload;
  try {
    payload = JSON.parse(text);
  } catch {
    throw new ProtocolError("request is not valid JSON");
  }
  if (!isPlainObject(payload) || !Array.isArray(payload.diagrams)) {
    throw new ProtocolError("request must contain a diagrams array");
  }
  if (payload.diagrams.length > LIMITS.maxDiagrams) {
    throw new ProtocolError("request exceeds the diagram limit");
  }

  const seen = new Set();
  const diagrams = [];
  for (const item of payload.diagrams) {
    if (!isPlainObject(item) || !isPositiveInt(item.id) || typeof item.diagram !== "string") {
      throw new ProtocolError("each diagram must have a positive integer id and a string body");
    }
    if (seen.has(item.id)) {
      throw new ProtocolError("request contains duplicate diagram identifiers");
    }
    if (item.diagram.length > LIMITS.maxDiagramChars) {
      throw new ProtocolError("a diagram exceeds the size limit");
    }
    seen.add(item.id);
    diagrams.push({ id: item.id, diagram: item.diagram });
  }
  return diagrams;
}

function positionFields(error) {
  const fields = {};
  if (isPositiveInt(error?.line)) {
    fields.line = error.line;
  }
  if (isPositiveInt(error?.column)) {
    fields.column = error.column;
  }
  return fields;
}

function classifyParseError(error) {
  if (error?.code === "SYNTAX") {
    return "SYNTAX";
  }
  if (error?.code === "UNSUPPORTED_DIAGRAM") {
    return "UNSUPPORTED";
  }
  return "PARSE";
}

function failure(id, errorKind, error) {
  const result = { id, ok: false, error_kind: errorKind };
  if (ALLOWED_ERROR_KINDS.has(errorKind) && error) {
    Object.assign(result, positionFields(error));
  }
  return result;
}

async function loadMermaid() {
  try {
    const module = await import("mermaid");
    const mermaid = module.default;
    if (!mermaid || typeof mermaid.parse !== "function" || typeof mermaid.initialize !== "function") {
      throw new Error("unavailable");
    }
    mermaid.initialize({
      startOnLoad: false,
      securityLevel: "strict",
    });
    return mermaid;
  } catch {
    throw new ProtocolError("mermaid dependency is not available");
  }
}

export async function validateDiagrams(diagrams) {
  const mermaid = await loadMermaid();
  const results = [];
  for (const item of diagrams) {
    if (item.diagram.trim() === "") {
      results.push({ id: item.id, ok: false, error_kind: "EMPTY" });
      continue;
    }
    try {
      const parsed = await mermaid.parse(item.diagram);
      if (!parsed || typeof parsed !== "object") {
        results.push({ id: item.id, ok: false, error_kind: "PARSE" });
        continue;
      }
      results.push({ id: item.id, ok: true });
    } catch (error) {
      results.push(failure(item.id, classifyParseError(error), error));
    }
  }
  return { results };
}

async function readStdin(limit) {
  const chunks = [];
  let size = 0;
  for await (const chunk of process.stdin) {
    size += chunk.length;
    if (size > limit) {
      throw new ProtocolError("input exceeds size limit");
    }
    chunks.push(chunk);
  }
  return Buffer.concat(chunks).toString("utf8");
}

function silenceConsole() {
  const noop = () => {};
  console.log = noop;
  console.info = noop;
  console.debug = noop;
  console.warn = noop;
  console.error = noop;
}

export async function runChecker() {
  silenceConsole();
  const text = await readStdin(LIMITS.maxInputBytes);
  const diagrams = parseRequest(text);
  return validateDiagrams(diagrams);
}

async function main() {
  try {
    const payload = await runChecker();
    process.stdout.write(`${JSON.stringify(payload)}\n`);
  } catch (error) {
    const message = error instanceof ProtocolError ? error.message : "mermaid checker failed";
    process.stderr.write(`${message}\n`);
    process.exitCode = 2;
  }
}

const invokedDirectly =
  process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href;

if (invokedDirectly) {
  await main();
}
