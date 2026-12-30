import { useEffect, useRef, useState } from "react";
import { api, call, qs } from "../api";
import { Badge, Err, Field, Table, download, fmt, useAction, useLoad } from "../ui";

const FIELDS: [string, string][] = [["principal_ref", "Customer ID (required)"], ["purpose", "Purpose code"], ["status", "Consent given? (granted, denied, withdrawn, yes, no)"],
  ["consented_at", "Consent date"], ["email", "Email"], ["mobile", "Mobile"], ["date_of_birth", "Date of birth"], ["locale", "Language (e.g. ta-IN)"],
  ["captured_via", "How it was given (branch, app…)"], ["evidence_ref", "Evidence reference (form no.)"]];
const REASONS: Record<string, string> = {
  missing_reference: "no customer ID", too_long: "value too long", bad_email: "email not valid", bad_mobile: "mobile number not valid",
  bad_date: "date not in the chosen format", unknown_locale: "language not supported", missing_purpose: "status without a purpose",
  unknown_purpose: "purpose code not set up here", not_a_consent_purpose: "purpose does not rely on consent", bad_status: "status not understood",
  missing_status: "no status", essential_purpose: "essential purpose marked as refused", missing_consent_date: "no consent date",
  date_out_of_range: "consent date in the future or before 1950", wrong_number_of_columns: "wrong number of columns" };
const RESULTS: [string, string][] = [["customers_new", "customers added"], ["customers_known", "customers already here"], ["customers_completed", "customers with details filled in"],
  ["granted", "consents recorded"], ["denied", "refusals recorded"], ["withdrawn", "withdrawals recorded"], ["already_current", "already up to date"],
  ["superseded_in_file", "older than another row"], ["kept_refusal", "not imported: refused or withdrawn here"], ["held_for_guardian", "waiting for a guardian"], ["expired_child", "ended: holder is a child"]];
const TEMPLATE = "principal_ref,email,mobile,date_of_birth,locale,purpose,status,consented_at,captured_via,evidence_ref\nCIF0001,asha@example.in,9876543210,1984-07-21,hi-IN,marketing_email,granted,2021-04-01,branch,FORM-1182\n";
const PART_ROWS = 5000;
const num = (n: any) => Number(n ?? 0).toLocaleString("en-IN");

/** Splits a CSV stream into records without breaking quoted cells, so files of any size can be sent in parts. */
async function* records(file: File): AsyncGenerator<{ text: string; line: number }> {
  const reader = file.stream().pipeThrough(new TextDecoderStream("utf-8", { fatal: true })).getReader();
  let buf = "", from = 0, scan = 0, quoted = false, line = 1, start = 1;
  for (;;) {
    const { done, value } = await reader.read();
    if (value) buf = buf.slice(from) + value, scan -= from, from = 0;
    for (; scan < buf.length; scan++) {
      const c = buf[scan];
      if (c === '"') quoted = !quoted;
      else if (c === "\n") {
        line++;
        if (!quoted) { yield { text: buf.slice(from, scan).replace(/\r$/, ""), line: start }; from = scan + 1; start = line; }
      }
    }
    if (done) break;
  }
  if (from < buf.length) yield { text: buf.slice(from), line: start };
}

const cells = (row: string) => { const out: string[] = []; let cur = "", q = false;
  for (const c of row) { if (c === '"') q = !q; else if (c === "," && !q) { out.push(cur.trim()); cur = ""; } else cur += c; }
  return [...out, cur.trim()]; };

export function Migration() {
  const [tick, setTick] = useState(0);
  const again = () => setTick((n) => n + 1);
  return (
    <>
      <h2>Import and re-notice</h2>
      <p className="muted">Bring in existing customers with the consents they gave earlier, then send them the notice Section 5(2) of the DPDP Act asks for and track who has been told.</p>
      <Coverage tick={tick} />
      <Imports onChange={again} />
      <Campaigns onChange={again} tick={tick} />
    </>
  );
}

