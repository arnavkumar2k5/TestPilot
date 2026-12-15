import assert from "node:assert/strict";
import * as nodeModule from "node:module";
import path from "node:path";
import test from "node:test";
import { pathToFileURL } from "node:url";

import type { EvidenceMetadataItem, ExecutionDetail } from "@/lib/types/testpilot";

const FRONTEND_SRC_DIR = path.resolve(process.cwd(), "src");

type ResolveResult = { url: string; shortCircuit?: boolean };
type NextResolve = (specifier: string, context: unknown) => ResolveResult;
type RegisterHooksFn = (hooks: {
  resolve: (specifier: string, context: unknown, nextResolve: NextResolve) => ResolveResult;
}) => void;

const registerHooks = (nodeModule as unknown as { registerHooks?: RegisterHooksFn })
  .registerHooks;
if (typeof registerHooks === "function") {
  registerHooks({
    resolve(specifier: string, context: unknown, nextResolve: NextResolve): ResolveResult {
      if (specifier.startsWith("@/")) {
        const candidate = path.join(FRONTEND_SRC_DIR, `${specifier.slice(2)}.ts`);
        return nextResolve(pathToFileURL(candidate).href, context);
      }
      return nextResolve(specifier, context);
    },
  });
}

const {
  attachExecutionEvidenceUrls,
  buildExecutionEvidenceContentUrl,
  getExecution,
  isRetrievableScreenshotEvidence,
} = await import("@/lib/api/executions");
const { API_TIMEOUT_MS } = await import("@/lib/api/config");
const { ApiError } = await import("@/lib/api/errors");

const EVIDENCE_UUID_1 = "11111111-1111-4111-8111-111111111111";
const EVIDENCE_UUID_2 = "22222222-2222-4222-8222-222222222222";
const EVIDENCE_UUID_3 = "33333333-3333-4333-8333-333333333333";

function makeEvidenceItem(
  overrides: Partial<EvidenceMetadataItem> = {},
): EvidenceMetadataItem {
  return {
    id: EVIDENCE_UUID_1,
    project_id: "proj-1",
    exploration_record_id: "exp-rec-1",
    execution_record_id: "exec-rec-1",
    test_id: "tc_001",
    evidence_type: "failure_screenshot",
    provenance: "runtime_artifact",
    page_url: "https://example.com/login",
    artifact_path: "C:\\private\\backend\\data\\executions\\exp_1\\exec_1\\tc_001.png",
    mime_type: "image/png",
    file_size_bytes: 2048,
    metadata_payload: { status: "failed" },
    created_at: "2026-12-15T01:00:00Z",
    ...overrides,
  };
}

function makeExecutionDetail(
  evidence: EvidenceMetadataItem[],
): ExecutionDetail {
  return {
    id: "exec-rec-1",
    project_id: "proj-1",
    exploration_record_id: "exp-rec-1",
    test_plan_record_id: "plan-rec-1",
    execution_id: "exec_12345678",
    exploration_id: "exp_12345678",
    url: "https://example.com/",
    status: "failed",
    requested_test_ids: ["tc_001"],
    total_requested: 1,
    attempted_count: 1,
    completed_count: 1,
    executed_count: 1,
    passed_count: 0,
    failed_count: 1,
    assertion_failure_count: 1,
    blocked_count: 0,
    automation_error_count: 0,
    executed_assertions_count: 1,
    skipped_or_unsupported_assertions_count: 0,
    event_loop_class: null,
    total_duration_ms: 420,
    created_at: "2026-12-15T01:00:00Z",
    updated_at: "2026-12-15T01:00:00Z",
    summary: {
      execution_id: "exec_12345678",
      exploration_id: "exp_12345678",
      url: "https://example.com/",
      requested_test_ids: ["tc_001"],
      total_requested: 1,
      attempted_count: 1,
      completed_count: 1,
      executed_count: 1,
      passed_count: 0,
      failed_count: 1,
      assertion_failure_count: 1,
      blocked_count: 0,
      automation_error_count: 0,
      executed_assertions_count: 1,
      skipped_or_unsupported_assertions_count: 0,
      event_loop_class: null,
      total_duration_ms: 420,
      results: [],
    },
    evidence,
  };
}

