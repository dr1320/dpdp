import { useState } from "react";
import { api } from "../api";
import { Badge, Err, Field, Table, download, fmtDate, useAction, useLoad } from "../ui";

// RBI and IRDAI: statutory retention and the outsourcing register. Both cards show only while a sector pack is on.
const csv = (rows: any[]) => {
  const cols = ["code", "provider", "activity", "kind", "material", "materiality_reason", "started_on", "ends_on", "contract_ref", "clauses", "subcontractors",
    "data_locations", "exit_plan_ref", "approved_by", "approved_on", "last_review", "last_audit", "last_exit_test", "next_review_due", "ended_on", "gaps"];
  const cell = (v: any) => {
    const s = String(Array.isArray(v) ? v.map((x) => x?.label ?? x).join("; ") : v ?? "");
    return `"${(/^[=+\-@]/.test(s) ? `'${s}` : s).replace(/"/g, '""')}"`;  // a leading = would run as a formula in Excel
  };
  return [cols.join(","), ...rows.map((r) => cols.map((c) => cell(r[c])).join(","))].join("\n");
};
const words = (s: string) => s.replace(/_/g, " ");
const list = (s: string) => s.split(",").map((x) => x.trim()).filter(Boolean);

export function StatutoryRetention({ onChange }: { onChange: () => void }) {
  const rules = useLoad(() => api.get("/v1/retention/statutory"));
  const held = useLoad(() => api.get("/v1/retention/held"));
  const a = useAction();
  const today = new Date().toISOString().slice(0, 10);
  const [ev, setEv] = useState({ principal_ref: "", event: "relationship_ended", occurred_on: today, amount_inr: "", reference: "" });
  if (rules.error || held.error) return <Err msg={rules.error || held.error} />;
  if (!rules.data?.length && !held.data?.length) return null;
  const years = (r: any) => r.bands ? r.bands.map((b: any) => b.years).join(", ") + " years by claim amount" : `${r.years} years`;
  return (
    <div className="card">
      <h3>Records RBI or IRDAI make you keep</h3>
      <p className="muted">An erasure keeps what these rules cover and erases the rest. The period starts on the date you record below; until then the data is kept.</p>
      <Err msg={a.error} />
      <Table rows={rules.data} empty="No sector rules are on." cols={[["Records", (r: any) => <>{r.label} <span className="muted">{r.ref}</span></>], ["Kept for", years], ["Starts when", (r: any) => words(r.from)],
        ["Your data categories", (r: any) => <>{r.categories.join(", ")} {r.assets ? <span className="muted">({r.assets} in the data map)</span> : <Badge v="missing" label="none in the data map" />}</>],
        ["", (r: any) => <button className="secondary" disabled={a.busy} aria-label={`Change the data categories for ${r.label}`} onClick={() => { const v = prompt("Your data map's category names for these records, separated by commas", r.categories.join(", "));
          if (v && list(v).length) a.run(() => api.put(`/v1/retention/statutory/${r.regime}/${r.id}`, { data_categories: list(v) })).then(rules.reload); }}>Change</button>]]} />
      <h3>Kept after an erasure</h3>
      <Table rows={held.data} empty="Nothing is being kept." cols={[["Request or customer", (t: any) => <span className="mono">{t.request ?? t.principal_token}</span>], ["Where", (t: any) => t.target], ["Data", (t: any) => t.categories.join(", ")],
        ["Keep until", (t: any) => t.retain_until ? fmtDate(t.retain_until) : t.waiting_for.length ? `unknown: record ${t.waiting_for.map(words).join(", ")}` : "no rule applies now"],
        ["", (t: any) => t.releasable && <button className="danger" disabled={a.busy} onClick={() => confirm(`Erase ${t.categories.join(", ")} in ${t.target}? This cannot be undone.`)
          && a.run(() => api.post(`/v1/retention/held/${t.task_id}/release`)).then(() => { held.reload(); onChange(); })}>Erase now</button>]]} />
      <h3>Record a starting date</h3>
      <form className="row" onSubmit={(e) => { e.preventDefault(); a.run(() => api.post("/v1/retention/events", { ...ev, amount_inr: ev.event === "claim_settled" && ev.amount_inr ? ev.amount_inr : null, reference: ev.reference || null }))
        .then((r) => { if (r) { setEv({ ...ev, principal_ref: "", amount_inr: "", reference: "" }); held.reload(); } }); }}>
        <Field label="Customer reference"><input required value={ev.principal_ref} onChange={(e) => setEv({ ...ev, principal_ref: e.target.value })} /></Field>
        <Field label="What happened"><select value={ev.event} onChange={(e) => setEv({ ...ev, event: e.target.value })}>
          <option value="relationship_ended">Last account closed, relationship ended</option><option value="last_transaction">Last transaction</option>
          <option value="policies_ended">Last policy ended</option><option value="claim_settled">Claim settled</option></select></Field>
        <Field label="Date"><input type="date" required max={today} value={ev.occurred_on} onChange={(e) => setEv({ ...ev, occurred_on: e.target.value })} /></Field>
        {ev.event === "claim_settled" && <Field label="Claim amount (Rs)"><input type="number" min={0} value={ev.amount_inr} onChange={(e) => setEv({ ...ev, amount_inr: e.target.value })} /></Field>}
        <Field label="Account or claim number"><input value={ev.reference} onChange={(e) => setEv({ ...ev, reference: e.target.value })} /></Field>
        <button disabled={a.busy}>Record</button>
      </form>
    </div>
  );
}

