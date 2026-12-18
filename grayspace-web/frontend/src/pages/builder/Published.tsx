/**
 * The server's enclave library in the Enclaves step (GET /api/v1/library/enclaves): the enclaves
 * published for every deployment, each version checked against this deployment's core before it is
 * added. Adding copies the version into the deployment's own store; the copy is the deployment's
 * from then on. And publishing one of the deployment's own enclaves, after a look at what in it
 * looks like a secret or an address of the site: everyone who signs in can read a published spec.
 */
import React, { useEffect, useState } from 'react';
import { control } from '../../api/control';
import { apiService } from '../../services/api';
import { PublishedEnclave, PublishedVersion, PublishResult } from '../../types/control';
import { Validation } from '../../types/build';
import { validSlug } from './EnclaveEditor';
import { Findings } from './parts';
import { Builder } from './useBuilder';

const message = (err: unknown) => (err instanceof Error ? err.message : String(err));
const day = (at: string) => new Date(at).toLocaleDateString();

/** The deployment's copy of a published enclave, under whatever slug it was stored. */
export const copyOf = (b: Builder, slug: string) => b.library.find((s) => s.library?.slug === slug);

const Version: React.FC<{ b: Builder; p: PublishedEnclave; v: PublishedVersion; readOnly: boolean; onAdded: (slug: string) => void }> = ({ b, p, v, readOnly, onAdded }) => {
  const [validation, setValidation] = useState<Validation | undefined>();
  const [busy, setBusy] = useState(false);
  const [refused, setRefused] = useState<string | null>(null);
  const copy = copyOf(b, p.slug);
  // The deployment has the slug for something that isn't this enclave's copy: the copy needs another
  const taken = !copy && (Boolean(b.specs[p.slug]) || b.library.some((s) => s.slug === p.slug));
  const [name, setName] = useState(`${p.slug}-2`);
  const core = b.base;

  useEffect(() => {
    let stopped = false;
    setValidation(core ? { valid: true, findings: [], checking: true } : undefined);
    if (!core) return undefined;
    control.publishedSpec(p.slug, v.number)
      .then((found) => apiService.validateSlice(found.spec, core, undefined, true))
      .then((r) => !stopped && setValidation({ valid: r.valid, findings: r.findings }))
      .catch((err) => !stopped && setValidation({ valid: false, findings: [{ code: 'INVALID_SPEC', severity: 'error', path: '', message: message(err) }] }));
    return () => {
      stopped = true;
    };
  }, [p.slug, v.number, core?.version, core?.scope]); // eslint-disable-line react-hooks/exhaustive-deps

  const nameOk = validSlug(name) && !b.specs[name] && !b.library.some((s) => s.slug === name);
  const add = async () => {
    setBusy(true);
    const slug = await b.addPublished(p.slug, v.number, copy ? (copy.slug !== p.slug ? copy.slug : undefined) : taken ? name : undefined);
    setBusy(false);
    if (slug) onAdded(slug);
  };
  const unpublish = async () => {
    if (!window.confirm(`Unpublish version ${v.number} of ${p.slug}? Deployments that copied it keep their copies.`)) return;
    try {
      await control.unpublish(p.slug, v.number);
      await b.refreshPublished();
    } catch (err) {
      setRefused(message(err));
    }
  };

  return (
    <div style={{ marginTop: 6 }}>
      {v.note && <div>{v.note}</div>}
      <div className="gs-muted" style={{ fontSize: 11 }}>
        Published by {v.published_by} on {day(v.published)} from <span className="gs-mono">{v.deployment}</span> · {v.sites} sites · {v.hosts} hosts
        · valid on {v.core}{v.scope !== 'full' ? ` (${v.scope})` : ''} when published
      </div>
      <div className="gs-muted" style={{ fontSize: 11, marginTop: 4 }}>{core ? `On this deployment's core, ${core.version}:` : 'Choose a core to check it against.'}</div>
      <Findings validation={validation} />
      {taken && !readOnly && (
        <div className="gs-field" style={{ marginTop: 6 }}>
          <label htmlFor={`as-${p.slug}`}>This deployment has an enclave named {p.slug} already. Name the copy:</label>
          <input id={`as-${p.slug}`} className="gs-input gs-mono" value={name} onChange={(e) => setName(e.target.value.toLowerCase())} />
        </div>
      )}
      {refused && <div className="gs-finding bad">{refused}</div>}
      <div className="gs-row" style={{ marginTop: 6 }}>
        {!readOnly && (copy?.library?.number === v.number
          ? <span className="gs-pill ok">In this deployment{copy.slug !== p.slug ? ` as ${copy.slug}` : ''}</span>
          : (
            <button className="gs-btn sm" disabled={busy || (taken && !nameOk)} onClick={add}
              title={copy ? `Takes the place of version ${copy.library?.number} in this deployment; an instance built from it is rebuilt at the next deploy` : 'Copies it into this deployment and adds it to the draft'}>
              {copy ? `Use version ${v.number}` : 'Add'}
            </button>
          ))}
        <span className="gs-spacer" />
        {p.mine && <button className="gs-btn ghost sm" onClick={unpublish}>Unpublish version {v.number}</button>}
      </div>
    </div>
  );
};

