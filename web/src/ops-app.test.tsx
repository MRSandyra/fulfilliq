// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, expect, it, vi } from "vitest";
import { OpsApp } from "./ops-app";

let root: Root;
let element: HTMLDivElement;
afterEach(async () => {
  if (root) await act(async () => root.unmount());
  element?.remove();
  sessionStorage.clear();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

const empty = () => ({
  schema_version: 1,
  snapshot_id: "0",
  ml_enabled: false,
  config: {
    store_id: "demo",
    source_id: "csv-v1",
    currency: "IDR",
    minor_units: 2,
    timezone: "Asia/Jakarta",
    dataset_kind: "synthetic",
    operators: ["a"],
    freshness_hours: 36,
    contract: "generic-order-csv-v1-provisional",
    ml_enabled: false,
  },
  orders: [],
  metrics: {
    total_orders: 0,
    eligible_deliveries: 0,
    late_deliveries: 0,
    late_rate: null,
    amount_minor: "0",
    known_amount_minor: "0",
    missing_amount_count: 0,
  },
  freshness: {
    source_as_of: null,
    imported_at: null,
    calculated_at: "2026-12-13T00:00:00Z",
    stale: true,
    limit_hours: 36,
  },
  quality: { last_import: null, rejected_imports: 0, pending_alerts: 0 },
});
async function mount(fetcher: ReturnType<typeof vi.fn>) {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  vi.stubGlobal("fetch", fetcher);
  sessionStorage.setItem("fulfilliq-local-key", "synthetic-component-test-key");
  element = document.createElement("div");
  document.body.append(element);
  root = createRoot(element);
  await act(async () => root.render(<OpsApp />));
}
it("submits the selected CSV with the registered token and shows reconciled receipt", async () => {
  const receipt = {
    schema_version: 1,
    import_id: "a".repeat(32),
    status: "committed",
    created_at: "2026-12-13T00:00:00Z",
    source_as_of: "2026-12-13T00:00:00Z",
    rows: 1,
    counts: { accepted: 1, duplicate: 0, rejected: 0, not_applied: 0 },
    ledger: [
      { file_index: 0, line: 2, end_line: 2, result: "accepted", reason: null },
    ],
  };
  const fetcher = vi.fn(
    async (path: string) =>
      new Response(
        JSON.stringify(
          path === "/api/me"
            ? { operator_id: "a" }
            : path === "/api/import"
              ? receipt
              : empty(),
        ),
        { status: 200 },
      ),
  );
  await mount(fetcher);
  const input = element.querySelector<HTMLInputElement>('input[type="file"]')!;
  const file = new File(["synthetic,fixture"], "synthetic.csv", {
    type: "text/csv",
  });
  Object.defineProperty(input, "files", { value: [file] });
  await act(async () =>
    input.dispatchEvent(new Event("change", { bubbles: true })),
  );
  await act(async () =>
    input
      .closest("form")!
      .dispatchEvent(new Event("submit", { bubbles: true, cancelable: true })),
  );
  const upload = fetcher.mock.calls.find(([path]) => path === "/api/import");
  expect(upload).toBeDefined();
  const init = (upload as unknown as [string, RequestInit])[1];
  expect(init.body).toBe(file);
  expect(init.headers).toMatchObject({
    Authorization: "Bearer synthetic-component-test-key",
    "Content-Type": "text/csv",
  });
  expect(element.textContent).toContain("Impor berhasil");
  expect(element.textContent).toContain("1 baris: 1 diterima");
});
it("shows a retryable service failure without inventing a usable snapshot", async () => {
  await mount(
    vi.fn(async (path: string) =>
      path === "/api/me"
        ? new Response(JSON.stringify({ operator_id: "a" }))
        : new Response("{}", { status: 503 }),
    ),
  );
  expect(element.querySelector('[role="alert"]')?.textContent).toContain(
    "HTTP 503",
  );
  expect(element.textContent).toContain("Coba muat ulang");
  expect(element.querySelector('input[type="file"]')).toBeNull();
});

it("restores durable quality after reload and downloads the full private ledger", async () => {
  const receipt = {
    schema_version: 1,
    import_id: "b".repeat(32),
    status: "rejected",
    created_at: "2026-12-13T00:00:00Z",
    source_as_of: null,
    rows: 1,
    counts: { accepted: 0, duplicate: 0, rejected: 1, not_applied: 0 },
    ledger: [
      {
        file_index: 0,
        line: 2,
        end_line: 2,
        result: "rejected",
        reason: "AMOUNT_INVALID_OR_EXCESS_PRECISION",
      },
    ],
  };
  const snapshot = {
    ...empty(),
    quality: { last_import: receipt, rejected_imports: 1, pending_alerts: 1 },
  };
  const download = vi.fn();
  const create = vi.fn(() => "blob:synthetic-ledger");
  vi.stubGlobal(
    "URL",
    class extends URL {
      static createObjectURL = create;
      static revokeObjectURL = vi.fn();
    },
  );
  vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(download);
  const fetcher = vi.fn(
    async (path: string) =>
      new Response(
        JSON.stringify(
          path === "/api/me"
            ? { operator_id: "a" }
            : path.startsWith("/api/imports/")
              ? receipt
              : snapshot,
        ),
      ),
  );
  await mount(fetcher);
  expect(element.textContent).toContain("1 impor ditolak");
  expect(element.textContent).toContain(
    "Impor ditolak; dataset sebelumnya dipertahankan",
  );
  const button = [...element.querySelectorAll("button")].find((b) =>
    b.textContent?.startsWith("Unduh ledger"),
  )!;
  await act(async () => button.click());
  expect(
    fetcher.mock.calls.some(
      ([path]) => path === "/api/imports/" + receipt.import_id,
    ),
  ).toBe(true);
  expect(create).toHaveBeenCalledOnce();
  expect(download).toHaveBeenCalledOnce();
});
