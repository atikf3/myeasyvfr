import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { VerdictBadge } from "@/components/flags";
import { LocaleProvider } from "@/lib/i18n";

const wrap = (ui: React.ReactNode) => render(<LocaleProvider>{ui}</LocaleProvider>);

describe("VerdictBadge", () => {
  it("shows the verdict when fresh", () => {
    wrap(<VerdictBadge flag="OK" />);
    expect(screen.getByText("GO")).toBeInTheDocument();
    expect(screen.getByTestId("verdict-badge")).not.toHaveAttribute("data-stale");
  });

  it("hides the verdict and says STALE when stale", () => {
    wrap(<VerdictBadge flag="OK" stale />);
    expect(screen.queryByText("GO")).not.toBeInTheDocument();
    expect(screen.getByText("STALE — regenerate")).toBeInTheDocument();
    expect(screen.getByTestId("verdict-badge")).toHaveAttribute("data-stale", "true");
  });
});

describe("VerdictBadge demo data", () => {
  it("shows DEMO instead of GO when the profile is unverified", () => {
    wrap(<VerdictBadge flag="OK" demo />);
    expect(screen.queryByText("GO")).not.toBeInTheDocument();
    expect(screen.getByText("DEMO — not a verdict")).toBeInTheDocument();
  });

  it("keeps NO-GO visible with demo data", () => {
    wrap(<VerdictBadge flag="NOGO" demo />);
    expect(screen.getByText("NO-GO")).toBeInTheDocument();
  });
});
