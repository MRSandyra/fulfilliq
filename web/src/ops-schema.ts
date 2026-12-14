import { z } from "zod";

const count = z.number().int().nonnegative().safe();
const money = z.string().regex(/^\d+$/);
const iso = z.string().datetime({ offset: true });
const day = z
  .string()
  .regex(/^\d{4}-\d{2}-\d{2}$/)
  .refine(
    (v) =>
      Number.isFinite(Date.parse(v)) &&
      new Date(v).toISOString().slice(0, 10) === v,
  )
  .nullable();
export const Shipping = z.enum([
  "new",
  "processing",
  "shipped",
  "delivered",
  "canceled",
]);
export const Handling = z.enum(["untouched", "in_progress", "done"]);
const Event = z.object({
  order_id: z.string().min(1).max(128),
  revision: count.positive(),
  status: Shipping,
  ordered_at: iso.nullable(),
  promised_date: day,
  delivered_date: day,
  amount_minor: count.nullable(),
  updated_at: iso,
});
const Order = Event.extend({
  handling_revision: count,
  handling_status: Handling,
  assignee: z.string().nullable(),
  changed_at: iso.nullable(),
  priority: count.max(4),
  reasons: z.array(z.string()),
  issues: z.array(z.string()),
  overdue: z.boolean(),
}).strict();
export const Ledger = z.object({
  file_index: count,
  line: count.positive(),
  end_line: count.positive(),
  order_id: z.string().optional(),
  revision: count.optional(),
  result: z.enum(["accepted", "duplicate", "rejected", "not_applied"]),
  reason: z.string().nullable().optional(),
});
export const ImportReport = z
  .object({
    schema_version: z.literal(1),
    import_id: z.string(),
    status: z.enum(["committed", "rejected"]),
    created_at: iso,
    source_as_of: iso.nullable().optional(),
    rows: count,
    ledger: z.array(Ledger),
    counts: z.object({
      accepted: count,
      duplicate: count,
      rejected: count,
      not_applied: count,
    }),
    ledger_truncated: z.boolean().optional(),
  })
  .superRefine((r, c) => {
    if (Object.values(r.counts).reduce((a, b) => a + b, 0) !== r.rows)
      c.addIssue({
        code: "custom",
        message: "Rekonsiliasi baris impor tidak cocok",
      });
    if (
      !r.ledger_truncated &&
      (r.ledger.length !== r.rows ||
        Object.entries(r.counts).some(
          ([key, value]) =>
            r.ledger.filter((e) => e.result === key).length !== value,
        ))
    )
      c.addIssue({
        code: "custom",
        message: "Ledger impor tidak lengkap atau bercampur",
      });
  });
export const StateSchema = z
  .object({
    schema_version: z.literal(1),
    snapshot_id: z.string().regex(/^\d+$/),
    ml_enabled: z.literal(false),
    config: z.object({
      store_id: z.string(),
      source_id: z.string(),
      currency: z.string().regex(/^[A-Z]{3}$/),
      minor_units: count.max(4),
      timezone: z.string().refine((v) => {
        try {
          new Intl.DateTimeFormat("id-ID", { timeZone: v });
          return true;
        } catch {
          return false;
        }
      }),
      dataset_kind: z.enum(["synthetic", "operational"]),
      operators: z.array(z.string()).min(1).max(5),
      freshness_hours: count,
      contract: z.literal("generic-order-csv-v1-provisional"),
      ml_enabled: z.literal(false),
    }),
    orders: z.array(Order),
    metrics: z.object({
      total_orders: count,
      eligible_deliveries: count,
      late_deliveries: count,
      late_rate: z.number().min(0).max(1).nullable(),
      amount_minor: money.nullable(),
      known_amount_minor: money,
      missing_amount_count: count,
    }),
    freshness: z.object({
      source_as_of: iso.nullable(),
      imported_at: iso.nullable(),
      calculated_at: iso,
      stale: z.boolean(),
      limit_hours: count,
    }),
    quality: z.object({
      last_import: ImportReport.nullable(),
      rejected_imports: count,
      pending_alerts: count,
    }),
  })
  .superRefine((s, c) => {
    const ids = new Set(s.orders.map((o) => o.order_id));
    const eligible = s.orders.filter(
      (o) => o.status === "delivered" && o.delivered_date && o.promised_date,
    );
    const late = eligible.filter((o) => o.delivered_date! > o.promised_date!);
    const missing = s.orders.filter((o) => o.amount_minor === null).length;
    const sum = s.orders
      .reduce((n, o) => n + BigInt(o.amount_minor ?? 0), 0n)
      .toString();
    if (
      ids.size !== s.orders.length ||
      s.metrics.total_orders !== s.orders.length ||
      s.metrics.eligible_deliveries !== eligible.length ||
      s.metrics.late_deliveries !== late.length ||
      s.metrics.late_rate !==
        (eligible.length ? late.length / eligible.length : null) ||
      s.metrics.missing_amount_count !== missing ||
      s.metrics.known_amount_minor !== sum ||
      s.metrics.amount_minor !== (missing ? null : sum)
    )
      c.addIssue({
        code: "custom",
        message:
          "Snapshot tidak konsisten: identitas, uang, atau denominator tidak cocok",
      });
  });
export type OpsState = z.infer<typeof StateSchema>;
export type OpsOrder = OpsState["orders"][number];
export type Report = z.infer<typeof ImportReport>;
export const DetailSchema = z
  .object({
    order: z.object({
      order_id: z.string(),
      body: z.string(),
      handling_revision: count,
      handling_status: Handling,
      assignee: z.string().nullable(),
      changed_at: iso.nullable(),
    }),
    actions: z.array(
      z.object({
        id: count,
        order_id: z.string(),
        actor: z.string(),
        created_at: iso,
        body: z.object({
          handling_status: Handling,
          assignee: z.string().nullable(),
          note: z.string(),
          previous_status: Handling,
          previous_assignee: z.string().nullable(),
          revision: count,
        }),
      }),
    ),
    versions: z.array(Event).min(1),
  })
  .superRefine((d, c) => {
    const latest = d.versions.at(-1)!;
    const body = Event.safeParse(
      (() => {
        try {
          return JSON.parse(d.order.body);
        } catch {
          return null;
        }
      })(),
    );
    if (
      !body.success ||
      JSON.stringify(body.data) !== JSON.stringify(latest) ||
      d.versions.some(
        (v, i) =>
          v.order_id !== d.order.order_id ||
          (i > 0 && v.revision <= d.versions[i - 1].revision),
      ) ||
      d.actions.length !== d.order.handling_revision ||
      d.actions.some(
        (a, i) => a.order_id !== d.order.order_id || a.body.revision !== i + 1,
      )
    )
      c.addIssue({
        code: "custom",
        message: "Detail, versi, atau audit trail tidak konsisten",
      });
  });
export type OrderDetail = z.infer<typeof DetailSchema>;

export function formatMinor(
  value: string | number | null,
  currency: string,
  precision: number,
) {
  if (value === null) return "Tidak diketahui";
  const amount = BigInt(value),
    scale = 10n ** BigInt(precision);
  const whole = new Intl.NumberFormat("id-ID").format(amount / scale);
  return `${currency} ${whole}${precision ? "," + (amount % scale).toString().padStart(precision, "0") : ""}`;
}

export function staleNow(state: OpsState, now = Date.now()) {
  return (
    state.freshness.stale ||
    [state.freshness.source_as_of, state.freshness.imported_at].some(
      (t) => !t || now - Date.parse(t) > state.freshness.limit_hours * 3600000,
    )
  );
}
