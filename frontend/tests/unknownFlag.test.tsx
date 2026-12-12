import { render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { SectionCard } from "@/components/BriefingView";
import { FlagPill, flagMeta } from "@/components/flags";
import { LocaleProvider } from "@/lib/i18n";
import type { Flag } from "@/lib/types";
import { section } from "./fixtures";

const wrap = (ui: React.ReactNode) => render(<LocaleProvider>{ui}</LocaleProvider>);
const bogus = "WEIRD" as unknown as Flag;

afterEach(() => vi.restoreAllMocks());

describe("unknown flag strings", () => {
  it("flagMeta falls back to the most severe styling and warns", () => {
    const warn = vi.spyOn(console, "warn").mockImplementation(() => {});
    expect(flagMeta("WEIRD").label).toBe("NO-GO");
    expect(warn).toHaveBeenCalled();
  });

  it("FlagPill does not throw", () => {
    vi.spyOn(console, "warn").mockImplementation(() => {});
    wrap(<FlagPill flag={bogus} />);
    expect(screen.getByText("NO-GO")).toBeInTheDocument();
  });

  it("SectionCard renders unknown section and item flags", () => {
    vi.spyOn(console, "warn").mockImplementation(() => {});
    const s = section({ flag: bogus, items: [{ label: "x", value: "y", flag: bogus }] });
    wrap(<SectionCard section={s} />);
    expect(screen.getByText("WEIRD")).toBeInTheDocument();
  });
});
