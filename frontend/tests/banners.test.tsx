import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import BriefingView, { SectionCard } from "@/components/BriefingView";
import { LocaleProvider } from "@/lib/i18n";
import { briefing, section } from "./fixtures";

const wrap = (ui: React.ReactNode) => render(<LocaleProvider>{ui}</LocaleProvider>);

describe("backend-driven banners", () => {
  it("renders the demo-data banner when demo_data is true", () => {
    wrap(<BriefingView briefing={briefing({ demo_data: true })} />);
    expect(screen.getByText(/Demo data/)).toBeInTheDocument();
  });

  it("omits the demo-data banner for a verified profile", () => {
    wrap(<BriefingView briefing={briefing({ demo_data: false })} />);
    expect(screen.queryByText(/Demo data/)).not.toBeInTheDocument();
  });

  it("lists INCOMPLETE sections as not checked", () => {
    const b = briefing({
      overall: "INCOMPLETE",
      sections: [
        section({ title: "NOTAM (departure)", flag: "INCOMPLETE", available: false }),
        section({ title: "Weather", flag: "OK" }),
      ],
    });
    wrap(<BriefingView briefing={b} />);
    expect(screen.getByText(/Not checked: NOTAM/)).toBeInTheDocument();
    expect(screen.getAllByText("INCOMPLETE").length).toBeGreaterThan(0);
  });

  it("shows no not-checked banner when nothing is incomplete", () => {
    wrap(<BriefingView briefing={briefing()} />);
    expect(screen.queryByText(/Not checked/)).not.toBeInTheDocument();
  });
});

describe("resource links", () => {
  it("renders only http(s) links", () => {
    const s = section({
      resources: [
        { label: "Good", url: "https://example.ch/a", kind: "tool" },
        { label: "Evil", url: "javascript:alert(1)", kind: "tool" },
        { label: "Data", url: "data:text/html,x", kind: "tool" },
      ],
    });
    wrap(<SectionCard section={s} />);
    expect(screen.getByText(/Good/).closest("a")).toHaveAttribute("href", "https://example.ch/a");
    expect(screen.queryByText(/Evil/)).not.toBeInTheDocument();
    expect(screen.queryByText(/Data/)).not.toBeInTheDocument();
  });
});
