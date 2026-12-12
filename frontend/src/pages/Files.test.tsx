import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  act,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { toast } from "@/components/ui/sonner";
import { api } from "@/lib/api";
import Files from "./Files";

function renderFiles() {
  const { container } = render(
    <QueryClientProvider client={new QueryClient()}>
      <MemoryRouter>
        <Files />
      </MemoryRouter>
    </QueryClientProvider>,
  );
  return container.querySelector<HTMLInputElement>('input[type="file"]')!;
}

/** Picks a file, and returns a spy that sees the input being cleared. */
function pickFile(input: HTMLInputElement, ...files: File[]) {
  const setValue = vi.fn();
  Object.defineProperty(input, "files", { value: files, configurable: true });
  Object.defineProperty(input, "value", {
    get: () => "",
    set: setValue,
    configurable: true,
  });
  fireEvent.change(input);
  return setValue;
}

describe("Files upload", () => {
  const file = new File(["model"], "xyz.ctb");

  beforeEach(() => {
    vi.restoreAllMocks();
    vi.spyOn(api, "listFiles").mockResolvedValue({
      files: [],
      directories: [],
    });
  });

  it("uploads to the current folder and refreshes the list", async () => {
    const upload = vi.spyOn(api, "uploadFile").mockResolvedValue();
    const input = renderFiles();
    await screen.findByText(/No files found/);

    const cleared = pickFile(input, file);

    await waitFor(() => expect(api.listFiles).toHaveBeenCalledTimes(2));
    expect(upload).toHaveBeenCalledWith(file, ".", expect.any(Function));
    expect(cleared).toHaveBeenCalledWith("");
  });

  it("shows transfer progress, saving, and successful completion", async () => {
    let progress: Parameters<typeof api.uploadFile>[2];
    let finish!: () => void;
    vi.spyOn(api, "uploadFile").mockImplementation((_file, _path, callback) => {
      progress = callback;
      return new Promise<void>((resolve) => {
        finish = resolve;
      });
    });
    const input = renderFiles();
    pickFile(input, file);
    await screen.findByText("0%");
    expect(screen.getByRole("button", { name: "Uploading…" })).toBeDisabled();

    act(() => progress?.(1, 2, false));
    expect(screen.getByText("50%")).toBeInTheDocument();
    act(() => progress?.(2, 2, true));
    expect(screen.getByText(/waiting for the Pi to save/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Saving…" })).toBeDisabled();

    await act(async () => finish());
    await screen.findByText("Upload complete — file saved.");
    expect(screen.getByRole("button", { name: "Upload" })).toBeEnabled();
  });

  it("does nothing when the file picker is cancelled", () => {
    const upload = vi.spyOn(api, "uploadFile").mockResolvedValue();

    pickFile(renderFiles());

    expect(upload).not.toHaveBeenCalled();
  });

  it("reports a failed upload and lets the same file be picked again", async () => {
    vi.spyOn(api, "uploadFile").mockRejectedValue(
      new Error("Upload failed: 500"),
    );
    const error = vi.spyOn(toast, "error");
    const input = renderFiles();

    const cleared = pickFile(input, file);

    await waitFor(() =>
      expect(error).toHaveBeenCalledWith("Could not upload xyz.ctb", {
        description: "Upload failed: 500",
      }),
    );
    expect(cleared).toHaveBeenCalledWith("");
    expect(screen.getByRole("button", { name: "Upload" })).toBeEnabled();
  });
});
