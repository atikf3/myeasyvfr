import { describe, expect, it } from "vitest";
import { safeHref } from "@/lib/safeUrl";

describe("safeHref", () => {
  it("allows https and http", () => {
    expect(safeHref("https://www.skybriefing.com/")).toBe("https://www.skybriefing.com/");
    expect(safeHref("http://example.ch/cam")).toBe("http://example.ch/cam");
  });

  it.each([
    "javascript:alert(1)",
    "  JavaScript:alert(1)",
    "java\tscript:alert(1)",
    "data:text/html,<script>alert(1)</script>",
    "vbscript:msgbox(1)",
    "file:///etc/passwd",
    "//evil.example/x",
    "/relative",
    "",
    "not a url",
  ])("rejects %j", (u) => {
    expect(safeHref(u)).toBeNull();
  });

  it("rejects null and undefined", () => {
    expect(safeHref(null)).toBeNull();
    expect(safeHref(undefined)).toBeNull();
  });
});
