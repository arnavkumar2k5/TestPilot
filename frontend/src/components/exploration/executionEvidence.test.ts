import assert from "node:assert/strict";
import fs from "node:fs";
import * as nodeModule from "node:module";
import path from "node:path";
import test from "node:test";
import { fileURLToPath, pathToFileURL } from "node:url";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import ts from "typescript";

import type {
  EvidenceMetadataItem,
  ExecutionSummary,
  TestExecutionResult,
} from "@/lib/types/testpilot";

const FRONTEND_SRC_DIR = path.resolve(process.cwd(), "src");

type ResolveResult = { url: string; shortCircuit?: boolean };
type NextResolve = (specifier: string, context: unknown) => ResolveResult;
type LoadResult = {
  format: string;
  source?: string;
  shortCircuit?: boolean;
};
type NextLoad = (url: string, context: unknown) => LoadResult;
type RegisterHooksFn = (hooks: {
  resolve: (specifier: string, context: unknown, nextResolve: NextResolve) => ResolveResult;
  load?: (url: string, context: unknown, nextLoad: NextLoad) => LoadResult;
}) => void;

const registerHooks = (nodeModule as unknown as { registerHooks?: RegisterHooksFn })
  .registerHooks;
if (typeof registerHooks === "function") {
  registerHooks({
    resolve(specifier: string, context: unknown, nextResolve: NextResolve): ResolveResult {
      if (specifier.startsWith("@/")) {
        const base = path.join(FRONTEND_SRC_DIR, specifier.slice(2));
        for (const ext of [".ts", ".tsx", `${path.sep}index.ts`]) {
          const candidate = `${base}${ext}`;
          if (fs.existsSync(candidate)) {
            return nextResolve(pathToFileURL(candidate).href, context);
          }
        }
      }
      return nextResolve(specifier, context);
    },
    load(url: string, context: unknown, nextLoad: NextLoad): LoadResult {
      if (url.startsWith("file:") && url.endsWith(".tsx")) {
        const filePath = fileURLToPath(url);
        const sourceText = fs.readFileSync(filePath, "utf8");
        const transpiled = ts.transpileModule(sourceText, {
          fileName: filePath,
          compilerOptions: {
            target: ts.ScriptTarget.ES2022,
            module: ts.ModuleKind.ESNext,
            jsx: ts.JsxEmit.ReactJSX,
            esModuleInterop: true,
          },
        });
        return {
          format: "module",
          source: transpiled.outputText,
          shortCircuit: true,
        };
      }
      return nextLoad(url, context);
    },
  });
}

const {
  buildScreenshotAltText,
  isEvidenceDisplayedInTestResults,
  resolveEvidenceScreenshotUrl,
  resolveImagePreviewLoadState,
  resolveTestScreenshotState,
  shouldFetchExecutionEvidenceForScreenshots,
} = await import("@/components/exploration/executionEvidence");
const { FailureScreenshotPreview } = await import(
  "@/components/exploration/FailureScreenshotPreview"
);
const { ExplorationExecutionResults } = await import(
  "@/components/exploration/ExplorationExecutionResults"
);

const EVIDENCE_1 = "11111111-1111-4111-8111-111111111111";
const EVIDENCE_2 = "22222222-2222-4222-8222-222222222222";
const EVIDENCE_3 = "33333333-3333-4333-8333-333333333333";

const SECRET_DISK_PATH_WIN =
  "C:\\Users\\secret_operator\\backend\\data\\executions\\exp_1\\exec_1\\tc_001.png";
const SECRET_DISK_PATH_POSIX =
  "/var/lib/testpilot/executions/exp_1/exec_1/tc_002.png";

function makeTestResult(
  overrides: Partial<TestExecutionResult> = {},
): TestExecutionResult {
  return {
    test_id: "tc_001",
    title: "Login form rejects blank password",
    page_url: "https://example.com/login",
    execution_readiness: "deterministic_executable",
    executed: true,
    attempted: true,
    completed: true,
    status: "failed",
    verification_status: "failed",
    duration_ms: 510,
    step_results: [],
    executed_assertions: ["Password validation error is visible"],
    skipped_or_unsupported_assertions: [],
    actual_summary: "Error banner did not render",
    expected_summary: "Error banner is visible",
    screenshot_path: SECRET_DISK_PATH_WIN,
    screenshot_error: null,
    error_details: "Assertion failed waiting for alert",
    failure_origin: "website_failure",
    failure_classification: "website_failure",
    ...overrides,
  };
}

