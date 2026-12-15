import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { api, type PrintHistoryJob } from "@/lib/api";
import History from "./History";

const base: PrintHistoryJob = {
  id: "1", filename: "gnome.ctb", started_at: 60, ended_at: 120,
  outcome: "likely_completed", observed_layers: 100, total_layers: 100,
};

function renderHistory() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={client}><History /></QueryClientProvider>);
}

describe("History page", () => {
  beforeEach(() => vi.restoreAllMocks());

  it("shows jobs, counts, and filters by filename or outcome", async () => {
    vi.spyOn(api, "printHistory").mockResolvedValue({
      enabled: true,
      jobs: [
        base,
        { ...base, id: "2", outcome: "cancelled" },
        { ...base, id: "3", filename: "boat.ctb" },
      ],
    });
    renderHistory();
    await screen.findByText("boat.ctb");
    expect(screen.getAllByText("gnome.ctb")).toHaveLength(2);
    let rows = screen.getAllByRole("row");
    expect(rows).toHaveLength(4);
    expect(within(rows[1]).getAllByRole("cell")[5]).toHaveTextContent("2");
    fireEvent.change(screen.getByLabelText("Search filenames"), { target: { value: "gnome" } });
    expect(screen.queryByText("boat.ctb")).not.toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Filter outcome"), { target: { value: "cancelled" } });
    rows = screen.getAllByRole("row");
    expect(rows).toHaveLength(2);
    expect(within(rows[1]).getByText("Cancelled")).toBeInTheDocument();
  });

  it("shows an empty state and disables export", async () => {
    vi.spyOn(api, "printHistory").mockResolvedValue({ enabled: true, jobs: [] });
    renderHistory();
    await screen.findByText(/No print jobs recorded yet/);
    expect(screen.getByRole("button", { name: "Export CSV" })).toBeDisabled();
  });
});
