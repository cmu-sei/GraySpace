/**
 * The images and roles enclave hosts can use (GET /images, /roles). Shipped images and roles are the
 * same on every deployment, so the page reads them from the default running deployment. A deployment's
 * own (local) images, registered through POST /images, aren't shown: the page is the shipped catalog.
 *
 * Images: a list of OS releases, grouped by what they are for, with the selected release's images
 * (its LXC and VM forms) side by side. Roles: what each does, the images it runs on and the
 * variables it reads. Which roles an image takes comes from the roles' os_families and image_types,
 * not from the image's description.
 */
import React, { useEffect, useMemo, useRef, useState } from 'react';
import { control } from '../../api/control';
import { OsLogo, osLabel } from '../../components/OsLogo';
import { useDeployments } from '../../shell/DeploymentsProvider';
import { CatalogImage, CatalogRole } from '../../types/slices';

type Group = 'server' | 'desktop' | 'app' | 'infra';

const GROUPS: { key: Group; label: string }[] = [
  { key: 'server', label: 'Server OS' },
  { key: 'desktop', label: 'Desktops (in the browser)' },
  { key: 'app', label: 'Application containers' },
  { key: 'infra', label: 'Core Infrastructure' },
];

// Families in this order, then the rest by name
const FAMILY_ORDER = ['ubuntu', 'debian', 'rocky', 'kali', 'windows', 'alpine'];
const TYPE_ORDER = ['lxc', 'vm', 'oci'];

/** An OS release: one row of the list, with its images (one per type) */
export interface Release {
  key: string;
  group: Group;
  family: string;
  label: string;
  version: string;
  images: CatalogImage[];
}

const groupOf = (im: CatalogImage): Group => {
  if (im.type === 'oci') return 'app';
  if (im.features.includes('desktop')) return 'desktop';
  if (im.os_family === 'alpine') return 'infra';
  return 'server';
};

// An application container's version is its tag: docker.io/x/y:latest is latest. One pinned by
// digest (x/y@sha256:...) has none to show
const versionOf = (im: CatalogImage): string => {
  if (im.os_version) return im.os_version;
  if (im.type !== 'oci') return '';
  const last = im.source.split('/').pop() ?? '';
  return last.includes('@') ? '' : last.split(':')[1] ?? '';
};

const labelOf = (im: CatalogImage, group: Group): string => {
  if (group === 'app') return im.name;
  return group === 'desktop' ? `${osLabel(im.os_family)} desktop` : osLabel(im.os_family);
};

const familyRank = (family: string) => {
  const i = FAMILY_ORDER.indexOf(family);
  return i < 0 ? FAMILY_ORDER.length : i;
};

export const releasesOf = (images: CatalogImage[]): Release[] => {
  const byKey = new Map<string, Release>();
  for (const im of images) {
    const group = groupOf(im);
    const version = versionOf(im);
    // Application containers are each their own row; OS images of one release share one
    const key = group === 'app' ? `app|${im.name}` : `${group}|${im.os_family}|${version}`;
    let release = byKey.get(key);
    if (!release) {
      release = { key, group, family: im.os_family, label: labelOf(im, group), version, images: [] };
      byKey.set(key, release);
    }
    release.images.push(im);
  }
  const groupRank = (g: Group) => GROUPS.findIndex((x) => x.key === g);
  const out = Array.from(byKey.values());
  out.forEach((r) => r.images.sort((a, b) => TYPE_ORDER.indexOf(a.type) - TYPE_ORDER.indexOf(b.type) || a.name.localeCompare(b.name)));
  return out.sort((a, b) => groupRank(a.group) - groupRank(b.group) || familyRank(a.family) - familyRank(b.family)
    || a.label.localeCompare(b.label) || b.version.localeCompare(a.version, undefined, { numeric: true }));
};

export const fits = (role: CatalogRole, im: CatalogImage): boolean =>
  im.type !== 'oci' && role.os_families.includes(im.os_family) && (!role.image_types?.length || role.image_types.includes(im.type as 'lxc' | 'vm'));

const typeLabel = (t: string) => (t === 'vm' ? 'VM' : t.toUpperCase());

