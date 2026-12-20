import { useState } from "react";
import { type Approval, api } from "../api";
import { useI18n } from "../i18n";
import { Action, Badge, Loading, Pre, Section, useData, when } from "../ui";

export function Approvals() {
  const { t } = useI18n();
  const pending = useData(() => api.approvals("pending"), []);
  const all = useData(() => api.approvals(), []);
  return (
    <div className="stack">
      <Section title={t("approvals.pending")}>
        <Loading data={pending.data} error={pending.error}>
          {(rows) => (
            <div className="stack" data-testid="pending-approvals">
              {rows.map((a) => (
                <PendingApproval
                  key={a.id}
                  a={a}
                  onDecided={() => {
                    pending.reload();
                    all.reload();
                  }}
                />
              ))}
            </div>
          )}
        </Loading>
      </Section>
      <Section title={t("approvals.decided")}>
        <Loading data={all.data?.filter((a) => a.status !== "pending")} error={all.error}>
          {(rows) => (
            <table>
              <tbody>
                {rows.map((a) => (
                  <tr key={a.id}>
                    <td>
                      <Badge value={a.status} />
                    </td>
                    <td>
                      <code>{a.kind}</code>
                    </td>
                    <td>{a.decided_by}</td>
                    <td>{a.reason}</td>
                    <td className="muted">{when(a.created_at)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </Loading>
      </Section>
    </div>
  );
}

function PendingApproval({ a, onDecided }: { a: Approval; onDecided: () => void }) {
  const { t } = useI18n();
  const preview = useData(() => api.preview(a.id), [a.id], false);
  const [reason, setReason] = useState("");
  return (
    <article className="approval" data-testid={`approval-${a.id}`}>
      <header className="row">
        <Badge value={a.kind} />
        <span>
          {t("approvals.requestedBy")} <strong>{a.requested_by}</strong>
        </span>
        <span className="muted">{when(a.created_at)}</span>
      </header>
      <h3>{t("approvals.preview")}</h3>
      <Loading data={preview.data} error={preview.error}>
        {(p) =>
          p.command ? (
            <>
              <p>{t("approvals.command")}</p>
              <Pre text={p.command} label="command" />
              {typeof p.payload.reason === "string" ? (
                <p className="muted">{p.payload.reason}</p>
              ) : null}
            </>
          ) : (
            <>
              <Pre text={p.stat || JSON.stringify(p.payload, null, 2)} label="stat" />
              {p.diff ? (
                <details>
                  <summary>diff</summary>
                  <Pre text={p.diff} label="diff" />
                </details>
              ) : null}
              {p.diff_truncated ? <p className="muted">{t("approvals.diffTruncated")}</p> : null}
            </>
          )
        }
      </Loading>
      <div className="row">
        <label className="grow">
          {t("common.reason")}
          <input value={reason} onChange={(e) => setReason(e.target.value)} />
        </label>
        <Action
          kind="primary"
          label={t("approvals.approve")}
          run={() => api.decide(a.id, true, reason)}
          onDone={onDecided}
        />
        <Action
          kind="danger"
          label={t("approvals.reject")}
          run={() => api.decide(a.id, false, reason)}
          onDone={onDecided}
        />
      </div>
    </article>
  );
}
