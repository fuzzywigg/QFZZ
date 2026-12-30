import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import RequestTrack from "@/components/RequestTrack";

describe("RequestTrack", () => {
  beforeEach(() => {
    vi.stubGlobal("fetch", vi.fn());
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("rejects a query-string bypass without calling the API", async () => {
    const user = userEvent.setup();
    render(<RequestTrack />);

    await user.type(
      screen.getByPlaceholderText(/Paste URL/),
      "https://example.invalid/?q=archive.org",
    );
    await user.click(screen.getByRole("button", { name: "Queue" }));

    expect(
      screen.getByText(/URL blocked. Only trusted public domain sources/),
    ).toBeInTheDocument();
    expect(fetch).not.toHaveBeenCalled();
  });

  it("posts an allowlisted URL to the configured API base", async () => {
    const user = userEvent.setup();
    vi.mocked(fetch).mockResolvedValue({
      ok: true,
      json: async () => ({}),
    } as Response);

    render(<RequestTrack />);
    await user.type(
      screen.getByPlaceholderText(/Paste URL/),
      "https://archive.org/details/demo",
    );
    await user.click(screen.getByRole("button", { name: "Queue" }));

    await waitFor(() => {
      expect(screen.getByText("Track queued successfully!")).toBeInTheDocument();
    });
    expect(fetch).toHaveBeenCalledWith(
      "http://localhost:8000/request",
      expect.objectContaining({
        method: "POST",
        body: JSON.stringify({ url: "https://archive.org/details/demo" }),
      }),
    );
  });
});
