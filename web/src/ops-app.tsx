import { useCallback, useEffect, useRef, useState } from "react";
import {
  AlertTriangle,
  ClipboardList,
  LogOut,
  RefreshCw,
  Route,
} from "lucide-react";
import { z } from "zod";
import {
  DetailSchema,
  Handling,
  ImportReport,
  StateSchema,
  formatMinor,
  staleNow,
  type OpsOrder,
  type OpsState,
  type OrderDetail,
  type Report,
} from "./ops-schema";
import "./ops.css";

const reasonLabels: Record<string, string> = {
  OVERDUE: "Melewati janji kirim",
  DEADLINE_WITHIN_ONE_DAY: "Janji hari ini / besok",
  INCOMPLETE_DATA: "Data belum lengkap",
  ACTIVE: "Pesanan aktif",
  TERMINAL: "Status pengiriman terminal",
};
const handlingLabels = {
  untouched: "Belum ditangani",
  in_progress: "Sedang ditangani",
  done: "Selesai ditangani",
};
const shippingLabels = {
  new: "Baru",
  processing: "Diproses",
  shipped: "Dikirim",
  delivered: "Terkirim",
  canceled: "Dibatalkan",
};
const message = (e: unknown) =>
  e instanceof Error
    ? e.message
    : "Permintaan gagal. Muat ulang sebelum mengulang tindakan.";
const time = (value: string | null, timezone: string) =>
  value
    ? new Intl.DateTimeFormat("id-ID", {
        dateStyle: "medium",
        timeStyle: "short",
        timeZone: timezone,
      }).format(new Date(value))
    : "Belum tersedia";

