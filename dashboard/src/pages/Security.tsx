import { useState } from "react";
import { api } from "../api";
import { useI18n } from "../i18n";
import { Badge, Loading, Section, useData, when } from "../ui";

export function Security() {
  const { t } = useI18n();
  const chain = useData(() => api.verifyAudit(), []);
  const [deniedOnly, setDeniedOnly] = useState(false);
  const [before, setBefore] = useState<number>();
  const audit = useData(
    () => api.audit({ decision: deniedOnly ? "deny" : undefined, before }),
    [deniedOnly, before],
  );
  return (
    <div className="stack">
      <Section title={t("security.chain")}>
        <Loading data={chain.data} error={chain.error}>
          {(c) =>
            c.ok ? (
              <p className="ok" data-testid="chain-status">
                {t("security.intact", { n: c.checked })}
              </p>
            ) : (
              <p className="error" data-testid="chain-status">
                {t("security.broken", { seq: c.first_broken_seq ?? "?", detail: c.detail })}
              </p>
            )
          }
        </Loading>
      </Section>
      <Section
        title={t("nav.security")}
        actions={
          <label className="inline">
            <input
              type="checkbox"
              checked={deniedOnly}
              onChange={(e) => {
                setBefore(undefined);
                setDeniedOnly(e.target.checked);
              }}
            />{" "}
            {t("security.deniedOnly")}
          </label>
        }
      >
        <Loading data={audit.data} error={audit.error}>
          {(rows) => (
            <>
              <table data-testid="audit-table">
                <thead>
                  <tr>
                    <th>#</th>
                    <th>{t("security.decision")}</th>
                    <th>{t("security.actor")}</th>
                    <th>{t("security.action")}</th>
                    <th>{t("security.target")}</th>
                    <th />
                  </tr>
                </thead>
                <tbody>
                  {rows.map((a) => (
                    <tr key={a.seq}>
                      <td>{a.seq}</td>
                      <td>
                        <Badge value={a.decision} />
                      </td>
                      <td>{a.actor}</td>
                      <td>
                        <code>{a.action}</code>
                      </td>
                      <td>
                        <code>{a.target}</code>
                        {a.reason ? <div className="muted">{a.reason}</div> : null}
                      </td>
                      <td className="muted">{when(a.ts)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
              {rows.length > 0 ? (
                <button
                  type="button"
                  className="btn btn-secondary"
                  onClick={() => setBefore(rows[rows.length - 1]?.seq)}
                >
                  {t("security.older")}
                </button>
              ) : null}
            </>
          )}
        </Loading>
      </Section>
    </div>
  );
}