// What the image adds and needs: its description after "Title: ", as a list. The text is kept as
// written (kali-linux-headless is a package name)
const detailsOf = (im: CatalogImage): string => {
  const d = im.description.trim();
  const i = d.indexOf(': ');
  return (i < 0 ? d : d.slice(i + 2)).split(/;\s*/).filter(Boolean).join(', ');
};

const gib = (mib: number) => (mib >= 1024 ? `${+(mib / 1024).toFixed(1)}G` : `${mib}M`);

const TypePill: React.FC<{ type: string }> = ({ type }) => <span className={`gs-pill gs-type ${type}`}>{typeLabel(type)}</span>;

const Dash = () => <span className="gs-faint">—</span>;

const ImageCard: React.FC<{ image: CatalogImage; roles: CatalogRole[] }> = ({ image, roles }) => {
  const takes = roles.filter((r) => fits(r, image));
  const details = detailsOf(image);
  return (
    <div className="gs-image-card" data-testid={`image ${image.name}`}>
      <div className="gs-row" style={{ marginBottom: 6 }}><TypePill type={image.type} /><span className="gs-mono">{image.name}</span></div>
      <dl className="gs-kv">
        <dt>CPU · RAM · disk</dt><dd className="gs-mono">{image.cores}c · {gib(image.memory)} · {image.disk}G</dd>
        {details && <><dt>Details</dt><dd>{details}</dd></>}
        <dt>Roles</dt>
        <dd><div className="gs-tags">{takes.length ? takes.map((r) => <span key={r.name} className="gs-pill">{r.name}</span>) : <Dash />}</div></dd>
      </dl>
    </div>
  );
};

interface ImagesViewProps { releases: Release[]; roles: CatalogRole[]; selected: string; onSelect: (key: string) => void }

const ImagesView: React.FC<ImagesViewProps> = ({ releases, roles, selected, onSelect }) => {
  const list = useRef<HTMLDivElement>(null);
  if (!releases.length) return <div className="gs-box gs-empty">No images match.</div>;
  const current = releases.find((r) => r.key === selected) ?? releases[0];
  // A listbox is one tab stop: the arrow keys, Home and End move the selection, and focus with it
  const move = (e: React.KeyboardEvent) => {
    const at = releases.indexOf(current);
    const to = { ArrowDown: at + 1, ArrowUp: at - 1, Home: 0, End: releases.length - 1 }[e.key];
    if (to === undefined) return;
    e.preventDefault();
    const index = Math.max(0, Math.min(releases.length - 1, to));
    onSelect(releases[index].key);
    list.current?.querySelectorAll<HTMLElement>('[role="option"]')[index]?.focus();
  };
  return (
    <div className="gs-catalog">
      <div className="gs-box gs-release-list" role="listbox" aria-label="Images" ref={list} onKeyDown={move}>
        {GROUPS.filter((g) => releases.some((r) => r.group === g.key)).map((g) => (
          <React.Fragment key={g.key}>
            <div className="gs-release-group">{g.label}</div>
            {releases.filter((r) => r.group === g.key).map((r) => (
              <div key={r.key} role="option" aria-selected={r.key === current.key} tabIndex={r.key === current.key ? 0 : -1}
                className={`gs-release${r.key === current.key ? ' on' : ''}`} onClick={() => onSelect(r.key)}>
                <OsLogo family={r.family} />
                <span className="gs-spacer">{r.label} <span className="gs-muted">{r.version}</span></span>
                <span className="gs-tags">{r.images.map((i) => <TypePill key={i.name} type={i.type} />)}</span>
              </div>
            ))}
          </React.Fragment>
        ))}
      </div>
      <div className="gs-box">
        <h3><OsLogo family={current.family} />{current.label} {current.version}</h3>
        <div className="gs-image-cards">{current.images.map((i) => <ImageCard key={i.name} image={i} roles={roles} />)}</div>
      </div>
    </div>
  );
};

