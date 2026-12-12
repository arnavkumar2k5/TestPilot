/**
 * Client-side preflight validation for exploration URLs and scope inputs.
 *
 * Mirrors the syntactic rules in `backend/app/schemas/test.py` (`WebsiteRequest`
 * and `validate_public_http_url`) for fast inline UX feedback.
 *
 * IMPORTANT: Browser-side validation cannot perform DNS resolution or prevent
 * DNS rebinding and never replaces backend SSRF/DNS validation, which remains
 * authoritative on every exploration request.
 */

export const MAX_URL_LENGTH = 2048;
export const MIN_SCOPE_LENGTH = 2;
export const MAX_SCOPE_LENGTH = 500;

export const BLOCKED_HOSTNAMES = new Set([
  "localhost",
  "localhost.localdomain",
  "ip6-localhost",
  "ip6-loopback",
  "broadcasthost",
  "metadata",
  "metadata.google.internal",
  "metadata.aws.internal",
]);

export const BLOCKED_HOST_SUFFIXES = [
  ".localhost",
  ".local",
  ".internal",
  ".intranet",
  ".corp",
  ".home",
  ".lan",
  ".arpa",
] as const;

const DNS_LABEL_RE = /^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$/;
const IPV4_LITERAL_RE = /^(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})$/;
const HTTP_SCHEME_PREFIX_RE = /^https?:\/\//i;
const WHITESPACE_RE = /\s/;

export type TargetUrlValidationResult =
  | { valid: true; value: string; error: null }
  | { valid: false; value: null; error: string };

export type ScopeValidationResult =
  | { valid: true; value: string; error: null }
  | { valid: false; value: string; error: string };

function parseIpv4Octets(hostname: string): [number, number, number, number] | null {
  const match = IPV4_LITERAL_RE.exec(hostname);
  if (!match) {
    return null;
  }
  const octets = [
    Number(match[1]),
    Number(match[2]),
    Number(match[3]),
    Number(match[4]),
  ] as const;
  if (octets.some((octet) => !Number.isInteger(octet) || octet < 0 || octet > 255)) {
    return null;
  }
  return [octets[0], octets[1], octets[2], octets[3]];
}

function isDisallowedIpv4Octets(octets: [number, number, number, number]): boolean {
  const [a, b] = octets;
  if (a === 0) return true; // 0.0.0.0/8 unspecified / current network
  if (a === 10) return true; // 10.0.0.0/8 private
  if (a === 100 && b >= 64 && b <= 127) return true; // 100.64.0.0/10 shared CGNAT
  if (a === 127) return true; // 127.0.0.0/8 loopback
  if (a === 169 && b === 254) return true; // 169.254.0.0/16 link-local & cloud metadata
  if (a === 172 && b >= 16 && b <= 31) return true; // 172.16.0.0/12 private
  if (a === 192 && b === 168) return true; // 192.168.0.0/16 private
  if (a === 192 && b === 0 && octets[2] === 0) return true; // 192.0.0.0/24 IETF protocol
  if (a === 192 && b === 0 && octets[2] === 2) return true; // 192.0.2.0/24 TEST-NET-1
  if (a === 198 && (b === 18 || b === 19)) return true; // 198.18.0.0/15 benchmark
  if (a === 198 && b === 51 && octets[2] === 100) return true; // 198.51.100.0/24 TEST-NET-2
  if (a === 203 && b === 0 && octets[2] === 113) return true; // 203.0.113.0/24 TEST-NET-3
  if (a >= 224) return true; // 224.0.0.0/4 multicast + 240.0.0.0/4 reserved/broadcast
  return false;
}

function isDisallowedBracketedIpv6(hostname: string): boolean {
  const inner = hostname.slice(1, -1).toLowerCase();
  if (!inner) {
    return true;
  }
  if (inner === "::" || inner === "::1") {
    return true;
  }
  // Check IPv4-mapped IPv6 forms (normalized by WHATWG URL as `::ffff:XXXX:YYYY`).
  if (inner.startsWith("::ffff:")) {
    const tail = inner.slice("::ffff:".length);
    const v4 = parseIpv4Octets(tail);
    if (v4) {
      return isDisallowedIpv4Octets(v4);
    }
    const hexPair = /^([0-9a-f]{1,4}):([0-9a-f]{1,4})$/.exec(tail);
    if (hexPair) {
      const hi = Number.parseInt(hexPair[1], 16);
      const lo = Number.parseInt(hexPair[2], 16);
      return isDisallowedIpv4Octets([
        (hi >> 8) & 0xff,
        hi & 0xff,
        (lo >> 8) & 0xff,
        lo & 0xff,
      ]);
    }
    return true;
  }

  const firstHextetMatch = /^([0-9a-f]{1,4})(?::|$)/.exec(inner);
  if (firstHextetMatch) {
    const firstWord = Number.parseInt(firstHextetMatch[1], 16);
    if ((firstWord & 0xfe00) === 0xfc00) return true; // fc00::/7 unique local
    if ((firstWord & 0xffc0) === 0xfe80) return true; // fe80::/10 link-local
    if ((firstWord & 0xff00) === 0xff00) return true; // ff00::/8 multicast
  }
  return false;
}

function extractRawAuthority(trimmedUrl: string): string {
  const schemeEnd = trimmedUrl.indexOf("://");
  if (schemeEnd === -1) {
    return "";
  }
  const rest = trimmedUrl.slice(schemeEnd + 3);
  const slashIdx = rest.indexOf("/");
  const queryIdx = rest.indexOf("?");
  const hashIdx = rest.indexOf("#");
  let end = rest.length;
  for (const idx of [slashIdx, queryIdx, hashIdx]) {
    if (idx !== -1 && idx < end) {
      end = idx;
    }
  }
  return rest.slice(0, end);
}

