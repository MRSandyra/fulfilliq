import { z } from "zod";
import type { Group, Manifest, Overview, Quality } from "./types";

const count = z.number().int().nonnegative().safe();
const rate = z.number().min(0).max(1).nullable();
const OverviewSchema = z
  .object({
    total_orders: count,
    eligible_delivered_orders: count,
    late_delivered_orders: count,
    late_delivery_rate: rate,
    gmv_brl: z.number().nonnegative().finite().nullable(),
    undelivered_orders: count,
  })
  .strict()
  .superRefine((v, c) => {
    if (
      v.late_delivered_orders > v.eligible_delivered_orders ||
      v.eligible_delivered_orders > v.total_orders ||
      v.undelivered_orders !== v.total_orders - v.eligible_delivered_orders ||
      v.late_delivery_rate !==
        (v.eligible_delivered_orders
          ? v.late_delivered_orders / v.eligible_delivered_orders
          : null)
    )
      c.addIssue({
        code: "custom",
        message: "Historical denominator mismatch",
      });
  });
const ManifestSchema = z.object({
  schema_version: z.literal(1),
  dataset_mode: z.enum(["synthetic", "local"]),
  source_name: z.string(),
  source_url: z.literal(
    "https://www.kaggle.com/datasets/olistbr/brazilian-ecommerce",
  ),
  source_period: z.string(),
  generated_at_utc: z.string().datetime({ offset: true }),
  source_system: z.string(),
  model_version: z.string().nullable(),
  files: z.array(z.string()),
});
const GroupSchema = z
  .object({
    customer_state: z.string().optional(),
    product_category_primary: z.string().optional(),
    purchase_date: z.string().optional(),
    orders_placed: count,
    eligible_delivered_orders: count,
    late_delivered_orders: count,
    late_delivery_rate: rate,
    gmv_brl: z.number().finite().nonnegative().optional(),
  })
  .strict()
  .superRefine((v, c) => {
    if (
      v.late_delivered_orders > v.eligible_delivered_orders ||
      v.eligible_delivered_orders > v.orders_placed ||
      v.late_delivery_rate !==
        (v.eligible_delivered_orders
          ? v.late_delivered_orders / v.eligible_delivered_orders
          : null)
    )
      c.addIssue({ code: "custom", message: "Group denominator mismatch" });
  });
const QualitySchema = z.object({
  label_coverage: rate,
  quarantined_batches: count,
  duplicate_batches: count,
  orphan_outcomes: count,
  definition: z.string(),
  source_reconciliation: z
    .object({
      source_orders: count,
      rejected_orders: count,
      placed_events: count,
    })
    .nullable()
    .optional(),
});
const Pointer = z
  .object({
    snapshot_id: z.string().regex(/^[a-f0-9]{64}$/),
    snapshot_path: z.string(),
    sha256: z.record(z.string(), z.string().regex(/^[a-f0-9]{64}$/)),
  })
  .superRefine((v, c) => {
    if (
      v.snapshot_path !== `snapshots/${v.snapshot_id}` ||
      Object.keys(v.sha256).some((n) => !/^\w+\.json$/.test(n))
    )
      c.addIssue({ code: "custom", message: "Invalid snapshot pointer" });
  });
const filenames = [
  "manifest.json",
  "overview.json",
  "sla_daily.json",
  "sla_regions.json",
  "sla_categories.json",
  "quality.json",
];
const optionalRisk = {
  model_available: false,
  message: "ML is OFF. Operational priorities use transparent rules.",
};

async function fetchJson(url: string, hash?: string): Promise<unknown> {
  const response = await fetch(url, {
    cache: "no-store",
    signal: AbortSignal.timeout(15000),
  });
  if (!response.ok)
    throw new Error(`Could not load ${url}. Rebuild the snapshot and retry.`);
  const bytes = await response.arrayBuffer();
  if (hash) {
    const actual = Array.from(
      new Uint8Array(await crypto.subtle.digest("SHA-256", bytes)),
      (b) => b.toString(16).padStart(2, "0"),
    ).join("");
    if (actual !== hash)
      throw new Error(
        "Snapshot file hash mismatch. Retry after publication completes.",
      );
  }
  return JSON.parse(new TextDecoder("utf-8", { fatal: true }).decode(bytes));
}

export async function loadDashboard(): Promise<
  [
    Manifest,
    Overview,
    Group[],
    Group[],
    Group[],
    Quality,
    Record<string, unknown>,
  ]
> {
  const pointer = Pointer.parse(await fetchJson("/data/current.json"));
  if (filenames.some((name) => !pointer.sha256[name]))
    throw new Error("Snapshot is missing a required aggregate.");
  const root = `/data/${pointer.snapshot_path}/`;
  const values = await Promise.all(
    filenames.map((name) => fetchJson(root + name, pointer.sha256[name])),
  );
  const manifest = ManifestSchema.parse(values[0]);
  const overview = OverviewSchema.parse(values[1]);
  const groups = values.slice(2, 5).map((v) => z.array(GroupSchema).parse(v));
  const quality = QualitySchema.parse(values[5]);
  if (
    quality.label_coverage !==
    (overview.total_orders
      ? overview.eligible_delivered_orders / overview.total_orders
      : null)
  )
    throw new Error("Label coverage does not match this snapshot.");
  for (const rows of groups.slice(0, 2)) {
    if (rows.reduce((n, r) => n + r.orders_placed, 0) !== overview.total_orders)
      throw new Error("Aggregate order totals do not match this snapshot.");
  }
  // Optional ML can never turn a healthy historical export into an outage.
  let risk: Record<string, unknown> = optionalRisk;
  if (pointer.sha256["risk_summary.json"]) {
    try {
      const result = z
        .object({
          model_available: z.literal(false),
          message: z.string().optional(),
        })
        .parse(
          await fetchJson(
            root + "risk_summary.json",
            pointer.sha256["risk_summary.json"],
          ),
        );
      risk = { ...optionalRisk, ...result };
    } catch {
      risk = {
        model_available: false,
        message:
          "Optional ML summary unavailable. Historical metrics remain available.",
      };
    }
  }
  return [manifest, overview, groups[0], groups[1], groups[2], quality, risk];
}