function Coverage({ tick }: { tick: number }) {
  const c = useLoad(() => api.get("/v1/renotice-campaigns/coverage"), [tick]);
  if (!c.data) return <Err msg={c.error} />;
  return (
    <div className="grid" style={{ marginBottom: 16 }}>
      <div className="stat"><div className="v">{num(c.data.without_notice)}</div><div className="l">People with a consent but no recorded notice</div></div>
      <div className="stat"><div className="v" style={c.data.still_owed ? { color: "var(--bad)" } : {}}>{num(c.data.still_owed)}</div><div className="l">Of these, not yet sent a notice</div></div>
    </div>
  );
}

// ------------------------------------------------------------------ imports
function usePolled(path: string, live: (row: any) => boolean, onSettled: () => void) {
  const list = useLoad(() => api.get(path));
  const active = !!list.data?.some(live), was = useRef(false);
  useEffect(() => { if (!active) { if (was.current) onSettled(); was.current = false; return; }
    was.current = true; const h = setInterval(list.reload, 5000); return () => clearInterval(h); }, [active]); // eslint-disable-line react-hooks/exhaustive-deps
  return list;
}

function Imports({ onChange }: { onChange: () => void }) {
  const list = usePolled("/v1/imports", (i) => i.status === "running", onChange);
  const a = useAction();
  const act = (fn: () => Promise<any>) => a.run(fn).then(list.reload);
  const start = (i: any) => {
    const left = i.checked.rejected ? `\n${num(i.checked.rejected)} rejected rows will be left out.` : "";
    if (confirm(`Import ${num(i.checked.accepted)} rows? The consent ledger is append-only, so this can't be undone.${left}`))
      act(() => api.post(`/v1/imports/${i.import_id}/start`, { parts: i.parts.total, accept_rejected: true }));
  };
  return (
    <div className="card">
      <h3>Imports</h3>
      <Err msg={a.error || list.error} />
      <div className="scroll"><Table rows={list.data} empty="No imports yet." cols={[
        ["Import", (i: any) => <>{i.name}<div className="muted">{i.source_system} · {fmt(i.created_at)}</div></>],
        ["Status", (i: any) => <><Badge v={i.status} label={i.status === "open" ? "checked, not started" : i.status} />
          {i.status === "running" && <div className="muted">{i.parts.applied} of {i.parts.total} parts</div>}
          {i.status === "failed" && <div className="muted">{i.last_error}</div>}</>],
        ["Check", (i: any) => <>{num(i.checked.accepted)} rows ready, {num(i.checked.rejected)} rejected
          {Object.entries(i.checked.reasons || {}).map(([k, v]) => <div className="muted" key={k}>{num(v)} × {REASONS[k] ?? k}</div>)}
          {i.checked.assumed_dates > 0 && <div className="muted">{num(i.checked.assumed_dates)} with an assumed date</div>}</>],
        ["Result", (i: any) => { const r = RESULTS.filter(([k]) => i.result[k]); return r.length ? r.map(([k, l]) => <div key={k}>{num(i.result[k])} {l}</div>) : "—"; }],
        ["", (i: any) => <div className="row">
          {i.status === "open" && i.checked.accepted > 0 && <button disabled={a.busy} onClick={() => start(i)}>Start import</button>}
          {i.status === "failed" && <button disabled={a.busy} onClick={() => act(() => api.post(`/v1/imports/${i.import_id}/retry`))}>Retry</button>}
          {["open", "running", "failed"].includes(i.status) && <button className="secondary" disabled={a.busy} onClick={() => act(() => api.post(`/v1/imports/${i.import_id}/cancel`))}>Cancel</button>}
          {(i.checked.rejected > 0 || i.result.kept_refusal > 0 || i.result.held_for_guardian > 0) && <button className="secondary" onClick={() => a.run(async () => download(`${i.name}-issues.csv`, await api.get<Blob>(`/v1/imports/${i.import_id}/issues?format=csv&limit=100000`), "text/csv"))}>Rows to fix</button>}
          {i.parts.applied > 0 && <Verify path={`/v1/imports/${i.import_id}/verify`} />}
        </div>]]} /></div>
      <NewImport onDone={list.reload} />
    </div>
  );
}