function makeSummary(
  results: TestExecutionResult[],
  overrides: Partial<ExecutionSummary> = {},
): ExecutionSummary {
  return {
    execution_id: "exec_99887766",
    exploration_id: "exp_99887766",
    url: "https://example.com/",
    requested_test_ids: results.map((r) => r.test_id),
    total_requested: Math.max(1, results.length),
    attempted_count: results.length,
    completed_count: results.length,
    executed_count: results.length,
    passed_count: results.filter((r) => r.status === "passed").length,
    failed_count: results.filter((r) => r.status === "failed").length,
    assertion_failure_count: results.filter((r) => r.status === "failed").length,
    blocked_count: 0,
    automation_error_count: 0,
    executed_assertions_count: results.length,
    skipped_or_unsupported_assertions_count: 0,
    event_loop_class: null,
    total_duration_ms: 950,
    results,
    ...overrides,
  };
}

function makeEvidence(
  overrides: Partial<EvidenceMetadataItem> = {},
): EvidenceMetadataItem {
  return {
    id: EVIDENCE_1,
    project_id: "proj-1",
    exploration_record_id: "exp-rec-1",
    execution_record_id: "exec-rec-1",
    test_id: "tc_001",
    evidence_type: "failure_screenshot",
    provenance: "runtime_artifact",
    page_url: "https://example.com/login",
    artifact_path: SECRET_DISK_PATH_WIN,
    mime_type: "image/png",
    file_size_bytes: 14_336,
    metadata_payload: { status: "failed" },
    created_at: "2026-12-15T01:00:00Z",
    ...overrides,
  };
}

test("screenshot URL construction and persisted evidence rendering with safe alt text", () => {
  const result = makeTestResult();
  const evidence = makeEvidence();
  const summary = makeSummary([result]);

  const url = resolveEvidenceScreenshotUrl("exec_99887766", evidence, {
    persisted: true,
  });
  assert.equal(
    url,
    `http://127.0.0.1:8000/api/executions/exec_99887766/evidence/${EVIDENCE_1}/content`,
  );

  const state = resolveTestScreenshotState({
    executionId: "exec_99887766",
    persisted: true,
    result,
    evidence: [evidence],
  });
  assert.equal(state.kind, "available");
  if (state.kind === "available") {
    assert.equal(state.items.length, 1);
    assert.equal(state.items[0].url, url);
    assert.equal(
      state.items[0].alt,
      "Failure screenshot for tc_001: Login form rejects blank password",
    );
  }

  const html = renderToStaticMarkup(
    React.createElement(ExplorationExecutionResults, {
      summary,
      persistenceWarning: false,
      evidence: [evidence],
    }),
  );

  assert.match(
    html,
    new RegExp(
      `<img[^>]+src="http://127\\.0\\.0\\.1:8000/api/executions/exec_99887766/evidence/${EVIDENCE_1}/content"`,
    ),
  );
  assert.match(
    html,
    /alt="Failure screenshot for tc_001: Login form rejects blank password"/,
  );
  assert.equal(html.includes(SECRET_DISK_PATH_WIN), false);
  assert.equal(html.includes("secret_operator"), false);
});

test("missing evidence renders clear fallback without broken image or filesystem path", () => {
  const result = makeTestResult({
    screenshot_path: SECRET_DISK_PATH_POSIX,
  });
  const summary = makeSummary([result]);

  const missingState = resolveTestScreenshotState({
    executionId: "exec_99887766",
    persisted: true,
    result,
    evidence: [],
  });
  assert.deepEqual(missingState, {
    kind: "unavailable",
    reason: "missing_evidence",
  });

  const lookupFailedState = resolveTestScreenshotState({
    executionId: "exec_99887766",
    persisted: true,
    result,
    evidence: null,
    evidenceLookupFailed: true,
  });
  assert.deepEqual(lookupFailedState, {
    kind: "unavailable",
    reason: "lookup_failed",
  });

  const htmlMissing = renderToStaticMarkup(
    React.createElement(ExplorationExecutionResults, {
      summary,
      persistenceWarning: false,
      evidence: [],
    }),
  );
  assert.equal(htmlMissing.includes("<img"), false);
  assert.match(
    htmlMissing,
    /no persisted browser preview is available/i,
  );
  assert.equal(htmlMissing.includes(SECRET_DISK_PATH_POSIX), false);
});