export function OpsApp() {
  const [token, setToken] = useState(
    () => sessionStorage.getItem("fulfilliq-local-key") ?? "",
  );
  const [key, setKey] = useState("");
  const [operator, setOperator] = useState("");
  const [state, setState] = useState<OpsState | null>(null),
    [error, setError] = useState<string | null>(null),
    [busy, setBusy] = useState(false);
  const [report, setReport] = useState<Report | null>(null),
    [file, setFile] = useState<File | null>(null);
  const [selected, setSelected] = useState<OpsOrder | null>(null),
    [detail, setDetail] = useState<OrderDetail | null>(null);
  const [handling, setHandling] =
      useState<z.infer<typeof Handling>>("untouched"),
    [assignee, setAssignee] = useState(""),
    [note, setNote] = useState("");
  const [query, setQuery] = useState(""),
    [filter, setFilter] = useState("attention"),
    [page, setPage] = useState(0),
    [tick, setTick] = useState(Date.now());
  const [saved, setSaved] = useState<string | null>(null);
  const detailHeading = useRef<HTMLHeadingElement>(null);
  const request = useCallback(
    async (path: string, init: RequestInit = {}, timeout = 15000) => {
      let response: Response;
      try {
        response = await fetch(path, {
          ...init,
          headers: { ...init.headers, Authorization: `Bearer ${token}` },
          cache: "no-store",
          signal: AbortSignal.timeout(timeout),
        });
      } catch {
        throw new Error(
          "Koneksi terputus atau batas waktu tercapai. Periksa hasil dengan Muat ulang sebelum mengulang tindakan; impor identik aman diulang.",
        );
      }
      const body: unknown = await response.json().catch(() => {
        throw new Error(
          "Respons bukan JSON yang valid. Coba Muat ulang atau periksa layanan lokal.",
        );
      });
      if (response.status === 401) {
        sessionStorage.removeItem("fulfilliq-local-key");
        setToken("");
        setState(null);
        setDetail(null);
        setSelected(null);
        throw new Error(
          "Kunci akses tidak berlaku atau telah dicabut. Masuk kembali dengan kunci terdaftar.",
        );
      }
      if (!response.ok) {
        const failure = z
          .object({
            error: z.string(),
            report: ImportReport.nullable().optional(),
          })
          .safeParse(body);
        if (failure.success) {
          if (failure.data.report) setReport(failure.data.report);
          throw new Error(
            failure.data.error === "CONCURRENT_UPDATE_REFRESH_REQUIRED"
              ? "Pesanan telah diubah operator lain. Catatan Anda belum disimpan. Buka ulang detail terbaru sebelum menyimpan."
              : failure.data.error,
          );
        }
        throw new Error(
          `Layanan gagal (HTTP ${response.status}). Coba lagi setelah memuat data terbaru.`,
        );
      }
      return body;
    },
    [token],
  );
  const refresh = useCallback(async () => {
    try {
      setError(null);
      const next = StateSchema.parse(await request("/api/state"));
      setState(next);
      setReport(next.quality.last_import);
    } catch (e) {
      setError(
        e instanceof z.ZodError
          ? "Schema atau invariant snapshot tidak cocok. Data sebelumnya belum boleh dipakai untuk tindakan; coba Muat ulang."
          : message(e),
      );
    }
  }, [request]);
  useEffect(() => {
    if (!token) return;
    request("/api/me")
      .then((v) =>
        setOperator(z.object({ operator_id: z.string() }).parse(v).operator_id),
      )
      .then(refresh)
      .catch((e) => setError(message(e)));
  }, [token, request, refresh]);
  useEffect(() => {
    const timer = setInterval(() => setTick(Date.now()), 30000);
    return () => clearInterval(timer);
  }, []);
  const openOrder = async (order: OpsOrder) => {
    try {
      setError(null);
      setSaved(null);
      const info = DetailSchema.parse(
        await request(`/api/orders/${encodeURIComponent(order.order_id)}`),
      );
      if (
        info.order.order_id !== order.order_id ||
        info.actions.some((a) => a.order_id !== order.order_id) ||
        info.versions.some((v) => v.order_id !== order.order_id)
      )
        throw new Error(
          "Identitas detail pesanan tidak cocok; tindakan diblokir.",
        );
      setSelected({
        ...order,
        ...info.versions.at(-1),
        handling_revision: info.order.handling_revision,
        handling_status: info.order.handling_status,
        assignee: info.order.assignee,
      });
      setDetail(info);
      setHandling(info.order.handling_status);
      setAssignee(info.order.assignee ?? "");
      setNote("");
      requestAnimationFrame(() => detailHeading.current?.focus());
    } catch (e) {
      setError(message(e));
    }
  };
  const importFile = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!file) return;
    if (file.size > 50 * 1024 * 1024) {
      setError(
        "Berkas melebihi batas 50 MiB. Dataset sebelumnya dipertahankan.",
      );
      return;
    }
    setBusy(true);
    setError(null);
    setReport(null);
    try {
      const receipt = ImportReport.parse(
        await request(
          "/api/import",
          {
            method: "POST",
            headers: { "Content-Type": "text/csv" },
            body: file,
          },
          320000,
        ),
      );
      setSelected(null);
      setDetail(null);
      await refresh();
      setReport(receipt);
    } catch (err) {
      setError(message(err));
    } finally {
      setBusy(false);
    }
  };
  const downloadLedger = async () => {
    if (!report) return;
    setBusy(true);
    try {
      const full = ImportReport.parse(
        await request(`/api/imports/${report.import_id}`),
      );
      const url = URL.createObjectURL(
        new Blob([JSON.stringify(full, null, 2)], { type: "application/json" }),
      );
      const link = document.createElement("a");
      link.href = url;
      link.download = `fulfilliq-ledger-${full.import_id}.json`;
      link.click();
      URL.revokeObjectURL(url);
    } catch (e) {
      setError(message(e));
    } finally {
      setBusy(false);
    }
  };
  const save = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!selected || busy || error) return;
    setBusy(true);
    setSaved(null);
    try {
      await request(`/api/actions/${encodeURIComponent(selected.order_id)}`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          expected_revision: selected.handling_revision,
          expected_source_revision: selected.revision,
          status: handling,
          assignee: assignee || null,
          note,
        }),
      });
      await refresh();
      await openOrder(selected);
      setSaved("Tindakan tersimpan pada pesanan ini.");
    } catch (err) {
      setError(message(err));
    } finally {
      setBusy(false);
    }
  };
  const logout = async () => {
    try {
      await request("/api/logout", { method: "POST" });
    } finally {
      sessionStorage.removeItem("fulfilliq-local-key");
      setToken("");
      setState(null);
      setSelected(null);
      setDetail(null);
      setOperator("");
    }
  };
  if (!token)
    return (
      <main className="ops-login">
        <Route size={32} />
        <h1>FulfillIQ · Operasional lokal</h1>
        <p>
          Kontrak CSV provisional. Kompatibilitas toko nyata dan UAT belum
          terverifikasi. ML dinonaktifkan.
        </p>
        {error && (
          <p role="alert" className="ops-error">
            {error}
          </p>
        )}
        <form
          onSubmit={(e) => {
            e.preventDefault();
            sessionStorage.setItem("fulfilliq-local-key", key);
            setToken(key);
            setKey("");
            setError(null);
          }}
        >
          <label>
            Kunci akses operator terdaftar
            <input
              type="password"
              value={key}
              onChange={(e) => setKey(e.target.value)}
              autoComplete="off"
              required
            />
          </label>
          <button type="submit">Buka workspace</button>
        </form>
        <p>
          Kunci lokal tersedia dari administrator workspace. Nama yang diketik
          bebas tidak digunakan sebagai autentikasi. Layanan ini hanya untuk
          pengembangan loopback.
        </p>
      </main>
    );
  const visible =
    state?.orders.filter(
      (o) =>
        (filter === "all" ||
          (o.priority < 4 && o.handling_status !== "done")) &&
        o.order_id.toLowerCase().includes(query.toLowerCase()),
    ) ?? [];
  const stale = state ? staleNow(state, tick) : true;
  return (
    <main className="ops-shell">
      <header className="ops-header">
        <div className="ops-brand">
          <ClipboardList />
          <h1>Workspace pengiriman</h1>
        </div>
        <div className="ops-header-actions">
          <span>Operator: {operator || "memeriksa akses…"}</span>
          <button onClick={refresh} disabled={busy}>
            <RefreshCw size={16} /> Muat ulang
          </button>
          <button onClick={logout}>
            <LogOut size={16} /> Keluar & cabut kunci
          </button>
        </div>
      </header>
      <p className="ops-scope">
        {state?.config.dataset_kind === "synthetic" ? "DATA SINTETIS · " : ""}
        Kontrak provisional · pengembangan loopback · ML OFF · belum siap untuk
        pilot toko nyata.
      </p>
      {error && (
        <div className="ops-error" role="alert">
          <AlertTriangle size={18} />
          <p>{error}</p>
          <button onClick={refresh} disabled={busy}>
            Coba muat ulang
          </button>
        </div>
      )}
      {!state ? (
        <section aria-busy="true">
          <h2>Memeriksa workspace</h2>
          <p>
            Menunggu snapshot yang tervalidasi. Bila layanan tidak tersedia,
            gunakan Coba muat ulang.
          </p>
        </section>
      ) : (
        <>
          <section
            className="ops-context"
            aria-label="Sumber dan kesegaran data"
          >
            <div>
              <strong>
                {state.config.store_id} / {state.config.source_id}
              </strong>
              <span>
                {state.config.currency} · {state.config.timezone} · snapshot{" "}
                {state.snapshot_id}
              </span>
            </div>
            <dl>
              <div>
                <dt>Sumber diperbarui</dt>
                <dd>
                  {time(state.freshness.source_as_of, state.config.timezone)}
                </dd>
              </div>
              <div>
                <dt>Impor berhasil</dt>
                <dd>
                  {time(state.freshness.imported_at, state.config.timezone)}
                </dd>
              </div>
              <div>
                <dt>Dihitung</dt>
                <dd>
                  {time(state.freshness.calculated_at, state.config.timezone)}
                </dd>
              </div>
            </dl>
            <p className={stale ? "ops-stale" : "ops-fresh"}>
              {stale
                ? "Data belum tersedia atau sudah melewati batas kesegaran"
                : "Snapshot konsisten"}{" "}
              · batas {state.freshness.limit_hours} jam. Periksa sumber sebelum
              tindakan eksternal.
            </p>
          </section>
          <section className="ops-import">
            <div>
              <h2>Impor pesanan harian</h2>
              <p>
                CSV generic-order-v1: total 50 MiB, 50.000 baris sumber, dan
                10.000 pesanan per impor. Impor ulang identik tidak menggandakan
                pesanan.
              </p>
            </div>
            <form onSubmit={importFile}>
              <label>
                Berkas CSV
                <input
                  type="file"
                  accept=".csv,text/csv"
                  onChange={(e) => setFile(e.target.files?.[0] ?? null)}
                  required
                  disabled={busy}
                />
              </label>
              <button disabled={!file || busy}>
                {busy ? "Memproses…" : "Periksa & impor"}
              </button>
            </form>
          </section>
          <p>
            Riwayat kualitas: {state.quality.rejected_imports} impor ditolak ·{" "}
            {state.quality.pending_alerts} alert menunggu test sink lokal.
            Penerima nyata belum diverifikasi.
          </p>
          {report && (
            <section className="ops-receipt" aria-live="polite">
              <h2>
                {report.status === "committed"
                  ? "Impor berhasil"
                  : "Impor ditolak; dataset sebelumnya dipertahankan"}
              </h2>
              <p>
                {report.rows} baris: {report.counts.accepted} diterima,{" "}
                {report.counts.duplicate} duplikat, {report.counts.rejected}{" "}
                ditolak, {report.counts.not_applied} tidak diterapkan.
              </p>
              <div
                className="table-wrap"
                tabIndex={0}
                role="region"
                aria-label="Ledger impor, geser untuk kolom berikutnya"
              >
                <table>
                  <caption>Ledger pemeriksaan impor</caption>
                  <thead>
                    <tr>
                      <th>Berkas / baris</th>
                      <th>Hasil</th>
                      <th>Alasan</th>
                    </tr>
                  </thead>
                  <tbody>
                    {report.ledger.slice(0, 50).map((row, i) => (
                      <tr key={i}>
                        <td>
                          {row.file_index + 1} / {row.line}
                        </td>
                        <td>{row.result}</td>
                        <td>{row.reason ?? "Sesuai kontrak"}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              {(report.ledger_truncated || report.ledger.length > 50) && (
                <p>
                  Menampilkan 50 baris pertama. Unduh ledger tersimpan untuk
                  menelusuri seluruh baris secara privat.
                </p>
              )}
              <button onClick={downloadLedger} disabled={busy}>
                Unduh ledger lengkap (JSON privat)
              </button>
            </section>
          )}
          <dl className="ops-summary">
            <div>
              <dt>Pesanan tersimpan</dt>
              <dd>{state.metrics.total_orders.toLocaleString("id-ID")}</dd>
            </div>
            <div>
              <dt>Delivered-late / eligible</dt>
              <dd>
                {state.metrics.late_deliveries} /{" "}
                {state.metrics.eligible_deliveries} ·{" "}
                {state.metrics.late_rate === null
                  ? "Belum diketahui"
                  : new Intl.NumberFormat("id-ID", {
                      style: "percent",
                      maximumFractionDigits: 1,
                    }).format(state.metrics.late_rate)}
              </dd>
            </div>
            <div>
              <dt>Jumlah nilai pesanan</dt>
              <dd>
                {formatMinor(
                  state.metrics.amount_minor,
                  state.config.currency,
                  state.config.minor_units,
                )}
              </dd>
              <small>
                {state.metrics.missing_amount_count} pesanan tanpa nilai uang
              </small>
            </div>
          </dl>
          <div className="ops-work">
            <section className="ops-queue">
              <h2>Antrean perhatian</h2>
              <p>
                Aturan: melewati janji → janji hari ini/besok → data tidak
                lengkap → pesanan aktif lain. Status pengiriman terpisah dari
                penanganan operator.
              </p>
              <div className="ops-filters">
                <label>
                  Cari order ID
                  <input
                    value={query}
                    onChange={(e) => {
                      setQuery(e.target.value);
                      setPage(0);
                    }}
                  />
                </label>
                <label>
                  Tampilkan
                  <select
                    value={filter}
                    onChange={(e) => {
                      setFilter(e.target.value);
                      setPage(0);
                    }}
                  >
                    <option value="attention">
                      Aktif, belum selesai ditangani
                    </option>
                    <option value="all">Semua pesanan</option>
                  </select>
                </label>
              </div>
              {visible.length ? (
                <>
                  <div
                    className="table-wrap"
                    tabIndex={0}
                    role="region"
                    aria-label="Antrean pesanan, geser untuk kolom berikutnya"
                  >
                    <table>
                      <caption>Pesanan dan alasan prioritas</caption>
                      <thead>
                        <tr>
                          <th>Pesanan</th>
                          <th>Prioritas / janji</th>
                          <th>Pengiriman</th>
                          <th>Penanganan</th>
                        </tr>
                      </thead>
                      <tbody>
                        {visible.slice(page * 50, (page + 1) * 50).map((o) => (
                          <tr key={o.order_id}>
                            <td>
                              <button
                                className="ops-order-button"
                                onClick={() => openOrder(o)}
                              >
                                {o.order_id}
                              </button>
                            </td>
                            <td>
                              {o.reasons
                                .map((r) => reasonLabels[r] ?? r)
                                .join(" · ")}
                              <small>
                                {o.promised_date ?? "Janji belum tersedia"}
                              </small>
                            </td>
                            <td>{shippingLabels[o.status]}</td>
                            <td>
                              {handlingLabels[o.handling_status]}
                              <small>{o.assignee ?? "Belum ditugaskan"}</small>
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                  <div className="ops-pagination">
                    <button disabled={!page} onClick={() => setPage(page - 1)}>
                      Sebelumnya
                    </button>
                    <span>
                      {page * 50 + 1}–
                      {Math.min((page + 1) * 50, visible.length)} dari{" "}
                      {visible.length}
                    </span>
                    <button
                      disabled={(page + 1) * 50 >= visible.length}
                      onClick={() => setPage(page + 1)}
                    >
                      Berikutnya
                    </button>
                  </div>
                </>
              ) : (
                <div className="ops-empty">
                  <h3>
                    {state.orders.length
                      ? "Tidak ada pesanan yang cocok"
                      : "Belum ada pesanan"}
                  </h3>
                  <p>
                    {state.orders.length
                      ? "Ubah filter untuk melihat pesanan terminal atau yang selesai ditangani."
                      : "Impor fixture CSV sintetis yang sesuai konfigurasi workspace untuk mencoba alurnya."}
                  </p>
                </div>
              )}
            </section>
            <section
              className="ops-detail"
              aria-label="Detail dan tindakan pesanan"
            >
              {selected && detail ? (
                <>
                  <h2 ref={detailHeading} tabIndex={-1}>
                    Pesanan {selected.order_id}
                  </h2>
                  <dl>
                    <dt>Status pengiriman</dt>
                    <dd>{shippingLabels[selected.status]}</dd>
                    <dt>Janji pengiriman</dt>
                    <dd>{selected.promised_date ?? "Tidak diketahui"}</dd>
                    <dt>Nilai</dt>
                    <dd>
                      {formatMinor(
                        selected.amount_minor,
                        state.config.currency,
                        state.config.minor_units,
                      )}
                    </dd>
                  </dl>
                  {selected.issues.length > 0 && (
                    <p className="ops-warning">
                      Data belum lengkap: {selected.issues.join(", ")}
                    </p>
                  )}
                  <form onSubmit={save}>
                    <label>
                      Status penanganan
                      <select
                        value={handling}
                        onChange={(e) =>
                          setHandling(Handling.parse(e.target.value))
                        }
                      >
                        {Object.entries(handlingLabels).map(([id, label]) => (
                          <option key={id} value={id}>
                            {label}
                          </option>
                        ))}
                      </select>
                    </label>
                    <label>
                      Penanggung jawab
                      <select
                        value={assignee}
                        onChange={(e) => setAssignee(e.target.value)}
                      >
                        <option value="">Belum ditugaskan</option>
                        {state.config.operators.map((id) => (
                          <option key={id}>{id}</option>
                        ))}
                      </select>
                    </label>
                    <label>
                      Catatan tindak lanjut
                      <textarea
                        value={note}
                        onChange={(e) => setNote(e.target.value)}
                        maxLength={2000}
                        rows={4}
                      />
                    </label>
                    <p>
                      Tindakan eksternal dilakukan manusia. Catatan disimpan
                      privat pada order ID di atas.
                    </p>
                    <button disabled={busy || !!error}>Simpan tindakan</button>
                  </form>
                  {saved && <p role="status">{saved}</p>}
                  <h3>Riwayat tindakan</h3>
                  {detail.actions.length ? (
                    <ol className="ops-history">
                      {detail.actions.map((a) => (
                        <li key={a.id}>
                          <strong>
                            {a.actor} · {handlingLabels[a.body.handling_status]}
                          </strong>
                          <time>
                            {time(a.created_at, state.config.timezone)}
                          </time>
                          <p>
                            Penanggung jawab:{" "}
                            {a.body.previous_assignee ?? "Belum ditugaskan"} →{" "}
                            {a.body.assignee ?? "Belum ditugaskan"}
                          </p>
                          <p>{a.body.note || "Tanpa catatan tambahan"}</p>
                        </li>
                      ))}
                    </ol>
                  ) : (
                    <p>Belum ada tindakan tercatat.</p>
                  )}
                  <h3>Riwayat sumber dan janji</h3>
                  <ul>
                    {detail.versions.map((v) => (
                      <li key={v.revision}>
                        Versi {v.revision}: {v.status}; janji{" "}
                        {v.promised_date ?? "belum tersedia"}
                      </li>
                    ))}
                  </ul>
                </>
              ) : (
                <>
                  <h2>Detail pesanan</h2>
                  <p>
                    Pilih order ID dari antrean untuk membaca riwayat dan
                    mencatat tindak lanjut.
                  </p>
                </>
              )}
            </section>
          </div>
        </>
      )}
    </main>
  );
}