function Verify({ path }: { path: string }) {
  const a = useAction();
  const [r, setR] = useState<any>(null);
  return <>{r ? <Badge v={r.valid ? "valid" : "broken"} label={r.valid ? "proof valid" : "proof broken"} />
    : <button className="secondary" disabled={a.busy} onClick={() => a.run(() => api.get(path)).then((x) => x && setR(x))}>Check proof</button>}{a.error && <span className="muted">{a.error}</span>}</>;
}

function NewImport({ onDone }: { onDone: () => void }) {
  const a = useAction();
  const [file, setFile] = useState<File | null>(null);
  const [columns, setColumns] = useState<string[]>([]);
  const [map, setMap] = useState<Record<string, string>>({});
  const [f, setF] = useState({ source_system: "", date_format: "dd/mm/yyyy", default_consented_at: "" });
  const [sent, setSent] = useState<number | null>(null);
  const input = useRef<HTMLInputElement>(null);
  const choose = (x: File | null) => a.run(async () => {
    setFile(x); setColumns([]); setMap({});
    if (!x) return;
    for await (const r of records(x)) {
      const h = cells(r.text.replace(/^\ufeff/, ""));
      setColumns(h);
      setMap(Object.fromEntries(FIELDS.filter(([k]) => h.includes(k)).map(([k]) => [k, k])));
      break;
    }
  });
  const upload = (e: React.FormEvent) => { e.preventDefault(); if (!file) return; a.run(async () => {
    const mapping = Object.fromEntries(Object.entries(map).filter(([, c]) => c).map(([k, c]) => [c, k]));
    const imp = await api.post("/v1/imports", { name: file.name.slice(0, 120), source_system: f.source_system,
      options: { mapping, date_format: f.date_format, default_consented_at: f.default_consented_at || null } });
    let header = "", rows: string[] = [], first = 2, part = 1, total = 0;
    const send = async () => {
      await call("PUT", `/v1/imports/${imp.import_id}/parts/${part++}${qs({ first_line: first })}`, new Blob([header, "\n", rows.join("\n"), "\n"]));
      total += rows.length; setSent(total); rows = [];
    };
    setSent(0);
    try {
      for await (const r of records(file)) {
        if (!header) { header = r.text; continue; }
        if (!r.text.trim()) continue;
        if (!rows.length) first = r.line;
        rows.push(r.text);
        if (rows.length === PART_ROWS) await send();
      }
      if (rows.length) await send();
      setFile(null); setColumns([]); if (input.current) input.current.value = "";
    } catch (x) {
      await api.post(`/v1/imports/${imp.import_id}/cancel`).catch(() => undefined);  // no half-uploaded file is left behind
      throw x;
    } finally { setSent(null); onDone(); }
  }); };
  return (
    <form onSubmit={upload}>
      <h3>New import</h3>
      <p className="muted">A CSV file (UTF-8) with one row per customer and purpose. The file is checked first; nothing is recorded until you start the import.{" "}
        <a href="#" onClick={(e) => { e.preventDefault(); download("import-template.csv", TEMPLATE, "text/csv"); }}>Download a template</a></p>
      <Err msg={a.error} />
      <div className="fields">
        <Field label="CSV file"><input ref={input} type="file" accept=".csv,text/csv" required onChange={(e) => choose(e.target.files?.[0] ?? null)} /></Field>
        <Field label="Where the records come from"><input required placeholder="Core banking" value={f.source_system} onChange={(e) => setF({ ...f, source_system: e.target.value })} /></Field>
        <Field label="Dates are written as"><select value={f.date_format} onChange={(e) => setF({ ...f, date_format: e.target.value })}>
          <option value="dd/mm/yyyy">31/12/2021</option><option value="dd-mm-yyyy">31-12-2021</option><option value="iso">2021-12-31</option></select></Field>
        <Field label="Date for rows without one (marked as assumed)"><input type="date" value={f.default_consented_at} onChange={(e) => setF({ ...f, default_consented_at: e.target.value })} /></Field>
      </div>
      {columns.length > 0 && <><h3>Match your columns</h3><div className="fields">
        {FIELDS.map(([k, l]) => <Field key={k} label={l}><select required={k === "principal_ref"} value={map[k] ?? ""} onChange={(e) => setMap({ ...map, [k]: e.target.value })}>
          <option value="">not in the file</option>{columns.filter(Boolean).map((c, i) => <option key={i} value={c}>{c}</option>)}</select></Field>)}</div></>}
      <button disabled={a.busy || !columns.length}>Upload and check</button>
      {sent !== null && <span role="status"> {num(sent)} rows checked…</span>}
    </form>
  );
}

