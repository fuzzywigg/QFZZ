import { describe, expect, it } from "vitest";
import { API_BASE, DEFAULT_API_BASE, isTrustedRequestUrl } from "@/utils/api";

describe("API base URL", () => {
  it("defaults to the documented station port", () => {
    expect(DEFAULT_API_BASE).toBe("http://localhost:8000");
    expect(API_BASE).toBe("http://localhost:8000");
  });
});

describe("isTrustedRequestUrl", () => {
  it("accepts an allowlisted host", () => {
    expect(isTrustedRequestUrl("https://archive.org/details/demo")).toBe(true);
  });

  it("rejects a URL that only mentions a trusted domain in the query string", () => {
    expect(isTrustedRequestUrl("https://example.invalid/?q=archive.org")).toBe(false);
  });

  it("rejects lookalike hosts", () => {
    expect(isTrustedRequestUrl("https://archive.org.evil.example/track.mp3")).toBe(false);
  });
});