export function OutsourcingRegister({ processors }: { processors: any[] }) {
  const laws = useLoad(() => api.get("/v1/outsourcing/clauses"));
  const reg = useLoad(() => api.get("/v1/outsourcing"));
  const a = useAction();
  const today = new Date().toISOString().slice(0, 10);
  const blank = { code: "", processor_code: "", activity: "", kind: "it", material: "true", materiality_reason: "", started_on: today, contract_ref: "", exit_plan_ref: "", data_locations: "IN", approved_by: "", approved_on: "" };
  const [f, setF] = useState(blank);
  const [clauses, setClauses] = useState<string[]>([]);
  const [open, setOpen] = useState<string | null>(null);
  const [rev, setRev] = useState({ kind: "review", performed_on: today, summary: "", outcome: "ok", evidence_ref: "" });
  if (laws.error || reg.error) return <Err msg={laws.error || reg.error} />;
  if (!laws.data?.clauses.length && !reg.data?.length) return null;
  const x = reg.data?.find((r: any) => r.code === open);
  const text = (k: keyof typeof blank, label: string, required = false, type = "text") =>
    <Field label={label}><input type={type} required={required} value={f[k]} onChange={(e) => setF({ ...f, [k]: e.target.value })} /></Field>;
  const add = (e: React.FormEvent) => {
    e.preventDefault();
    a.run(() => api.post("/v1/outsourcing", { ...f, material: f.material === "true", clauses, data_locations: list(f.data_locations), contract_ref: f.contract_ref || null,
      exit_plan_ref: f.exit_plan_ref || null, approved_by: f.approved_by || null, approved_on: f.approved_on || null }))
      .then((r: any) => { if (r) { setF(blank); setClauses([]); setOpen(r.code); reg.reload(); } });
  };
  return (
    <div className="card">
      <div className="row" style={{ justifyContent: "space-between" }}><h3>Outsourcing register (RBI, IRDAI)</h3>
        {reg.data && reg.data.length > 0 && <button className="secondary" onClick={() => download("outsourcing-register.csv", csv(reg.data!), "text/csv")}>Export CSV</button>}</div>
      <Err msg={a.error} />
      <Table rows={reg.data} empty="No arrangements recorded." cols={[["Arrangement", (r: any) => <a href="#" onClick={(e) => { e.preventDefault(); setOpen(r.code); }}>{r.code}</a>], ["Provider", (r: any) => r.provider],
        ["Activity", (r: any) => r.activity], ["Material", (r: any) => r.material ? "yes" : "no"], ["Next review", (r: any) => fmtDate(r.next_review_due)],
        ["Gaps", (r: any) => r.ended_on ? `ended ${fmtDate(r.ended_on)}` : r.gaps.length ? <Badge v="missing" label={String(r.gaps.length)} /> : <Badge v="ok" label="none" />]]} />
      {x && <>
        <h3>{x.code}</h3>
        <p className="muted">{x.material ? "Material" : "Not material"}: {x.materiality_reason}</p>
        <Table rows={x.gaps} empty="No gaps." cols={[["What is missing", (g: any) => g.label], ["Rule", (g: any) => g.ref || "—"]]} />
        <form className="row" onSubmit={(e) => { e.preventDefault(); a.run(() => api.post(`/v1/outsourcing/${x.code}/reviews`, { ...rev, evidence_ref: rev.evidence_ref || null })).then((r) => { if (r) { setRev({ ...rev, summary: "", evidence_ref: "" }); reg.reload(); } }); }}>
          <Field label="Evidence of"><select value={rev.kind} onChange={(e) => setRev({ ...rev, kind: e.target.value })}><option value="review">review</option><option value="audit">audit</option><option value="exit_test">exit test</option></select></Field>
          <Field label="Done on"><input type="date" required max={today} value={rev.performed_on} onChange={(e) => setRev({ ...rev, performed_on: e.target.value })} /></Field>
          <Field label="Result"><select value={rev.outcome} onChange={(e) => setRev({ ...rev, outcome: e.target.value })}><option value="ok">ok</option><option value="issues_found">issues found</option><option value="failed">failed</option></select></Field>
          <Field label="Summary of the review"><input required minLength={5} value={rev.summary} onChange={(e) => setRev({ ...rev, summary: e.target.value })} /></Field>
          <Field label="Report location"><input value={rev.evidence_ref} onChange={(e) => setRev({ ...rev, evidence_ref: e.target.value })} /></Field>
          <button disabled={a.busy}>Record</button>
        </form>
      </>}
      {laws.data && laws.data.clauses.length > 0 && <>
        <h3>Add an arrangement</h3>
        {laws.data.not_allowed.map((n: any) => <p className="muted" key={n.regime}>May not be outsourced: {n.label} ({n.regime}, {n.ref}).</p>)}
        <form onSubmit={add}>
          <div className="row">
            {text("code", "Short code, e.g. loan-platform", true)}
            <Field label="Provider"><select required value={f.processor_code} onChange={(e) => setF({ ...f, processor_code: e.target.value })}><option value="">Choose…</option>{processors.map((p) => <option key={p.code} value={p.code}>{p.legal_name}</option>)}</select></Field>
            {text("activity", "What is outsourced", true)}
            <Field label="Kind"><select value={f.kind} onChange={(e) => setF({ ...f, kind: e.target.value })}><option value="it">IT services</option><option value="financial">Financial services</option><option value="other">Other</option></select></Field>
          </div>
          <div className="row">
            <Field label="Material?"><select value={f.material} onChange={(e) => setF({ ...f, material: e.target.value })}><option value="true">Yes</option><option value="false">No</option></select></Field>
            {text("materiality_reason", "Why it is or is not material", true)}
            {text("started_on", "Started on", true, "date")}
            {text("data_locations", "Countries holding the data", true)}
          </div>
          <div className="row">
            {text("contract_ref", "Contract reference")}{text("exit_plan_ref", "Exit plan reference")}{text("approved_by", "Approved by")}{text("approved_on", "Approved on", false, "date")}
          </div>
          <fieldset style={{ border: 0, padding: 0, margin: "0 0 12px" }}><legend>The contract has</legend>
            {laws.data.clauses.filter((c: any) => c.kinds.includes(f.kind)).map((c: any) => <label className="row" key={c.id} style={{ alignItems: "center", gap: 8 }}>
              <input type="checkbox" style={{ width: "auto" }} checked={clauses.includes(c.id)} onChange={(e) => setClauses(e.target.checked ? [...clauses, c.id] : clauses.filter((i) => i !== c.id))} />{c.label}</label>)}
          </fieldset>
          <button disabled={a.busy}>Add arrangement</button>
        </form>
      </>}
    </div>
  );
}