test("buildExecutionEvidenceContentUrl builds backend URL without using filesystem paths", () => {
  const prevBaseUrl = process.env.NEXT_PUBLIC_API_BASE_URL;
  process.env.NEXT_PUBLIC_API_BASE_URL = "https://api.testpilot.example/v1/";

  try {
    assert.equal(
      buildExecutionEvidenceContentUrl("exec_12345678", EVIDENCE_UUID_1),
      `https://api.testpilot.example/v1/api/executions/exec_12345678/evidence/${EVIDENCE_UUID_1}/content`,
    );
    assert.equal(buildExecutionEvidenceContentUrl("../escape", EVIDENCE_UUID_1), null);
    assert.equal(buildExecutionEvidenceContentUrl("exec_12345678", "not-a-uuid"), null);
    assert.equal(buildExecutionEvidenceContentUrl("", EVIDENCE_UUID_1), null);
  } finally {
    if (prevBaseUrl === undefined) {
      delete process.env.NEXT_PUBLIC_API_BASE_URL;
    } else {
      process.env.NEXT_PUBLIC_API_BASE_URL = prevBaseUrl;
    }
  }
});

test("attachExecutionEvidenceUrls sets content URLs only for persisted failure_screenshot PNGs", () => {
  const validPng = makeEvidenceItem({ id: EVIDENCE_UUID_1 });
  const outcomeOnly = makeEvidenceItem({
    id: EVIDENCE_UUID_2,
    evidence_type: "execution_outcome",
    artifact_path: null,
    mime_type: null,
  });
  const wrongMime = makeEvidenceItem({
    id: EVIDENCE_UUID_3,
    mime_type: "text/html",
  });
  const unlinked = makeEvidenceItem({
    id: EVIDENCE_UUID_2,
    execution_record_id: null,
  });

  assert.equal(isRetrievableScreenshotEvidence(validPng), true);
  assert.equal(isRetrievableScreenshotEvidence(outcomeOnly), false);
  assert.equal(isRetrievableScreenshotEvidence(wrongMime), false);
  assert.equal(isRetrievableScreenshotEvidence(unlinked), false);

  const attached = attachExecutionEvidenceUrls("exec_12345678", [
    validPng,
    outcomeOnly,
    wrongMime,
    unlinked,
  ]);

  assert.equal(
    attached[0].screenshot_content_url,
    `http://127.0.0.1:8000/api/executions/exec_12345678/evidence/${EVIDENCE_UUID_1}/content`,
  );
  assert.equal(attached[1].screenshot_content_url, null);
  assert.equal(attached[2].screenshot_content_url, null);
  assert.equal(attached[3].screenshot_content_url, null);

  const unpersisted = attachExecutionEvidenceUrls("exec_12345678", [validPng], {
    persisted: false,
  });
  assert.equal(unpersisted[0].screenshot_content_url, null);
});

test("getExecution enriches persisted evidence items and honors READ timeout and signal", async () => {
  const originalFetch = globalThis.fetch;
  let capturedUrl = "";
  let capturedSignal: AbortSignal | undefined;
  const controller = new AbortController();

  globalThis.fetch = async (input: URL | RequestInfo, init?: RequestInit) => {
    capturedUrl = typeof input === "string" ? input : input.toString();
    capturedSignal = init?.signal ?? undefined;
    return new Response(
      JSON.stringify(
        makeExecutionDetail([
          makeEvidenceItem({ id: EVIDENCE_UUID_1 }),
          makeEvidenceItem({
            id: EVIDENCE_UUID_2,
            evidence_type: "execution_outcome",
            mime_type: null,
            artifact_path: null,
          }),
        ]),
      ),
      {
        status: 200,
        headers: { "Content-Type": "application/json" },
      },
    );
  };

  try {
    const detail = await getExecution("exec_12345678", {
      signal: controller.signal,
    });
    assert.equal(
      capturedUrl,
      "http://127.0.0.1:8000/api/executions/exec_12345678",
    );
    assert.ok(capturedSignal instanceof AbortSignal);
    assert.ok(API_TIMEOUT_MS.READ > 0);
    assert.equal(
      detail.evidence[0].screenshot_content_url,
      `http://127.0.0.1:8000/api/executions/exec_12345678/evidence/${EVIDENCE_UUID_1}/content`,
    );
    assert.equal(detail.evidence[1].screenshot_content_url, null);
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("getExecution propagates HTTP 503 as ApiError", async () => {
  const originalFetch = globalThis.fetch;
  globalThis.fetch = async () =>
    new Response(JSON.stringify({ detail: "Database not configured" }), {
      status: 503,
      headers: { "Content-Type": "application/json" },
    });

  try {
    await assert.rejects(
      () => getExecution("exec_12345678"),
      (err: unknown) => {
        assert.ok(err instanceof ApiError);
        assert.equal(err.status, 503);
        return true;
      },
    );
  } finally {
    globalThis.fetch = originalFetch;
  }
});
