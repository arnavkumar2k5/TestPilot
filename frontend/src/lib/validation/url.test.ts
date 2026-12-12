import assert from "node:assert/strict";
import * as nodeModule from "node:module";
import path from "node:path";
import test from "node:test";
import { pathToFileURL } from "node:url";

const FRONTEND_SRC_DIR = path.resolve(process.cwd(), "src");

type ResolveResult = { url: string; shortCircuit?: boolean };
type NextResolve = (specifier: string, context: unknown) => ResolveResult;
type RegisterHooksFn = (hooks: {
  resolve: (specifier: string, context: unknown, nextResolve: NextResolve) => ResolveResult;
}) => void;

const registerHooks = (nodeModule as unknown as { registerHooks?: RegisterHooksFn }).registerHooks;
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
  BLOCKED_HOST_SUFFIXES,
  MAX_SCOPE_LENGTH,
  MAX_URL_LENGTH,
  normalizeScopeInput,
  validateTargetUrl,
} = await import("@/lib/validation/url");

test("accepts valid HTTP and HTTPS public URLs", () => {
  const httpRes = validateTargetUrl("http://example.com/login?next=/dashboard");
  assert.deepEqual(httpRes, {
    valid: true,
    value: "http://example.com/login?next=/dashboard",
    error: null,
  });

  const httpsRes = validateTargetUrl("https://sub-1.the-internet.herokuapp.com:8443/@profile?email=a@b.com#top");
  assert.deepEqual(httpsRes, {
    valid: true,
    value: "https://sub-1.the-internet.herokuapp.com:8443/@profile?email=a@b.com#top",
    error: null,
  });

  const publicIpRes = validateTargetUrl("https://93.184.216.34/");
  assert.equal(publicIpRes.valid, true);

  for (const validPublic of [
    "https://local.example.com/",
    "https://corporate.com/",
    "https://homeland.io/",
    "https://münchen.de/",
    "https://x.com/",
    "https://example.com./",
    "http://172.32.0.1/",
    "http://[::ffff:93.184.216.34]/",
  ]) {
    const res = validateTargetUrl(validPublic);
    assert.equal(res.valid, true, `Expected acceptance for ${validPublic}: ${res.error}`);
    assert.equal(res.value, validPublic);
    assert.equal(res.error, null);
  }
});

test("trims leading and trailing whitespace while rejecting internal whitespace", () => {
  const trimmedRes = validateTargetUrl("  https://example.com/checkboxes  ");
  assert.deepEqual(trimmedRes, {
    valid: true,
    value: "https://example.com/checkboxes",
    error: null,
  });

  for (const bad of [
    "https://example.com/my page",
    "https://example.com/\tfoo",
    "https://example.com/\nbar",
  ]) {
    const res = validateTargetUrl(bad);
    assert.equal(res.valid, false);
    assert.equal(res.value, null);
    assert.match(res.error, /whitespace/i);
  }
});

test("rejects empty URLs", () => {
  for (const empty of ["", "   ", "\t\r\n"]) {
    const res = validateTargetUrl(empty);
    assert.equal(res.valid, false);
    assert.equal(res.value, null);
    assert.match(res.error, /empty/i);
  }
});

test("rejects invalid URL syntax and bad ports", () => {
  for (const invalid of [
    "https://",
    "http://[invalid",
    "http:example.com",
    "//example.com",
    "https://example..com/",
    "https://example.com:0/",
    "https://example.com:99999/",
    "https://example.123/",
    "not a url",
  ]) {
    const res = validateTargetUrl(invalid);
    assert.equal(res.valid, false, `Expected rejection for ${invalid}`);
    assert.equal(res.value, null);
  }

  const backslashRes = validateTargetUrl("https://example.com\\path");
  assert.equal(backslashRes.valid, false);
  assert.equal(backslashRes.value, null);
  assert.match(backslashRes.error, /backslash/i);
});

test("rejects unsupported protocols", () => {
  for (const badScheme of [
    "ftp://example.com/file",
    "file:///etc/passwd",
    "javascript:alert(1)",
    "mailto:user@example.com",
    "example.com/path",
  ]) {
    const res = validateTargetUrl(badScheme);
    assert.equal(res.valid, false, `Expected rejection for ${badScheme}`);
    assert.equal(res.value, null);
  }
});

test("rejects embedded username/password credentials", () => {
  for (const withCreds of [
    "https://user:pass@example.com/",
    "https://user@example.com/path",
    "https://:pass@example.com/",
    "https://@example.com/",
  ]) {
    const res = validateTargetUrl(withCreds);
    assert.equal(res.valid, false, `Expected rejection for ${withCreds}`);
    assert.equal(res.value, null);
    assert.match(res.error, /credentials/i);
  }
});

