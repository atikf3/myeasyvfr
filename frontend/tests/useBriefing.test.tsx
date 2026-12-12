import { act, renderHook, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { useBriefing } from "@/hooks/useBriefing";
import { defaultFlight } from "@/lib/defaults";
import { briefing } from "./fixtures";

const postBriefing = vi.fn();
vi.mock("@/lib/api", () => ({ postBriefing: (...a: unknown[]) => postBriefing(...a) }));

describe("useBriefing staleness", () => {
  beforeEach(() => postBriefing.mockReset());

  it("is stale until a briefing exists, fresh after, stale when inputs change", async () => {
    postBriefing.mockResolvedValue(briefing());
    const flight = defaultFlight();
    const { result } = renderHook(() => useBriefing());
    expect(result.current.isStale(flight)).toBe(true);

    await act(() => result.current.generate(flight));
    expect(result.current.isStale(flight)).toBe(false);
    expect(result.current.briefedFlight).toEqual(flight);

    const edited = { ...flight, fuel_usg: (flight.fuel_usg ?? 0) + 1 };
    expect(result.current.isStale(edited)).toBe(true);
    // the snapshot that produced the briefing is unchanged by later edits
    expect(result.current.briefedFlight).toEqual(flight);
  });

  it("goes stale while regenerating and on error", async () => {
    postBriefing.mockResolvedValueOnce(briefing());
    const flight = defaultFlight();
    const { result } = renderHook(() => useBriefing());
    await act(() => result.current.generate(flight));
    expect(result.current.isStale(flight)).toBe(false);

    let resolve!: (b: ReturnType<typeof briefing>) => void;
    postBriefing.mockReturnValueOnce(new Promise((r) => (resolve = r)));
    let p!: Promise<void>;
    act(() => {
      p = result.current.generate(flight);
    });
    expect(result.current.isStale(flight)).toBe(true); // in flight
    await act(async () => {
      resolve(briefing());
      await p;
    });
    expect(result.current.isStale(flight)).toBe(false);

    postBriefing.mockRejectedValueOnce(new Error("boom"));
    await act(() => result.current.generate(flight));
    await waitFor(() => expect(result.current.error).toBe("boom"));
    expect(result.current.isStale(flight)).toBe(true);
    expect(result.current.briefing).not.toBeNull(); // still shown, but flagged stale
  });
});