// ------------------------------------------------------------------ campaigns
const AUDIENCES: [string, string][] = [["without_notice", "People who consented but have no recorded notice"], ["older_notice", "People who consented under an older notice"], ["all_granted", "Everyone with a current consent"]];

function Campaigns({ onChange, tick }: { onChange: () => void; tick: number }) {
  const list = usePolled("/v1/renotice-campaigns", (c) => ["preparing", "running"].includes(c.status), onChange);
  const a = useAction();
  const [preview, setPreview] = useState<any>(null);
  const act = (c: any, what: string) => a.run(() => api.post(`/v1/renotice-campaigns/${c.campaign_id}/${what}`)).then(() => { list.reload(); onChange(); });
  const look = (c: any) => a.run(() => api.get(`/v1/renotice-campaigns/${c.campaign_id}/preview`)).then((p) => p && setPreview({ ...p, c }));
  return (
    <div className="card">
      <h3>Re-notice campaigns</h3>
      <Err msg={a.error || list.error} />
      <div className="scroll"><Table rows={list.data} empty="No campaigns yet." cols={[
        ["Campaign", (c: any) => <>{c.name}<div className="muted">{c.notice_code} v{c.notice_version} · {c.channels.join(", then ")} · {c.no_response === "expire" ? "consent ends" : "consent stays"} after {c.respond_days} days without an answer</div></>],
        ["Status", (c: any) => <Badge v={c.status} />],
        ["Told", (c: any) => { const p = c.progress, pct = p.recipients ? Math.round(100 * p.notified / p.recipients) : 0; return c.status === "draft" ? "—" : <>
          <div className="meter" role="meter" aria-label={`${c.name}: share of people told`} aria-valuemin={0} aria-valuemax={100} aria-valuenow={pct}><span style={{ width: `${pct}%`, background: "var(--accent)" }} /></div>
          {num(p.notified)} of {num(p.recipients)} ({pct}%){p.unreachable + p.needs_guardian > 0 && <div className="muted">{num(p.unreachable)} not reachable, {num(p.needs_guardian)} need a guardian</div>}</>; }],
        ["Answers", (c: any) => { const p = c.progress; return c.status === "draft" ? "—" : <>{num(p.opened)} opened, {num(p.responded)} answered
          <div className="muted">{num(p.confirmed)} kept, {num(p.partly_withdrawn)} kept some, {num(p.withdrawn)} withdrew{p.expired > 0 && `, ${num(p.expired)} ended`}</div></>; }],
        ["", (c: any) => <div className="row">
          {c.status === "draft" && <button disabled={a.busy} onClick={() => look(c)}>Review and launch</button>}
          {["preparing", "running"].includes(c.status) && <button className="secondary" disabled={a.busy} onClick={() => act(c, "pause")}>Pause</button>}
          {c.status === "paused" && <button disabled={a.busy} onClick={() => act(c, "resume")}>Resume</button>}
          {["draft", "preparing", "running", "paused"].includes(c.status) && <button className="secondary" disabled={a.busy} onClick={() => confirm("End this campaign? It can't be started again.") && act(c, "cancel")}>Cancel</button>}
          {c.progress.unreachable + c.progress.needs_guardian > 0 && <button className="secondary" onClick={() => a.run(async () => download(`${c.name}-not-reached.csv`, await api.get<Blob>(`/v1/renotice-campaigns/${c.campaign_id}/unreachable?limit=100000`), "text/csv"))}>List of people not reached</button>}
          {c.progress.notified > 0 && <Verify path={`/v1/renotice-campaigns/${c.campaign_id}/verify`} />}
        </div>]]} /></div>
      {preview && <section aria-label="Campaign preview">
        <h3>Review: {preview.c.name}</h3>
        <p><strong>{num(preview.reachable)} of {num(preview.people)} people will get a message</strong> ({Object.entries(preview.first_channel).map(([k, v]) => `${num(v)} by ${k}`).join(", ")}).
          {" "}{num(preview.no_contact)} have no usable contact and {num(preview.needs_guardian)} need a guardian. Languages: {Object.entries(preview.by_locale).map(([k, v]) => `${k} ${num(v)}`).join(", ") || "none"}.</p>
        {Object.entries(preview.sample).map(([k, m]: any) => <div key={k}><strong>{k}{k === "email" && `: ${m.subject}`}</strong><pre className="sample" tabIndex={0}>{m.body}</pre></div>)}
        <div className="row"><button disabled={a.busy || !preview.people} onClick={() => act(preview.c, "launch").then(() => setPreview(null))}>Send to {num(preview.reachable)} people</button>
          <button className="secondary" onClick={() => setPreview(null)}>Not now</button></div>
      </section>}
      <NewCampaign onDone={list.reload} tick={tick} />
    </div>
  );
}

