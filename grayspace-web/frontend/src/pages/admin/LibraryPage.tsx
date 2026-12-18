/**
 * The enclave library (GET /api/v1/library/enclaves): what is published for every deployment, by
 * whom, when and from where, with Unpublish for a version or an enclave. Unpublishing takes it out
 * of the library only: the copies deployments made of it are theirs and stay.
 */
import React, { useCallback, useEffect, useState } from 'react';
import { control } from '../../api/control';
import { PublishedEnclave } from '../../types/control';

export const LibraryPage: React.FC = () => {
  const [published, setPublished] = useState<PublishedEnclave[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const load = useCallback(() => control.library().then((l) => { setPublished(l); setError(null); }).catch((err) => setError(err.message)), []);
  useEffect(() => {
    load();
  }, [load]);

  const unpublish = async (slug: string, number?: number) => {
    const what = number === undefined ? `${slug} and every version of it` : `version ${number} of ${slug}`;
    if (!window.confirm(`Unpublish ${what}? Deployments that copied it keep their copies.`)) return;
    try {
      await control.unpublish(slug, number);
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  };

  return (
    <div className="gs-box">
      <h3>Enclave library <span className="gs-spacer" /><button className="gs-btn ghost sm" onClick={load}>Refresh</button></h3>
      <div className="gs-muted" style={{ marginBottom: 8 }}>
        Enclaves that builders published from their deployments, for every deployment to add. Everyone who signs in can read them.
        Unpublishing leaves the copies deployments have made.
      </div>
      {error && <div className="gs-banner bad">{error}</div>}
      <table className="gs-table">
        <thead><tr><th>Enclave</th><th>Version</th><th>Published by</th><th>When</th><th>From</th><th>Valid on</th><th>Note</th><th /></tr></thead>
        <tbody>{(published || []).flatMap((p) => [
          <tr key={p.slug}>
            <td><b>{p.slug}</b></td>
            <td className="gs-muted">{p.versions.length} published</td>
            <td>{p.publisher}</td>
            <td colSpan={4} className="gs-muted">{p.versions[0].description}</td>
            <td style={{ textAlign: 'right' }}><button className="gs-btn ghost sm" aria-label={`Unpublish ${p.slug}`} onClick={() => unpublish(p.slug)}>Unpublish all</button></td>
          </tr>,
          ...p.versions.map((v) => (
            <tr key={`${p.slug}-${v.number}`}>
              <td />
              <td><span className="gs-pill">v{v.number}</span> <span className="gs-muted">{v.sites} sites · {v.hosts} hosts</span></td>
              <td>{v.published_by}</td>
              <td className="gs-muted" style={{ whiteSpace: 'nowrap' }}>{new Date(v.published).toLocaleString()}</td>
              <td><span className="gs-tag">{v.deployment}</span></td>
              <td className="gs-mono" style={{ fontSize: 11 }}>{v.core}{v.scope !== 'full' ? ` (${v.scope})` : ''}</td>
              <td>{v.note}</td>
              <td style={{ textAlign: 'right' }}><button className="gs-btn ghost sm" aria-label={`Unpublish ${p.slug} version ${v.number}`} onClick={() => unpublish(p.slug, v.number)}>Unpublish</button></td>
            </tr>
          )),
        ])}</tbody>
      </table>
      {published && !published.length && !error && <div className="gs-empty">Nothing is published yet. Builders publish an enclave from a deployment's Enclaves step.</div>}
    </div>
  );
};