test("rejects localhost, internal hostnames, blocked suffixes, and non-public IP literals", () => {
  for (const host of [
    "http://localhost:3000/",
    "https://localhost./",
    "https://localhost.localdomain/",
    "http://metadata.google.internal/computeMetadata/v1/",
    "http://metadata.aws.internal/",
    "http://127.0.0.1:8000/",
    "http://127.1/",
    "http://10.0.0.5/",
    "http://100.64.0.1/",
    "http://192.168.1.1/",
    "http://169.254.169.254/latest/meta-data/",
    "http://[::1]:8000/",
    "http://[::ffff:127.0.0.1]/",
    "http://[fe80::1]/",
    ...BLOCKED_HOST_SUFFIXES.map((suffix) => `https://service${suffix}/health`),
  ]) {
    const res = validateTargetUrl(host);
    assert.equal(res.valid, false, `Expected rejection for ${host}`);
    assert.equal(res.value, null);
  }
});

test("rejects single-label hosts", () => {
  for (const singleLabel of ["http://intranet/", "https://backend:8000/api", "https://metadata/"]) {
    const res = validateTargetUrl(singleLabel);
    assert.equal(res.valid, false, `Expected rejection for ${singleLabel}`);
    assert.equal(res.value, null);
  }
});

test("enforces maximum URL length of 2048 characters", () => {
  const prefix = "https://example.com/";
  const exactMax = prefix + "a".repeat(MAX_URL_LENGTH - prefix.length);
  assert.equal(exactMax.length, MAX_URL_LENGTH);
  const ok = validateTargetUrl(exactMax);
  assert.equal(ok.valid, true);
  assert.equal(ok.value, exactMax);

  const overMax = exactMax + "b";
  assert.equal(overMax.length, MAX_URL_LENGTH + 1);
  const bad = validateTargetUrl(overMax);
  assert.equal(bad.valid, false);
  assert.equal(bad.value, null);
  assert.match(bad.error, /2048/);
});

test("normalizes scope and allows empty scope so backend default applies", () => {
  assert.deepEqual(normalizeScopeInput(""), { valid: true, value: "", error: null });
  assert.deepEqual(normalizeScopeInput("   \t\n  "), { valid: true, value: "", error: null });

  assert.deepEqual(normalizeScopeInput("  Smoke   navigation \n and   login  "), {
    valid: true,
    value: "Smoke navigation and login",
    error: null,
  });

  const twoChars = normalizeScopeInput(" ui ");
  assert.deepEqual(twoChars, { valid: true, value: "ui", error: null });

  const exactMax = "x".repeat(MAX_SCOPE_LENGTH);
  assert.deepEqual(normalizeScopeInput(`  ${exactMax}  `), {
    valid: true,
    value: exactMax,
    error: null,
  });

  // Raw length > 500 characters that collapses to valid <= 500 normalized characters.
  const rawOver500CollapsesValid = `  ${"word   ".repeat(80)}end  `;
  const expectedNormalized = `${"word ".repeat(80)}end`;
  assert.ok(rawOver500CollapsesValid.length > MAX_SCOPE_LENGTH);
  assert.ok(expectedNormalized.length <= MAX_SCOPE_LENGTH);
  assert.deepEqual(normalizeScopeInput(rawOver500CollapsesValid), {
    valid: true,
    value: expectedNormalized,
    error: null,
  });

  // Raw length > 500 characters that collapses to the exact 500-character normalized limit.
  const exact500FromExpanded = `${"a".repeat(250)}${"   \t\n  "}${"b".repeat(249)}`;
  const expectedExact500 = `${"a".repeat(250)} ${"b".repeat(249)}`;
  assert.ok(exact500FromExpanded.length > MAX_SCOPE_LENGTH);
  assert.equal(expectedExact500.length, MAX_SCOPE_LENGTH);
  assert.deepEqual(normalizeScopeInput(exact500FromExpanded), {
    valid: true,
    value: expectedExact500,
    error: null,
  });
});

test("rejects non-empty scope shorter than 2 chars or longer than 500 chars", () => {
  const tooShort = normalizeScopeInput("  x  ");
  assert.equal(tooShort.valid, false);
  assert.equal(tooShort.value, "x");
  assert.match(tooShort.error, /at least 2/i);

  const tooLong = normalizeScopeInput("y".repeat(MAX_SCOPE_LENGTH + 1));
  assert.equal(tooLong.valid, false);
  assert.equal(tooLong.value.length, MAX_SCOPE_LENGTH + 1);
  assert.match(tooLong.error, /500/);
});