const RolesView: React.FC<{ roles: CatalogRole[]; releases: Release[] }> = ({ roles, releases }) => (
  <div className="gs-box">
    <h3>Roles</h3>
    {roles.length === 0 ? <div className="gs-empty">No roles match.</div> : (
      <table className="gs-table">
        <thead><tr><th style={{ width: 130 }}>Role</th><th>Function</th><th>Supported images</th><th>Variables <span className="gs-req">*</span> required</th></tr></thead>
        <tbody>{roles.map((r) => (
          <tr key={r.name}>
            <td className="gs-mono">{r.name}</td>
            <td>{r.description}</td>
            <td><div className="gs-tags">{releases.map((rel) => {
              const ok = rel.images.filter((i) => fits(r, i));
              if (!ok.length) return null;
              // Name the types when the role doesn't take every image of the release, or there is one
              const types = ok.length < rel.images.length || rel.images.length === 1 ? ok.map((i) => typeLabel(i.type)).join('/') : '';
              return <span key={rel.key} className="gs-pill">{rel.label}{types && <span className="gs-faint">{types}</span>}</span>;
            })}</div></td>
            <td className="gs-vars">{Object.entries(r.variables).map(([name, v], i) => (
              <React.Fragment key={name}>{i > 0 && ', '}<span className={v.required ? 'required' : ''} title={v.description}>{name}</span></React.Fragment>
            ))}</td>
          </tr>
        ))}</tbody>
      </table>
    )}
  </div>
);

export const CatalogPage: React.FC = () => {
  const { deployments, loaded, error: deploymentsError } = useDeployments();
  const running = deployments.filter((d) => d.worker.state === 'running');
  const source = (running.find((d) => d.default) ?? running[0])?.id ?? '';
  const [images, setImages] = useState<CatalogImage[]>([]);
  const [roles, setRoles] = useState<CatalogRole[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [tab, setTab] = useState<'images' | 'roles'>('images');
  const [filter, setFilter] = useState('');
  // Kept here, so it survives a visit to the Roles tab
  const [selected, setSelected] = useState('');
  useEffect(() => {
    if (!source) return;
    // A deployment's answer that arrives after another took over as the source is dropped
    let current = true;
    Promise.all([control.images(source), control.roles(source)]).then(([i, r]) => {
      if (!current) return;
      setImages(i.filter((im) => im.origin !== 'local'));
      setRoles(r);
      setError(null);
    }).catch((err) => current && setError(err instanceof Error ? err.message : String(err)));
    return () => {
      current = false;
    };
  }, [source]);

  const all = useMemo(() => releasesOf(images), [images]);
  const q = filter.trim().toLowerCase();
  const releases = q ? all.filter((r) => [r.label, r.version, ...r.images.flatMap((i) => [i.name, i.description])].some((s) => s.toLowerCase().includes(q))) : all;
  const shownRoles = q ? roles.filter((r) => r.name.toLowerCase().includes(q) || r.description.toLowerCase().includes(q)) : roles;

  if (!loaded) return null;
  if (deploymentsError && !running.length) return <div className="gs-banner bad">{deploymentsError}</div>;
  if (!source) return <div className="gs-box gs-empty">No deployment is running, so there is no catalog to show. Start one to see its images and roles.</div>;
  return (
    <>
      <div className="gs-catalog-tabs" role="tablist">
        {(['images', 'roles'] as const).map((t) => (
          <button key={t} role="tab" aria-selected={tab === t} className={tab === t ? 'on' : ''} onClick={() => setTab(t)}>{t === 'images' ? 'Images' : 'Roles'}</button>
        ))}
        <span className="gs-spacer" />
        <input className="gs-input" style={{ width: 200 }} placeholder="Filter…" aria-label={`Filter ${tab}`} value={filter} onChange={(e) => setFilter(e.target.value)} />
      </div>
      {error && <div className="gs-banner bad">{error}</div>}
      {/* With nothing loaded, the error says it all: "No images match." would point at the filter */}
      {error && !images.length ? null : tab === 'images'
        ? <ImagesView releases={releases} roles={roles} selected={selected} onSelect={setSelected} />
        : <RolesView roles={shownRoles} releases={all} />}
    </>
  );
};
