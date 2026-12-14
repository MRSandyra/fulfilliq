import { describe, expect, it } from "vitest";
import { StateSchema, formatMinor, staleNow } from "./ops-schema";

function fixture() {
  return {
    schema_version: 1,
    snapshot_id: "1",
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
    orders: [
      {
        order_id: "one",
        revision: 1,
        status: "shipped",
        ordered_at: "2026-12-01T00:00:00Z",
        promised_date: "2026-12-05",
        delivered_date: null,
        amount_minor: 1234,
        updated_at: "2026-12-02T00:00:00Z",
        handling_revision: 0,
        handling_status: "untouched",
        assignee: null,
        changed_at: null,
        priority: 0,
        reasons: ["OVERDUE"],
        issues: [],
        overdue: true,
      },
    ],
    metrics: {
      total_orders: 1,
      eligible_deliveries: 0,
      late_deliveries: 0,
      late_rate: null,
      amount_minor: "1234",
      known_amount_minor: "1234",
      missing_amount_count: 0,
    },
    freshness: {
      source_as_of: "2026-12-13T00:00:00Z",
      imported_at: "2026-12-13T00:00:00Z",
      calculated_at: "2026-12-13T00:00:00Z",
      stale: false,
      limit_hours: 36,
    },
    quality: { last_import: null, rejected_imports: 0, pending_alerts: 0 },
  };
}
describe("private operational response contract", () => {
  it("validates all identities, exact money and unlabeled active orders", () => {
    expect(StateSchema.parse(fixture()).metrics.late_rate).toBeNull();
  });
  it("rejects empty, duplicate, mixed and non-finite responses", () => {
    expect(() => StateSchema.parse({})).toThrow();
    const duplicate = fixture();
    duplicate.orders.push(duplicate.orders[0]);
    expect(() => StateSchema.parse(duplicate)).toThrow();
    const mixed = fixture();
    mixed.metrics.total_orders = 999;
    expect(() => StateSchema.parse(mixed)).toThrow();
    const nonFinite = fixture();
    nonFinite.orders[0].amount_minor = Infinity;
    expect(() => StateSchema.parse(nonFinite)).toThrow();
  });
  it("formats unknown as unknown and arbitrary-size decimal totals exactly", () => {
    expect(formatMinor(null, "IDR", 2)).toBe("Tidak diketahui");
    expect(formatMinor("900719925474099199", "IDR", 2)).toBe(
      "IDR 9.007.199.254.740.991,99",
    );
  });
  it("ages a previously fresh snapshot without refetching", () => {
    const state = StateSchema.parse(fixture());
    expect(staleNow(state, Date.parse("2026-12-13T01:00:00Z"))).toBe(false);
    expect(staleNow(state, Date.parse("2026-12-15T00:00:00Z"))).toBe(true);
  });
});
