import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { api, type FileDetailsResponse } from "@/lib/api";
import { FileDetailDialog } from "./FileDetailDialog";

const file = { filename: "xyz.ctb", path: "xyz.ctb", can_be_printed: true };

function detailsWith(layer_count: number): FileDetailsResponse {
  return {
    filename: "xyz.ctb",
    path: "xyz.ctb",
    bed_size_mm: [143.43, 89.6, 175],
    height_mm: 5.5,
    layer_count,
    layer_height_mm: 0.05,
    resolution: [4098, 2560],
    print_time_secs: 872,
  };
}

function renderDialog() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  const dialog = (open: boolean) => (
    <QueryClientProvider client={client}>
      <MemoryRouter>
        <FileDetailDialog file={file} open={open} onOpenChange={() => {}} />
      </MemoryRouter>
    </QueryClientProvider>
  );
  const { rerender } = render(dialog(true));
  return { setOpen: (open: boolean) => rerender(dialog(open)) };
}

describe("FileDetailDialog preview", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
  });

  it("loads a new image when the file was replaced under the same name", async () => {
    const now = vi.spyOn(Date, "now").mockReturnValue(1000);
    const fileDetails = vi
      .spyOn(api, "fileDetails")
      .mockResolvedValue(detailsWith(110));
    const { setOpen } = renderDialog();
    await screen.findByText("110");
    const oldUrl = screen.getByAltText("Layer preview").getAttribute("src");

    setOpen(false);
    now.mockReturnValue(2000);
    fileDetails.mockResolvedValue(detailsWith(220));
    setOpen(true);

    await screen.findByText("220");
    expect(screen.getByAltText("Layer preview")).not.toHaveAttribute(
      "src",
      oldUrl,
    );
  });

  it("hides a preview that fails to load", async () => {
    vi.spyOn(api, "fileDetails").mockResolvedValue(detailsWith(110));
    renderDialog();
    const image = await screen.findByAltText("Layer preview");

    fireEvent.error(image);

    expect(image).not.toBeVisible();
  });

  it("requests no preview when the file can't be read", async () => {
    const fileDetails = vi
      .spyOn(api, "fileDetails")
      .mockRejectedValue(new Error("API error: 500"));
    renderDialog();

    await waitFor(() => expect(fileDetails).toHaveBeenCalled());
    expect(screen.queryByAltText("Layer preview")).not.toBeInTheDocument();
  });
});