test("multiple screenshots render across multiple tests and within one test", () => {
  const result1 = makeTestResult({
    test_id: "tc_001",
    title: "First failure",
    screenshot_path: SECRET_DISK_PATH_WIN,
  });
  const result2 = makeTestResult({
    test_id: "tc_002",
    title: "Second failure",
    screenshot_path: SECRET_DISK_PATH_POSIX,
  });
  const summary = makeSummary([result1, result2]);

  const ev1 = makeEvidence({
    id: EVIDENCE_1,
    test_id: "tc_001",
    artifact_path: SECRET_DISK_PATH_WIN,
  });
  const ev2 = makeEvidence({
    id: EVIDENCE_2,
    test_id: "tc_001",
    artifact_path: SECRET_DISK_PATH_WIN,
  });
  const ev3 = makeEvidence({
    id: EVIDENCE_3,
    test_id: "tc_002",
    artifact_path: SECRET_DISK_PATH_POSIX,
  });

  assert.equal(
    buildScreenshotAltText(result1, 0, 2),
    "Failure screenshot for tc_001: First failure (1 of 2)",
  );

  const html = renderToStaticMarkup(
    React.createElement(ExplorationExecutionResults, {
      summary,
      persistenceWarning: false,
      evidence: [ev1, ev2, ev3],
    }),
  );

  const imgTags = html.match(/<img\b/g) ?? [];
  assert.equal(imgTags.length, 3);
  assert.ok(html.includes(EVIDENCE_1));
  assert.ok(html.includes(EVIDENCE_2));
  assert.ok(html.includes(EVIDENCE_3));
  assert.ok(html.includes("(1 of 2)"));
  assert.ok(html.includes("(2 of 2)"));
  assert.equal(html.includes(SECRET_DISK_PATH_WIN), false);
  assert.equal(html.includes(SECRET_DISK_PATH_POSIX), false);
});

test("failed image loading transitions to fallback state and never leaks paths", () => {
  const srcA = `http://127.0.0.1:8000/api/executions/exec_123/evidence/${EVIDENCE_1}/content`;
  const srcB = `http://127.0.0.1:8000/api/executions/exec_123/evidence/${EVIDENCE_2}/content`;

  assert.equal(resolveImagePreviewLoadState(srcA, null), "ready");
  assert.equal(resolveImagePreviewLoadState(srcA, srcA), "error");
  // Reset automatically when image source URL changes
  assert.equal(resolveImagePreviewLoadState(srcB, srcA), "ready");

  const fallbackHtml = renderToStaticMarkup(
    React.createElement(FailureScreenshotPreview, {
      src: srcA,
      alt: "Failure screenshot for tc_001",
      initialLoadFailed: true,
    }),
  );
  assert.equal(fallbackHtml.includes("<img"), false);
  assert.match(fallbackHtml, /preview could not be loaded/i);
  assert.equal(fallbackHtml.includes(srcA), false);
});

test("unpersisted executions never expose screenshot URLs or trigger evidence fetches", () => {
  const result = makeTestResult({
    screenshot_path: SECRET_DISK_PATH_WIN,
  });
  const summary = makeSummary([result]);
  const evidence = makeEvidence();

  assert.equal(
    shouldFetchExecutionEvidenceForScreenshots(summary, { persisted: false }),
    false,
  );
  assert.equal(
    shouldFetchExecutionEvidenceForScreenshots(
      makeSummary([makeTestResult({ status: "passed", screenshot_path: null })]),
      { persisted: true },
    ),
    false,
  );
  assert.equal(
    shouldFetchExecutionEvidenceForScreenshots(summary, { persisted: true }),
    true,
  );

  assert.equal(
    resolveEvidenceScreenshotUrl("exec_99887766", evidence, {
      persisted: false,
    }),
    null,
  );

  const state = resolveTestScreenshotState({
    executionId: "exec_99887766",
    persisted: false,
    result,
    evidence: [evidence],
  });
  assert.deepEqual(state, { kind: "unpersisted" });

  const html = renderToStaticMarkup(
    React.createElement(ExplorationExecutionResults, {
      summary,
      persistenceWarning: true,
      evidence: [evidence],
    }),
  );
  assert.equal(html.includes("<img"), false);
  assert.equal(html.includes(`/evidence/${EVIDENCE_1}/content`), false);
  assert.equal(html.includes(SECRET_DISK_PATH_WIN), false);
  assert.match(html, /execution history could not be saved/i);

  assert.equal(
    isEvidenceDisplayedInTestResults("exec_99887766", summary, evidence),
    true,
  );
  assert.equal(
    isEvidenceDisplayedInTestResults(
      "exec_99887766",
      summary,
      makeEvidence({ test_id: null }),
    ),
    false,
  );
});