export const Published: React.FC<{ b: Builder; readOnly: boolean; onAdded: (slug: string) => void }> = ({ b, readOnly, onAdded }) => {
  const [open, setOpen] = useState<string | null>(null);
  const [numbers, setNumbers] = useState<Record<string, number>>({});
  if (!b.published.length) return null;
  return (
    <>
      <h3 style={{ marginTop: 14 }}>Published <span className="gs-muted" style={{ fontWeight: 400, fontSize: 11 }}>shared by every deployment; adding one makes a copy here</span></h3>
      {b.published.map((p) => {
        const v = p.versions.find((x) => x.number === numbers[p.slug]) || p.versions[0];
        const copy = copyOf(b, p.slug);
        return (
          <div key={p.slug} className="gs-lib">
            <div style={{ flex: 1, minWidth: 0 }}>
              <div className="gs-row">
                <b>{p.slug}</b>
                <span className="gs-pill">v{p.latest}</span>
                <span className="gs-muted" style={{ fontSize: 11 }}>by {p.publisher}</span>
                {copy && <span className="gs-pill info">v{copy.library?.number} here</span>}
                <span className="gs-spacer" />
                {open === p.slug && p.versions.length > 1 && (
                  <select className="gs-input" style={{ width: 'auto' }} aria-label={`${p.slug} version`} value={v.number}
                    onChange={(e) => setNumbers({ ...numbers, [p.slug]: Number(e.target.value) })}>
                    {p.versions.map((x) => <option key={x.number} value={x.number}>Version {x.number} · {day(x.published)}</option>)}
                  </select>
                )}
                <button className="gs-btn ghost sm" aria-expanded={open === p.slug} aria-label={`${open === p.slug ? 'Close' : 'Open'} published ${p.slug}`}
                  onClick={() => setOpen(open === p.slug ? null : p.slug)}>{open === p.slug ? 'Close' : 'Open'}</button>
              </div>
              <div className="gs-muted" style={{ fontSize: 11 }}>{v.description || 'No description'}</div>
              {open === p.slug && <Version key={v.number} b={b} p={p} v={v} readOnly={readOnly} onAdded={onAdded} />}
            </div>
          </div>
        );
      })}
    </>
  );
};

/** Publish one of the deployment's stored enclaves: a dry run first, for what the server would do and what the spec would share. */
export const PublishDialog: React.FC<{ b: Builder; slug: string; onClose: () => void }> = ({ b, slug, onClose }) => {
  const deployment = apiService.deployment || '';
  const [name, setName] = useState(slug);
  const [note, setNote] = useState('');
  const [check, setCheck] = useState<PublishResult | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const body = { deployment, slug, ...(name !== slug ? { publish_as: name } : {}), note };

  // What publishing under this name would do, a moment after the name was last typed
  useEffect(() => {
    let stopped = false;
    setCheck(null);
    setError(null);
    if (!validSlug(name)) return undefined;
    const timer = setTimeout(() => {
      control.publishEnclave({ deployment, slug, ...(name !== slug ? { publish_as: name } : {}) }, true)
        .then((r) => !stopped && setCheck(r)).catch((err) => !stopped && setError(message(err)));
    }, 300);
    return () => {
      stopped = true;
      clearTimeout(timer);
    };
  }, [deployment, slug, name]);

  const publish = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    try {
      await control.publishEnclave(body);
      await b.refreshPublished();
      onClose();
    } catch (err) {
      setError(message(err));
      setBusy(false);
    }
  };
  const existing = b.published.find((p) => p.slug === name);

  return (
    <div className="gs-modal-bg" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <form className="gs-modal" onSubmit={publish}>
        <h3>Publish <span className="gs-mono">{slug}</span></h3>
        <div className="gs-banner info">Everyone who signs in to this GraySpace can read a published enclave and add it to their deployments.</div>
        <div className="gs-field">
          <label htmlFor="publish-as">Publish as</label>
          <input id="publish-as" className="gs-mono" value={name} onChange={(e) => setName(e.target.value.toLowerCase())} />
          <div className="gs-hint">
            {!validSlug(name) ? 'Lowercase letters, digits and hyphens.'
              : check ? `Version ${check.number} of ${check.slug}${existing ? `, which ${existing.publisher} published` : ', not published before'}.`
                : error ? '' : 'Checking…'}
          </div>
        </div>
        <div className="gs-field">
          <label htmlFor="publish-note">Note</label>
          <input id="publish-note" value={note} maxLength={500} placeholder="What this version is, or what changed" onChange={(e) => setNote(e.target.value)} />
        </div>
        {check && (
          <>
            <div className="gs-muted" style={{ fontSize: 11 }}>On {check.core}, this deployment's core:</div>
            <Findings validation={{ valid: check.valid, findings: check.findings }} />
            {!check.valid && <div className="gs-muted" style={{ fontSize: 11 }}>It is published once it has no errors there.</div>}
            <div className="gs-muted" style={{ fontSize: 11, marginTop: 8 }}>
              {check.sensitive.length ? 'These look like secrets or addresses of your site, and would be shared as they are:'
                : 'Nothing in its role variables or container environments looks like a secret or an address of your site.'}
            </div>
            {check.sensitive.map((s) => (
              <div key={`${s.path}-${s.kind}`} className="gs-finding">
                <span className="gs-mono">{s.path}</span> <span className={`gs-pill ${s.kind === 'secret' ? 'bad' : 'warn'}`}>{s.kind === 'secret' ? 'looks like a secret' : 'an address'}</span>
                {s.value && <span className="gs-mono gs-muted"> {s.value}</span>}{s.count > 1 && <span className="gs-muted"> ({s.count} values)</span>}
              </div>
            ))}
          </>
        )}
        {error && <div className="gs-banner bad">{error}</div>}
        <div className="gs-actions">
          <button type="button" className="gs-btn ghost" onClick={onClose}>Cancel</button>
          <button type="submit" className="gs-btn" disabled={busy || !check?.valid || Boolean(error)}>{busy ? 'Publishing…' : 'Publish'}</button>
        </div>
      </form>
    </div>
  );
};