/**
 * Perform synchronous preflight validation on a target website URL before
 * sending it to `POST /api/explorations/run`.
 *
 * Backend `validate_public_http_url` and `verify_public_dns_resolution` remain
 * authoritative for private IPs, DNS resolution, and rebinding checks.
 */
export function validateTargetUrl(raw: string): TargetUrlValidationResult {
  if (typeof raw !== "string") {
    return { valid: false, value: null, error: "URL must be a string." };
  }

  const trimmed = raw.trim();
  if (!trimmed) {
    return { valid: false, value: null, error: "URL must not be empty." };
  }

  if (trimmed.length > MAX_URL_LENGTH) {
    return {
      valid: false,
      value: null,
      error: `URL must not exceed ${MAX_URL_LENGTH} characters.`,
    };
  }

  // Check whitespace before `new URL()` because WHATWG URL silently strips tabs/newlines.
  if (WHITESPACE_RE.test(trimmed)) {
    return {
      valid: false,
      value: null,
      error: "URL must not contain whitespace.",
    };
  }

  // Reject backslashes before `new URL()` because WHATWG URL treats `\` as `/`.
  if (trimmed.includes("\\")) {
    return {
      valid: false,
      value: null,
      error: "URL must not contain backslashes.",
    };
  }

  if (!HTTP_SCHEME_PREFIX_RE.test(trimmed)) {
    const colonIdx = trimmed.indexOf(":");
    const hasDifferentScheme =
      colonIdx > 0 && /^[a-zA-Z][a-zA-Z0-9+.-]*$/.test(trimmed.slice(0, colonIdx));
    return {
      valid: false,
      value: null,
      error: hasDifferentScheme
        ? "URL must use the http or https scheme."
        : "URL must start with http:// or https:// and include a valid hostname.",
    };
  }

  const rawAuthority = extractRawAuthority(trimmed);
  if (!rawAuthority) {
    return {
      valid: false,
      value: null,
      error: "URL must include a valid hostname.",
    };
  }

  if (rawAuthority.includes("@")) {
    return {
      valid: false,
      value: null,
      error: "URL must not contain embedded credentials.",
    };
  }

  let parsed: URL;
  try {
    parsed = new URL(trimmed);
  } catch {
    return {
      valid: false,
      value: null,
      error: "URL syntax is invalid.",
    };
  }

  const protocol = parsed.protocol.toLowerCase();
  if (protocol !== "http:" && protocol !== "https:") {
    return {
      valid: false,
      value: null,
      error: "URL must use the http or https scheme.",
    };
  }

  if (parsed.username !== "" || parsed.password !== "") {
    return {
      valid: false,
      value: null,
      error: "URL must not contain embedded credentials.",
    };
  }

  if (parsed.port === "0") {
    return {
      valid: false,
      value: null,
      error: "URL contains an invalid port number.",
    };
  }

  const rawHost = parsed.hostname.trim().toLowerCase();
  const host = rawHost.endsWith(".") ? rawHost.slice(0, -1) : rawHost;
  if (!host || host.includes("%")) {
    return {
      valid: false,
      value: null,
      error: "URL contains an invalid or unsupported hostname.",
    };
  }

  if (host.startsWith("[") && host.endsWith("]")) {
    if (isDisallowedBracketedIpv6(host)) {
      return {
        valid: false,
        value: null,
        error: "Private, loopback, link-local, reserved, and non-global IP addresses are not allowed.",
      };
    }
    return { valid: true, value: trimmed, error: null };
  }

  if (
    BLOCKED_HOSTNAMES.has(host) ||
    BLOCKED_HOST_SUFFIXES.some((suffix) => host.endsWith(suffix))
  ) {
    return {
      valid: false,
      value: null,
      error: "Localhost and internal network hostnames are not allowed.",
    };
  }

  const ipv4Octets = parseIpv4Octets(host);
  if (ipv4Octets) {
    if (isDisallowedIpv4Octets(ipv4Octets)) {
      return {
        valid: false,
        value: null,
        error: "Private, loopback, link-local, reserved, and non-global IP addresses are not allowed.",
      };
    }
    return { valid: true, value: trimmed, error: null };
  }

  if (!host.includes(".")) {
    return {
      valid: false,
      value: null,
      error: "URL must use a fully qualified public domain name.",
    };
  }

  const labels = host.split(".");
  if (labels.some((label) => !DNS_LABEL_RE.test(label))) {
    return {
      valid: false,
      value: null,
      error: "URL contains an invalid domain name.",
    };
  }

  if (/^\d+$/.test(labels[labels.length - 1])) {
    return {
      valid: false,
      value: null,
      error: "URL contains an invalid top-level domain.",
    };
  }

  return { valid: true, value: trimmed, error: null };
}

/**
 * Normalize optional testing scope input to match `WebsiteRequest.scope`.
 * Empty input produces an empty `value` so callers can omit `scope` and use
 * the backend default.
 */
export function normalizeScopeInput(raw: string): ScopeValidationResult {
  if (typeof raw !== "string") {
    return { valid: false, value: "", error: "Scope must be a string." };
  }

  const normalized = raw.trim().replace(/\s+/g, " ");
  if (normalized.length === 0) {
    return { valid: true, value: "", error: null };
  }

  if (normalized.length < MIN_SCOPE_LENGTH) {
    return {
      valid: false,
      value: normalized,
      error: `Scope must be at least ${MIN_SCOPE_LENGTH} non-whitespace characters when provided.`,
    };
  }

  if (normalized.length > MAX_SCOPE_LENGTH) {
    return {
      valid: false,
      value: normalized,
      error: `Scope must not exceed ${MAX_SCOPE_LENGTH} characters.`,
    };
  }

  return { valid: true, value: normalized, error: null };
}
