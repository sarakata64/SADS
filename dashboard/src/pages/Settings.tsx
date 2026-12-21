import { useState } from "react";
import { api, setToken } from "../api";
import { type Lang, useI18n } from "../i18n";
import {
  disableNotifications,
  enableNotifications,
  notificationsOn,
  notificationsSupported,
} from "../notify";
import { SchedulerCard } from "../scheduler";
import { Loading, Section, useData } from "../ui";
import { WebhooksCard } from "../webhooks";

export function Settings() {
  const { t, lang, setLang } = useI18n();
  const health = useData(() => api.health(), [], false);
  const [notify, setNotify] = useState(notificationsOn);
  const [denied, setDenied] = useState(false);
  const toggle = async () => {
    if (notify) {
      disableNotifications();
      setNotify(false);
      return;
    }
    const on = await enableNotifications();
    setNotify(on);
    setDenied(!on);
  };
  return (
    <div className="stack">
    <SchedulerCard detailed />
    <Section title={t("nav.settings")}>
      <dl className="facts">
        <dt>{t("settings.language")}</dt>
        <dd>
          <select value={lang} onChange={(e) => setLang(e.target.value as Lang)}>
            <option value="en">English</option>
            <option value="fr">Français</option>
          </select>
        </dd>
        <dt>{t("settings.notifications")}</dt>
        <dd>
          {notificationsSupported() ? (
            <>
              <label className="inline">
                <input type="checkbox" checked={notify} onChange={toggle} />
                {t("settings.notificationsHelp")}
              </label>
              {denied ? <p className="error">{t("settings.notificationsDenied")}</p> : null}
            </>
          ) : (
            <span className="muted">{t("settings.notificationsUnsupported")}</span>
          )}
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
    <Section title={t("settings.providersTitle")}>
      <p className="muted">{t("settings.providersHelp")}</p>
      <a className="btn btn-secondary" href="#/providers">
        {t("nav.providers")}
      </a>
    </Section>
    <WebhooksCard />
    </div>
  );
}
