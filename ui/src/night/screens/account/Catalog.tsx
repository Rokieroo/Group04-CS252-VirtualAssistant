import { useEffect, useMemo, useRef, useState, type FormEvent, type KeyboardEvent } from "react";
import {
  addExercisePointer,
  CATALOG_LICENSES,
  fetchCatalogReviewQueue,
  fetchExercisePointers,
  rejectCatalogResource,
  removeExercisePointer,
  verifyCatalogResource,
  type CatalogReviewItem,
  type ExercisePointerIn,
  type VerificationCheck,
} from "../../../api/catalog";
import { errorMessage } from "../../../api/backend";
import { safeUrl } from "../../../api/personalLibrary";
import { loadCatalogHealth } from "../../../api/costs";
import { useT } from "../../data/AppData";
import { useAsync } from "../../data/useAsync";
import { useCrumb } from "../../shell/Shell";
import { Alert, Button, Card, Chip, Empty, Kicker, Skeleton, useToast, type Tone } from "../../ui/kit";
import "./account.css";
import { safeHost, StaffOnly } from "./Costs";

const VERIFY_REASONS = ["Footer confirms an open licence", "Verified OER educational source", "Legitimate university publication", "Public domain academic notes"];
const REJECT_REASONS = ["takedown", "paywalled / login required", "pirated or unauthorized mirror", "broken link / 404"];
// The backend runs fetch / domain / license / metadata (app/catalog/verification.py CHECKS);
// the older prototype names stay for recorded data.
const CHECK_LABEL: Record<string, [string, string]> = {
  fetch: ["Link", "Liên kết"],
  domain: ["Domain", "Tên miền"],
  license: ["Licence", "Giấy phép"],
  metadata: ["Topic tags", "Nhãn chủ đề"],
  robots_and_domain: ["Domain", "Tên miền"],
  open_license: ["Licence", "Giấy phép"],
  link_alive: ["Link", "Liên kết"],
  prompt_injection: ["Injection scan", "Quét chèn lệnh"],
};
// Review reason codes the checks write (license_unknown, uncertain_subjects, robots / manual_check_required).
const REASONS: [string, string, string][] = [
  ["all", "All reasons", "Tất cả lý do"],
  ["license_unknown", "Unknown licence", "Chưa rõ giấy phép"],
  ["uncertain_subjects", "Uncertain topic tags", "Nhãn chủ đề chưa chắc"],
  ["robots", "Robots / manual check", "Robots / cần kiểm tra tay"],
];
const REASON_MATCH: Record<string, string[]> = { robots: ["robots", "manual_check_required"], uncertain_subjects: ["uncertain_subjects", "unsure_labels"] };
const hasReason = (item: CatalogReviewItem, reason: string) =>
  item.checks.some((c) => c.result !== "pass" && (REASON_MATCH[reason] ?? [reason]).some((r) => (c.reason ?? "").includes(r)));

const checkTone = (c: VerificationCheck): Tone => (c.result === "pass" ? "teal" : c.result === "fail" ? "red" : c.result === "skip" ? undefined : "amber");
const checkMark = (c: VerificationCheck) => (c.result === "pass" ? "✓" : c.result === "fail" ? "✕" : c.result === "skip" ? "–" : "?");
const blocked = (item: CatalogReviewItem) => item.checks.some((c) => c.result === "fail");

/** #catalog (staff): review queue with V/R shortcuts, connector health and exercise pointers (#419). */
export default function Catalog() {
  const t = useT();
  useCrumb([t("Staff", "Nhân viên"), t("Catalog", "Kho học liệu")]);
  return (
    <StaffOnly>
      <CatalogPage t={t} />
    </StaffOnly>
  );
}

