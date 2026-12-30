import { useEffect, useState } from "react";
import { Link, useLocation, useParams } from "react-router-dom";
import { api, qs } from "../api";
import { Badge, Err, fmtDate, useAction, useLoad } from "../ui";
import { translator } from "./i18n";

// Languages the notice itself can be read in (Section 5(3)). The words around it are in English or Hindi for now.
const LANGUAGES: [string, string][] = [["en-IN", "English"], ["as-IN", "অসমীয়া"], ["bn-IN", "বাংলা"], ["brx-IN", "बड़ो"], ["doi-IN", "डोगरी"],
  ["gu-IN", "ગુજરાતી"], ["hi-IN", "हिन्दी"], ["kn-IN", "ಕನ್ನಡ"], ["ks-IN", "کٲشُر"], ["kok-IN", "कोंकणी"], ["mai-IN", "मैथिली"], ["ml-IN", "മലയാളം"],
  ["mni-IN", "ꯃꯤꯇꯩꯂꯣꯟ"], ["mr-IN", "मराठी"], ["ne-IN", "नेपाली"], ["or-IN", "ଓଡ଼ିଆ"], ["pa-IN", "ਪੰਜਾਬੀ"], ["sa-IN", "संस्कृतम्"], ["sat-IN", "ᱥᱟᱱᱛᱟᱲᱤ"],
  ["sd-IN", "سنڌي"], ["ta-IN", "தமிழ்"], ["te-IN", "తెలుగు"], ["ur-IN", "اردو"]];

/** The page behind a personal link in a re-notice message: read the notice, then keep or withdraw each consent. */
export default function Notice() {
  const { slug = "" } = useParams();
  const token = useLocation().hash.slice(1);  // after the #, so it is never in a server's access log
  return <Page key={token} slug={slug} token={token} />;
}

function Page({ slug, token }: { slug: string; token: string }) {
  const [locale, setLocale] = useState("");
  const [picked, setPicked] = useState<Record<string, string>>({});
  const [saved, setSaved] = useState<any>(null);
  const url = `/v1/public/${slug}/renotice`;
  const page = useLoad(() => api.get(url + qs({ locale }), token), [url, locale]);
  const a = useAction();
  const d = page.data && saved ? { ...page.data, items: page.data.items.map((i: any) => ({ ...i, status: saved.items.find((s: any) => s.purpose === i.purpose)?.status ?? i.status })) } : page.data;
  const shown = locale || d?.locale || "en-IN";
  const t = translator(shown === "hi-IN" ? "hi" : "en");
  useEffect(() => { document.documentElement.lang = shown === "hi-IN" ? "hi-IN" : "en-IN"; document.title = t("n_title"); }, [shown]); // eslint-disable-line react-hooks/exhaustive-deps
  if (!d) return (
    <div className="portal"><main className="card"><h1 className="page-title">{t("n_title")}</h1>
      {page.error ? <><p role="alert">{t("n_bad")}</p><p><Link to={`/portal/${slug}`}>{t("n_portal")}</Link></p></> : <p>{t("loading")}</p>}</main></div>);
  const first = d.items[0];
  const save = async (e: React.FormEvent) => {
    e.preventDefault();
    const decisions = d.items.filter((i: any) => picked[i.purpose]).map((i: any) => ({ purpose: i.purpose, status: picked[i.purpose] }));
    const r = await a.run(() => api.post(url, { decisions, locale: shown }, token));
    if (r) { setSaved(r); setPicked({}); window.scrollTo(0, 0); }
  };
  return (
    <div className="portal">
      <div className="row" style={{ justifyContent: "flex-end" }}>
        <label className="muted">{t("language")}{" "}<select value={shown} onChange={(e) => setLocale(e.target.value)} style={{ width: "auto" }}>
          {LANGUAGES.map(([v, n]) => <option key={v} value={v}>{n}</option>)}</select></label>
      </div>
      <main>
        <h1 className="page-title">{d.data_fiduciary}: {t("n_title")}</h1>
        {saved && <div className="done" role="status"><strong>{t("n_saved")}</strong> {t("n_change")}</div>}
        <Err msg={a.error || page.error} />
        <p>{t(d.legacy ? "n_legacy" : "n_updated", { org: d.data_fiduciary })}</p>
        {!d.responded_at && !saved && <p>{t(d.no_response === "expire" ? "n_expire" : "n_keep", { d: fmtDate(d.respond_by) })}</p>}
        {d.guardian_needed && <p className="error">{t("n_guardian")}</p>}
        <form onSubmit={save}>
          {d.items.map((i: any) => (
            <section className="card" key={i.purpose}>
              <div lang={i.locale} dir={["ur-IN", "ks-IN", "sd-IN"].includes(i.locale) ? "rtl" : "ltr"}><h2>{i.title}</h2><p>{i.description}</p></div>
              {i.fallback && shown !== "en-IN" && <p className="muted">{t("n_english")}</p>}
              <p><strong>{t("n_used")}</strong> {i.data_items.join(", ")}<br /><strong>{t("n_for")}</strong> {i.services_enabled}<br />
                <strong>{t("n_now")}</strong> <Badge v={i.status} label={t(`s_${i.status}` as any)} /> {i.essential && t("needed")}</p>
              {!i.essential && !d.guardian_needed && <fieldset className="choice"><legend>{t("n_choice")}</legend>
                {(["granted", "withdrawn"] as const).map((v) => <label key={v}><input type="radio" name={i.purpose} value={v} required={i.status === "granted"}
                  checked={picked[i.purpose] === v} onChange={() => setPicked({ ...picked, [i.purpose]: v })} />
                  {t(v === "granted" ? "n_choice_keep" : "n_choice_stop")}</label>)}</fieldset>}
            </section>
          ))}
          {!d.guardian_needed && <button disabled={a.busy || !Object.keys(picked).length}>{t("n_save")}</button>}
        </form>
        <p className="muted">{t("questions")} {d.dpo_contact?.name} {d.dpo_contact?.email} {d.dpo_contact?.phone}<br />
          {first && <><a href={first.rights_url}>{t("n_rights")}</a> · <a href={first.board_complaint_url}>{t("n_board")}</a> · </>}
          <Link to={`/portal/${slug}`}>{t("n_portal")}</Link></p>
      </main>
    </div>
  );
}
