import { api, setToken } from "../api";
import { type Lang, useI18n } from "../i18n";
import { Loading, Section, useData } from "../ui";

export function Settings() {
  const { t, lang, setLang } = useI18n();
  const health = useData(() => api.health(), [], false);
  return (
    <Section title={t("nav.settings")}>
      <dl className="facts">
        <dt>{t("settings.language")}</dt>
        <dd>
          <select value={lang} onChange={(e) => setLang(e.target.value as Lang)}>
            <option value="en">English</option>
            <option value="fr">Français</option>
          </select>
        </dd>
        <dt>{t("settings.version")}</dt>
        <dd>
          <Loading data={health.data} error={health.error}>
            {(h) => <code>{h.version}</code>}
          </Loading>
        </dd>
      </dl>
      <button type="button" className="btn btn-danger" onClick={() => setToken(null)}>
        {t("settings.logout")}
      </button>
    </Section>
  );
}