function CatalogPage({ t }: { t: (en: string, vi: string) => string }) {
  const toast = useToast();

  const queue = useAsync(() => fetchCatalogReviewQueue(), []);
  const health = useAsync(() => loadCatalogHealth(7), []);
  const [provider, setProvider] = useState("all");
  const [reason, setReason] = useState("all");
  const [search, setSearch] = useState("");
  const [license, setLicense] = useState<Record<string, string>>({});
  const [verifyReason, setVerifyReason] = useState(VERIFY_REASONS[0]);
  const [rejectReason, setRejectReason] = useState(REJECT_REASONS[0]);
  const [busy, setBusy] = useState<string | null>(null);
  const [decideError, setDecideError] = useState("");
  const [done, setDone] = useState({ verified: 0, rejected: 0 });
  const rows = useRef(new Map<string, HTMLTableRowElement>());
  const focusNext = useRef<string | null>(null);
  // The batch ran out and the next one is loading: focus its first row when it arrives.
  const focusFirst = useRef(false);

  const items = useMemo(() => queue.data ?? [], [queue.data]);
  // The queue as last rendered: a refresh ("Retry now") can land while a decision is pending.
  const latest = useRef(items);
  latest.current = items;
  const providers = useMemo(() => Array.from(new Set(items.map((i) => i.provider))).filter(Boolean), [items]);
  const shown = items.filter((i) => {
    if (provider !== "all" && i.provider !== provider) return false;
    if (reason !== "all" && !hasReason(i, reason)) return false;
    const q = search.trim().toLowerCase();
    return !q || i.title.toLowerCase().includes(q) || i.url.toLowerCase().includes(q);
  });

  // After a decision, keep the keyboard on the next row.
  useEffect(() => {
    const id = focusNext.current;
    if (id) {
      focusNext.current = null;
      rows.current.get(id)?.focus();
      return;
    }
    if (!focusFirst.current) return;
    if (shown.length) {
      focusFirst.current = false;
      rows.current.get(shown[0].id)?.focus();
    } else if (!queue.loading) focusFirst.current = false;
  }, [shown, queue.loading]);

  async function decide(item: CatalogReviewItem, verdict: "verify" | "reject") {
    if (busy) return;
    if (verdict === "verify" && blocked(item)) {
      toast(t("This source fails a check and can't be approved.", "Nguồn này không đạt kiểm tra nên không thể duyệt."));
      return;
    }
    setBusy(item.id);
    setDecideError("");
    const idx = shown.findIndex((i) => i.id === item.id);
    const next = shown[idx + 1] ?? shown[idx - 1];
    try {
      if (verdict === "verify") await verifyCatalogResource(item.id, verifyReason, license[item.id] ?? item.license);
      else await rejectCatalogResource(item.id, rejectReason);
      // Remove it from the queue as it is now, keeping rows a refresh brought in meanwhile.
      const left = latest.current.filter((i) => i.id !== item.id);
      const after = next && left.some((i) => i.id === next.id) ? next.id : null;
      focusNext.current = after;
      queue.setData(left);
      // The queue arrives in batches (limit 100): once this batch is done, ask for the next one
      // and only call the queue clear when the server has nothing left.
      if (!left.length) {
        focusFirst.current = true;
        queue.reload();
      }
      setDone((d) => (verdict === "verify" ? { ...d, verified: d.verified + 1 } : { ...d, rejected: d.rejected + 1 }));
      toast(verdict === "verify" ? t(`Approved and labelled "Verified": ${item.title}`, `Đã duyệt: ${item.title}`) : t(`Rejected: ${item.title}`, `Đã loại: ${item.title}`));
    } catch (e) {
      setDecideError(errorMessage(e, t("The decision was not saved. Try again.", "Chưa lưu được quyết định. Thử lại nhé.")));
    } finally {
      setBusy(null);
    }
  }

  function onRowKey(e: KeyboardEvent<HTMLTableRowElement>, item: CatalogReviewItem, i: number) {
    if (e.target !== e.currentTarget || e.metaKey || e.ctrlKey || e.altKey) return;
    const k = e.key.toLowerCase();
    if (k === "v") {
      e.preventDefault();
      void decide(item, "verify");
    } else if (k === "r") {
      e.preventDefault();
      void decide(item, "reject");
    } else if (k === "arrowdown" || k === "j") {
      e.preventDefault();
      const n = shown[i + 1];
      if (n) rows.current.get(n.id)?.focus();
    } else if (k === "arrowup" || k === "k") {
      e.preventDefault();
      const n = shown[i - 1];
      if (n) rows.current.get(n.id)?.focus();
    }
  }

  const res = health.data?.resources;
  const waiting = items.length;
  const failing = (health.data?.connectors ?? []).filter((c) => c.errors > 0);
  const retry = () => {
    queue.reload();
    health.reload();
  };

  return (
    <div className="acc-catalog">
      <div className="head">
        <div>
          <Kicker>{t("Staff only · learners never see this", "Chỉ dành cho nhân viên · học sinh không thấy trang này")}</Kicker>
          <h1 style={{ marginTop: 8 }}>{t("Catalog review", "Duyệt kho học liệu")}</h1>
          <p className="sub">{t("New sources wait here until someone verifies them.", "Nguồn mới chờ ở đây đến khi được duyệt.")}</p>
        </div>
        <Chip>
          {waiting} {t("waiting", "đang chờ")}
        </Chip>
      </div>

      <div className="row acc-totals" aria-label={t("Catalog totals", "Tổng kho học liệu")}>
        <Chip>
          {waiting} {t("waiting", "đang chờ")}
        </Chip>
        {res && (
          <>
            <Chip tone="teal">
              {((res.verified ?? 0) + done.verified).toLocaleString("en-US")} {t("verified", "đã duyệt")}
            </Chip>
            <Chip>
              {((res.rejected ?? 0) + done.rejected).toLocaleString("en-US")} {t("rejected", "bị loại")}
            </Chip>
          </>
        )}
        <details className="outcomes">
          <summary className="muted">{t("Verification criteria", "Tiêu chí duyệt")}</summary>
          <div className="card tight" style={{ marginTop: 8, fontSize: 13 }}>
            {t(
              "Real domain shown · licence allows use · link resolves · no prompt-injection text · matches a concept",
              "Tên miền thật · giấy phép cho phép dùng · liên kết hoạt động · không có văn bản chèn lệnh · khớp một khái niệm",
            )}
          </div>
        </details>
        <span className="faint mono acc-keys">{t("V approve · R reject (focused row) · ↑↓ move", "V duyệt · R loại (dòng đang chọn) · ↑↓ di chuyển")}</span>
      </div>

      {failing.map((c) => (
        <div key={c.connector} style={{ marginBottom: 16 }}>
          <Alert tone="red" action={<Button sm onClick={retry}>{t("Retry now", "Thử lại")}</Button>}>
            <b>
              {t(`The ${c.connector} connector failed ${c.errors} of ${c.runs} runs.`, `Bộ kết nối ${c.connector} lỗi ${c.errors}/${c.runs} lượt.`)}
            </b>{" "}
            {t("New candidates from it are paused.", "Nguồn mới từ đây đang tạm dừng.")}
            {c.last_error ? ` ${t("Last error", "Lỗi gần nhất")}: ${c.last_error}.` : ""}
          </Alert>
        </div>
      ))}
      {health.error && !queue.error && (
        <div style={{ marginBottom: 16 }}>
          <Alert tone="red" action={<Button sm onClick={() => health.reload()}>{t("Retry", "Thử lại")}</Button>}>
            {t("Couldn't load connector health.", "Không tải được tình trạng bộ kết nối.")} {health.error}
          </Alert>
        </div>
      )}

      {queue.error ? (
        <Alert tone="red" action={<Button sm onClick={retry}>{t("Retry", "Thử lại")}</Button>}>
          {t("Couldn't load the review queue.", "Không tải được hàng chờ duyệt.")} {queue.error}
        </Alert>
      ) : !queue.data || (items.length === 0 && queue.loading) ? (
        <Skeleton height={240} />
      ) : items.length === 0 ? (
        <Empty title={t("Queue is clear", "Không còn nguồn chờ duyệt")}>{t("Nothing waiting for review.", "Không có gì cần duyệt.")}</Empty>
      ) : (
        <>
          <div className="row acc-filters" role="search" aria-label={t("Source filters", "Lọc nguồn")}>
            <label className="field">
              <span>{t("Provider", "Nhà cung cấp")}</span>
              <select value={provider} onChange={(e) => setProvider(e.target.value)}>
                <option value="all">{t("All providers", "Tất cả")}</option>
                {providers.map((p) => (
                  <option key={p} value={p}>
                    {p}
                  </option>
                ))}
              </select>
            </label>
            <label className="field">
              <span>{t("Review reason", "Lý do cần duyệt")}</span>
              <select value={reason} onChange={(e) => setReason(e.target.value)}>
                {REASONS.map(([v, l, vi]) => (
                  <option key={v} value={v}>
                    {t(l, vi)}
                  </option>
                ))}
              </select>
            </label>
            <label className="field grow">
              <span>{t("Search", "Tìm")}</span>
              <input type="search" value={search} placeholder={t("Title or URL", "Tiêu đề hoặc URL")} onChange={(e) => setSearch(e.target.value)} />
            </label>
          </div>
          <div className="row acc-reasons">
            <label className="field">
              <span>{t("Reason when approving", "Lý do khi duyệt")}</span>
              <input type="text" list="acc-verify-reasons" value={verifyReason} onChange={(e) => setVerifyReason(e.target.value)} />
              <datalist id="acc-verify-reasons">
                {VERIFY_REASONS.map((r) => (
                  <option key={r} value={r} />
                ))}
              </datalist>
            </label>
            <label className="field">
              <span>{t("Reason when rejecting", "Lý do khi loại")}</span>
              <input type="text" list="acc-reject-reasons" value={rejectReason} onChange={(e) => setRejectReason(e.target.value)} />
              <datalist id="acc-reject-reasons">
                {REJECT_REASONS.map((r) => (
                  <option key={r} value={r} />
                ))}
              </datalist>
            </label>
          </div>
          {decideError && (
            <div style={{ marginBottom: 12 }}>
              <Alert tone="red">{decideError}</Alert>
            </div>
          )}
          {shown.length === 0 ? (
            <Empty title={t("No match", "Không có kết quả")}>{t("No source matches these filters.", "Không có nguồn nào khớp bộ lọc.")}</Empty>
          ) : (
            <Card className="acc-table">
              <table className="acc-q" aria-label={t("Sources awaiting review", "Nguồn chờ duyệt")}>
                <thead>
                  <tr>
                    <th scope="col">{t("Source", "Nguồn")}</th>
                    <th scope="col">{t("Licence", "Giấy phép")}</th>
                    <th scope="col">{t("Checks", "Kiểm tra")}</th>
                    <th scope="col">
                      <span className="acc-sr">{t("Decision", "Quyết định")}</span>
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {shown.map((item, i) => {
                    const fails = blocked(item);
                    return (
                      <tr
                        key={item.id}
                        tabIndex={0}
                        ref={(el) => {
                          if (el) rows.current.set(item.id, el);
                          else rows.current.delete(item.id);
                        }}
                        aria-label={`${item.title}. ${t("Press V to approve, R to reject.", "Nhấn V để duyệt, R để loại.")}`}
                        aria-busy={busy === item.id}
                        onKeyDown={(e) => onRowKey(e, item, i)}
                      >
                        <td>
                          {(() => {
                            const link = safeUrl(item.url);
                            return link ? (
                              <a className="acc-title" href={link} target="_blank" rel="noreferrer" tabIndex={-1}>
                                {item.title}
                              </a>
                            ) : (
                              <span className="acc-title">{item.title}</span>
                            );
                          })()}
                          <div className="domain">
                            {safeHost(item.url)} · {item.provider}
                          </div>
                        </td>
                        <td>
                          <select
                            aria-label={t(`Licence for ${item.title}`, `Giấy phép cho ${item.title}`)}
                            value={license[item.id] ?? item.license ?? ""}
                            onChange={(e) => setLicense((l) => ({ ...l, [item.id]: e.target.value }))}
                          >
                            <option value="">{t("Unknown", "Chưa rõ")}</option>
                            {[...new Set([...(item.license ? [item.license] : []), ...CATALOG_LICENSES])].map((l) => (
                              <option key={l} value={l}>
                                {l}
                              </option>
                            ))}
                          </select>
                        </td>
                        <td>
                          <div className="row acc-checks">
                            {item.checks.map((c) => (
                              <Chip key={c.check} tone={checkTone(c)} title={c.reason}>
                                {checkMark(c)} {CHECK_LABEL[c.check] ? t(...CHECK_LABEL[c.check]) : c.check}
                              </Chip>
                            ))}
                          </div>
                        </td>
                        <td>
                          <div className="row" style={{ flexWrap: "nowrap", justifyContent: "flex-end" }}>
                            <Button sm disabled={busy !== null} onClick={() => void decide(item, "reject")}>
                              {t("Reject", "Loại")}
                            </Button>
                            <Button
                              sm
                              variant="primary"
                              disabled={busy !== null || fails}
                              title={fails ? t("Fails a check", "Không đạt kiểm tra") : undefined}
                              onClick={() => void decide(item, "verify")}
                            >
                              {t("Approve", "Duyệt")}
                            </Button>
                          </div>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </Card>
          )}
        </>
      )}

      <h2 className="acc-h">{t("Exercise pointers", "Liên kết bài tập")}</h2>
      <Pointers t={t} />
    </div>
  );
}

const EMPTY: ExercisePointerIn = { provider: "openstax", title: "", url: "", section: "", exercises: "", license: "CC-BY-4.0", no_ai_ingest: true, subjects: [] };
const FIELDS: { key: "provider" | "title" | "url" | "section" | "exercises"; label: [string, string]; hint: string }[] = [
  { key: "provider", label: ["Provider", "Nhà cung cấp"], hint: "openstax" },
  { key: "title", label: ["Book or course", "Sách hoặc khóa học"], hint: "Introduction to Computer Science" },
  { key: "url", label: ["Exercise page URL", "URL trang bài tập"], hint: "https://openstax.org/books/…" },
  { key: "section", label: ["Section", "Mục"], hint: "chapter 2, section 2.4" },
  { key: "exercises", label: ["Which exercises", "Bài tập nào"], hint: "exercises 3-7" },
];

/** Hand-entered links to licensed exercises (a location, never the exercises themselves). */
function Pointers({ t }: { t: (en: string, vi: string) => string }) {
  const toast = useToast();
  const list = useAsync(() => fetchExercisePointers(), []);
  const [draft, setDraft] = useState<ExercisePointerIn>(EMPTY);
  const [subjects, setSubjects] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  async function add(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError("");
    try {
      const saved = await addExercisePointer({ ...draft, subjects: subjects.split(",").map((s) => s.trim()).filter(Boolean) });
      list.setData((l) => [...(l ?? []), saved]);
      setDraft(EMPTY);
      setSubjects("");
      toast(t("Pointer added.", "Đã thêm liên kết."));
    } catch (err) {
      setError(errorMessage(err, t("Couldn't add the pointer.", "Chưa thêm được liên kết.")));
    } finally {
      setBusy(false);
    }
  }
  async function remove(id: string) {
    setError("");
    try {
      await removeExercisePointer(id);
      list.setData((l) => (l ?? []).filter((p) => p.id !== id));
    } catch (err) {
      setError(errorMessage(err, t("Couldn't remove the pointer.", "Chưa xóa được liên kết.")));
    }
  }

  return (
    <Card className="acc-pointers">
      <p className="muted acc-hint" style={{ marginTop: 0 }}>
        {t("Links to licensed exercise pages. Each link is checked daily; dead links are hidden from learners.", "Liên kết tới trang bài tập có giấy phép. Kiểm tra mỗi ngày; liên kết hỏng sẽ bị ẩn với học sinh.")}
      </p>
      {list.error ? (
        <Alert tone="red" action={<Button sm onClick={() => list.reload()}>{t("Retry", "Thử lại")}</Button>}>
          {list.error}
        </Alert>
      ) : !list.data ? (
        <Skeleton height={60} />
      ) : list.data.length === 0 ? (
        <p className="faint">{t("No pointers yet.", "Chưa có liên kết nào.")}</p>
      ) : (
        <ul>
          {list.data.map((p) => (
            <li key={p.id}>
              <div style={{ minWidth: 0 }}>
                {(() => {
                  const link = safeUrl(p.url);
                  return link ? (
                    <a className="acc-title" href={link} target="_blank" rel="noreferrer">
                      {p.title}
                    </a>
                  ) : (
                    <span className="acc-title">{p.title}</span>
                  );
                })()}{" "}
                <span className="muted">
                  · {p.section} · {p.exercises}
                </span>
                <div className="faint acc-hint">
                  {p.provider}
                  {p.subjects.length ? ` · ${p.subjects.join(", ")}` : ""} · {p.license}{" "}
                  {p.alive ? <Chip tone="teal">{t("live", "hoạt động")}</Chip> : <Chip tone="red">{t("dead, hidden", "hỏng, đã ẩn")}</Chip>}
                </div>
              </div>
              <Button sm variant="ghost" aria-label={t(`Remove ${p.title}`, `Xóa ${p.title}`)} onClick={() => void remove(p.id)}>
                {t("Remove", "Xóa")}
              </Button>
            </li>
          ))}
        </ul>
      )}
      {error && <Alert tone="red">{error}</Alert>}
      <form onSubmit={(e) => void add(e)} className="grid g3" style={{ gap: 12, marginTop: 12 }} aria-label={t("Add an exercise pointer", "Thêm liên kết bài tập")}>
        {FIELDS.map(({ key, label, hint }) => (
          <label key={key} className="field">
            <span>{t(...label)}</span>
            <input required value={draft[key]} placeholder={hint} type={key === "url" ? "url" : "text"} onChange={(e) => setDraft({ ...draft, [key]: e.target.value })} />
          </label>
        ))}
        <label className="field">
          <span>{t("Licence", "Giấy phép")}</span>
          <select value={draft.license} onChange={(e) => setDraft({ ...draft, license: e.target.value })}>
            {CATALOG_LICENSES.map((l) => (
              <option key={l} value={l}>
                {l}
              </option>
            ))}
          </select>
        </label>
        <label className="field">
          <span>{t("Subjects (comma-separated)", "Môn (cách nhau bởi dấu phẩy)")}</span>
          <input value={subjects} placeholder="cs.algorithms" onChange={(e) => setSubjects(e.target.value)} />
        </label>
        <label className="acc-check">
          <input type="checkbox" checked={draft.no_ai_ingest} onChange={(e) => setDraft({ ...draft, no_ai_ingest: e.target.checked })} />
          {t("Never send the page to AI", "Không gửi trang cho AI")}
        </label>
        <div className="row" style={{ alignItems: "flex-end" }}>
          <Button variant="primary" sm type="submit" disabled={busy}>
            {busy ? t("Adding…", "Đang thêm…") : t("Add pointer", "Thêm liên kết")}
          </Button>
        </div>
      </form>
    </Card>
  );
}
