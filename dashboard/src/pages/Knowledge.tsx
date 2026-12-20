import { type FormEvent, useEffect, useState } from "react";
import { type KnowledgeDoc, api } from "../api";
import { useI18n } from "../i18n";
import { Action, Badge, ErrorBox, Loading, Pre, Section, useData } from "../ui";

export function Knowledge() {
  const { t } = useI18n();
  const projects = useData(() => api.projects(), [], false);
  const [project, setProject] = useState("");
  const [query, setQuery] = useState("");
  const [submitted, setSubmitted] = useState("");
  const [selected, setSelected] = useState<string>();
  const [notice, setNotice] = useState<string>();
  const listing = useData(
    () =>
      submitted
        ? api.searchKnowledge(submitted, project || undefined).then((hits) =>
            hits.map((h) => ({ doc: h.doc, snippet: h.snippet })),
          )
        : api.knowledge(project || undefined).then((docs) => docs.map((doc) => ({ doc, snippet: "" }))),
    [project, submitted],
    false,
  );

  const search = (e: FormEvent) => {
    e.preventDefault();
    setSelected(undefined);
    setSubmitted(query.trim());
  };

  return (
    <div className="split">
      <div className="stack narrow">
        <Section title={t("nav.knowledge")}>
          <form onSubmit={search} className="stack">
            <label>
              {t("knowledge.scope")}
              <select
                value={project}
                onChange={(e) => {
                  setProject(e.target.value);
                  setSelected(undefined);
                }}
              >
                <option value="">{t("knowledge.globalOnly")}</option>
                {(projects.data ?? []).map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.name}
                  </option>
                ))}
              </select>
            </label>
            <label>
              {t("knowledge.query")}
              <input value={query} onChange={(e) => setQuery(e.target.value)} />
            </label>
            <div className="row">
              <button type="submit" className="btn btn-primary">
                {t("knowledge.search")}
              </button>
              <Action
                label={t("knowledge.reindex")}
                run={() => api.reindexKnowledge(project || undefined)}
                onDone={(r) => {
                  const report = r as { added: number; updated: number; removed: number };
                  setNotice(t("knowledge.reindexed", { ...report }));
                  listing.reload();
                }}
              />
            </div>
          </form>
          <p className="muted">{t("knowledge.scopeNote")}</p>
          {notice ? <p className="ok">{notice}</p> : null}
          <Loading data={listing.data} error={listing.error}>
            {(rows) => (
              <ul className="list" data-testid="knowledge-list">
                {rows.map(({ doc, snippet }) => (
                  <li key={doc.id} className={doc.id === selected ? "selected" : undefined}>
                    <a
                      href="#/knowledge"
                      onClick={(e) => {
                        e.preventDefault();
                        setSelected(doc.id);
                      }}
                    >
                      <Badge value={doc.kind} /> {doc.title}
                      <br />
                      <span className="muted">
                        {doc.scope === "global" ? "global" : "project"} · {doc.source}
                        {snippet ? ` · ${snippet}` : ""}
                      </span>
                    </a>
                  </li>
                ))}
              </ul>
            )}
          </Loading>
        </Section>
      </div>
      <div className="grow">
        {selected ? <DocView id={selected} onChanged={listing.reload} /> : null}
      </div>
    </div>
  );
}

function DocView({ id, onChanged }: { id: string; onChanged: () => void }) {
  const doc = useData(() => api.knowledgeDoc(id), [id], false);
  return (
    <Loading data={doc.data} error={doc.error}>
      {(d) => <DocEditor key={d.id} d={d} onChanged={onChanged} />}
    </Loading>
  );
}

function DocEditor({ d, onChanged }: { d: KnowledgeDoc; onChanged: () => void }) {
  const { t } = useI18n();
  const [title, setTitle] = useState(d.title);
  const [body, setBody] = useState(d.body);
  const [message, setMessage] = useState<string>();
  const [error, setError] = useState<string>();
  useEffect(() => {
    setTitle(d.title);
    setBody(d.body);
  }, [d]);
  const editable = d.source === "captured" || d.source === "promoted";

  const save = async (e: FormEvent) => {
    e.preventDefault();
    setError(undefined);
    try {
      await api.editKnowledge(d.id, title, body);
      setMessage(t("knowledge.saved"));
      onChanged();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  };

  return (
    <Section
      title={d.title}
      actions={
        d.scope !== "global" ? (
          <Action
            label={t("knowledge.promote")}
            run={() => api.promoteKnowledge(d.id)}
            onDone={(a) => setMessage(t("knowledge.promoted", { id: (a as { id: string }).id }))}
          />
        ) : null
      }
    >
      <dl className="facts">
        <dt>{t("knowledge.source")}</dt>
        <dd>
          <Badge value={d.source} /> <code>{d.path}</code>
        </dd>
        <dt>scope</dt>
        <dd>
          <code>{d.scope}</code>
        </dd>
      </dl>
      {message ? (
        <p className="ok" data-testid="knowledge-message">
          {message}
        </p>
      ) : null}
      {error ? <ErrorBox message={error} /> : null}
      {editable ? (
        <form onSubmit={save} className="stack">
          <label>
            {t("knowledge.title")}
            <input value={title} onChange={(e) => setTitle(e.target.value)} required />
          </label>
          <label>
            {t("knowledge.body")}
            <textarea value={body} onChange={(e) => setBody(e.target.value)} rows={14} />
          </label>
          <button type="submit" className="btn btn-primary">
            {t("knowledge.edit")}
          </button>
        </form>
      ) : (
        <>
          <p className="muted">{t("knowledge.readOnly", { source: d.source })}</p>
          <Pre text={d.body} label="knowledge-body" />
        </>
      )}
    </Section>
  );
}