function NewCampaign({ onDone, tick }: { onDone: () => void; tick: number }) {
  const notices = useLoad(() => api.get("/v1/notices"));
  const imports = useLoad(() => api.get("/v1/imports"), [tick]);
  const a = useAction();
  const blank = { name: "", notice_code: "", audience: "without_notice", import_id: "", channels: "email,sms", no_response: "keep", respond_days: 30, reminder_days: "7", rate_per_hour: 20000 };
  const [f, setF] = useState(blank);
  const set = (k: string) => (e: any) => setF({ ...f, [k]: e.target.value });
  const save = (e: React.FormEvent) => { e.preventDefault(); a.run(() => api.post("/v1/renotice-campaigns", { ...f, import_id: f.import_id || null, channels: f.channels.split(","),
    respond_days: Number(f.respond_days), rate_per_hour: Number(f.rate_per_hour), reminder_days: f.reminder_days.split(",").map((s) => s.trim()).filter(Boolean).map(Number) }))
    .then((r) => { if (r) { setF(blank); onDone(); } }); };
  const live = (notices.data || []).filter((n: any) => n.status === "published");
  return (
    <form onSubmit={save}>
      <h3>New campaign</h3>
      <Err msg={a.error} />
      <div className="fields">
        <Field label="Campaign name"><input required value={f.name} onChange={set("name")} /></Field>
        <Field label="Notice to send"><select required value={f.notice_code} onChange={set("notice_code")}><option value="">Choose…</option>{live.map((n: any) => <option key={n.notice_code} value={n.notice_code}>{n.notice_code} v{n.version}</option>)}</select></Field>
        <Field label="Who gets it"><select value={f.audience} onChange={set("audience")}>{AUDIENCES.map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select></Field>
        <Field label="Only from one import"><select value={f.import_id} onChange={set("import_id")}><option value="">Any</option>{(imports.data || []).filter((i: any) => i.parts.applied).map((i: any) => <option key={i.import_id} value={i.import_id}>{i.name}</option>)}</select></Field>
        <Field label="Channels"><select value={f.channels} onChange={set("channels")}><option value="email,sms">Email, then SMS</option><option value="sms,email">SMS, then email</option><option value="email">Email only</option><option value="sms">SMS only</option></select></Field>
        <Field label="If someone does not answer"><select value={f.no_response} onChange={set("no_response")}><option value="keep">Their consent stays (Section 5(2))</option><option value="expire">Their consent ends</option></select></Field>
        <Field label="Days to answer"><input type="number" min={7} max={180} required value={f.respond_days} onChange={set("respond_days")} /></Field>
        <Field label="Reminders after (days, comma separated)"><input value={f.reminder_days} pattern="\s*(\d+\s*(,\s*\d+\s*)*)?" onChange={set("reminder_days")} /></Field>
        <Field label="Messages an hour, at most"><input type="number" min={1} max={1000000} required value={f.rate_per_hour} onChange={set("rate_per_hour")} /></Field>
      </div>
      <button disabled={a.busy}>Save draft</button>
    </form>
  );
}
