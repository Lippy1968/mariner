import { describe, expect, it } from "vitest";
import type { PrintHistoryJob } from "./api";
import { countsByFile, durationSeconds, historyCsv } from "./printHistory";

const base: PrintHistoryJob = {
  id: "1",
  filename: "model.ctb",
  started_at: 60,
  ended_at: 120,
  outcome: "likely_completed",
  observed_layers: 100,
  total_layers: 100,
};

describe("print history", () => {
  it("counts attempts separately from likely completions", () => {
    const jobs: PrintHistoryJob[] = [
      base,
      { ...base, id: "2", outcome: "cancelled" },
      { ...base, id: "3", filename: "other.ctb", outcome: "active", ended_at: null },
    ];
    expect(countsByFile(jobs).get("model.ctb")).toEqual({ attempts: 2, completed: 1 });
    expect(countsByFile(jobs).get("other.ctb")).toEqual({ attempts: 1, completed: 0 });
    expect(durationSeconds(base)).toBe(60);
    expect(durationSeconds(jobs[2])).toBe(0);
  });

  it("exports timestamps, escapes quotes and protects formula-like names", () => {
    const csv = historyCsv([{ ...base, filename: '=1+"a".ctb' }]);
    expect(csv).toContain("1970-01-01T00:01:00.000Z");
    expect(csv).toContain(`"'=1+""a"".ctb"`);
    expect(csv).toContain('"Likely completed"');
  });
});
