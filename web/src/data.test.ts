import { afterEach, describe, expect, it, vi } from "vitest";
import { loadDashboard } from "./data";
import { brl, pct } from "./math";

async function mockSnapshot(mode = "valid") {
  const group = {
    orders_placed: 1,
    eligible_delivered_orders: 1,
    late_delivered_orders: 0,
    late_delivery_rate: 0,
  };
  const payload: Record<string, unknown> = {
    "manifest.json": {
      schema_version: 1,
      dataset_mode: "synthetic",
      source_name: "Synthetic FulfillIQ fixtures",
      source_url: "https://www.kaggle.com/datasets/olistbr/brazilian-ecommerce",
      source_period: "synthetic",
      generated_at_utc: "2026-12-13T00:00:00Z",
      source_system: "duckdb-local",
      model_version: null,
      files: [],
    },
    "overview.json": {
      total_orders: 1,
      eligible_delivered_orders: 1,
      late_delivered_orders: 0,
      late_delivery_rate: 0,
      gmv_brl: 12.34,
      undelivered_orders: 0,
    },
    "sla_daily.json": [{ ...group, purchase_date: "2026-12-01" }],
    "sla_regions.json": [{ ...group, customer_state: "SP" }],
    "sla_categories.json": [{ ...group, product_category_primary: "test" }],
    "quality.json": {
      label_coverage: 1,
      quarantined_batches: 0,
      duplicate_batches: 0,
      orphan_outcomes: 0,
      definition: "historical",
    },
    "risk_summary.json": { model_available: false },
  };
  if (mode === "empty-schema") payload["overview.json"] = {};
  if (mode === "mixed")
    payload["quality.json"] = {
      ...(payload["quality.json"] as object),
      label_coverage: 0,
    };
  const contents = Object.fromEntries(
    Object.entries(payload).map(([name, value]) => [
      name,
      JSON.stringify(value),
    ]),
  );
  const hashes: Record<string, string> = {};
  for (const [name, body] of Object.entries(contents)) {
    hashes[name] = Array.from(
      new Uint8Array(
        await crypto.subtle.digest("SHA-256", new TextEncoder().encode(body)),
      ),
      (v) => v.toString(16).padStart(2, "0"),
    ).join("");
  }
  const id = "a".repeat(64);
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string) => {
      if (url === "/data/current.json")
        return new Response(
          JSON.stringify({
            snapshot_id: id,
            snapshot_path: `snapshots/${id}`,
            sha256: hashes,
          }),
        );
      const name = url.split("/").at(-1)!;
      if (
        (mode === "risk-503" && name === "risk_summary.json") ||
        (mode === "core-503" && name === "overview.json")
      )
        return new Response("unavailable", { status: 503 });
      if (mode === "offline") throw new TypeError("network offline");
      if (mode === "bad-hash" && name === "overview.json")
        return new Response("{}");
      if (mode === "invalid-json" && name === "overview.json")
        return new Response("{broken");
      return new Response(contents[name]);
    }),
  );
}
afterEach(() => vi.unstubAllGlobals());
describe("historical snapshots and optional ML", () => {
  it("loads one hash-verified snapshot", async () => {
    await mockSnapshot();
    expect((await loadDashboard())[1].total_orders).toBe(1);
  });
  it("keeps historical functions available when optional ML fails", async () => {
    await mockSnapshot("risk-503");
    const data = await loadDashboard();
    expect(data[1].gmv_brl).toBe(12.34);
    expect(data[6].model_available).toBe(false);
  });
  it.each([
    "empty-schema",
    "mixed",
    "core-503",
    "offline",
    "bad-hash",
    "invalid-json",
  ])("rejects %s without silently showing zero", async (mode) => {
    await mockSnapshot(mode);
    await expect(loadDashboard()).rejects.toThrow();
  });
  it("never formats unknown amounts or percentages as zero", () => {
    expect(brl(null)).toBe("N/A");
    expect(pct(null)).toBe("N/A");
  });
});
