/**
 * The enclave's role_vars, one group per role its hosts use, and a host's own (HostVariables). A
 * role's variables belong to the enclave: every host with the role reads the same values, so each
 * group names its hosts. A host may set its own value for a variable, which replaces the enclave's
 * for that host (contract 1.45), except the variables a role keeps for the enclave (per_host:
 * false). Values of roles no host uses any more are kept (shown as unused, with a × to clear them).
 * Lists and objects (mail users, a GHOSTS timeline) are edited in YAML.
 */
import React, { useEffect, useRef, useState } from 'react';
import { Capabilities, EnclaveSpec, Host, Role, RoleVariable } from '../../types/build';

type Vars = Record<string, Record<string, unknown>>;
type Images = Capabilities['images'];

/**
 * Role variables an image can stand in for, as "role.variable": the image feature. Required only
 * when a host with the role is on an image without the feature: grayspace-ghosts-lxc has the GHOSTS
 * client built in, so its hosts need no client_url. The server's plan has the same (IMAGE_PROVIDES).
 */
const IMAGE_PROVIDES: Record<string, string> = { 'ghosts-client.client_url': 'ghosts-client' };

/** The hosts with the role whose image doesn't provide role.name, when some image feature could. */
const hostsWithout = (spec: EnclaveSpec, images: Images, role: string, name: string) => {
  const feature = IMAGE_PROVIDES[`${role}.${name}`];
  if (!feature) return [];
  return (spec.hosts || []).filter((h) => {
    const image = images.find((im) => im.name === h.image);
    return (h.roles || []).includes(role) && image !== undefined && !(image.features || []).includes(feature);
  });
};

/** Whether the enclave has to set role.name: the role requires it, or a host's image doesn't provide it and the host has none of its own. */
const needed = (spec: EnclaveSpec, images: Images, role: string, name: string, meta: RoleVariable) =>
  Boolean(meta.required) || hostsWithout(spec, images, role, name).some((h) => h.role_vars?.[role]?.[name] === undefined);

const SECRET = /password|secret|token/i;
const structured = (v: unknown) => v !== null && typeof v === 'object';

/** vars with <role>.<name> set, or removed when undefined (and empty groups with it); undefined when nothing is left. */
const setVar = (old: Vars | undefined, role: string, name: string, value: unknown): Vars | undefined => {
  const vars: Vars = { ...(old || {}) };
  const group = { ...(vars[role] || {}) };
  if (value === undefined) delete group[name];
  else group[name] = value;
  if (Object.keys(group).length) vars[role] = group;
  else delete vars[role];
  return Object.keys(vars).length ? vars : undefined;
};

const dropRole = (old: Vars | undefined, role: string): Vars | undefined => {
  const { [role]: _dropped, ...vars } = old || {};
  return Object.keys(vars).length ? vars : undefined;
};

/** The spec or host with these role_vars, or without the field when there are none. */
const withVars = <T extends { role_vars?: Vars }>(owner: T, vars: Vars | undefined): T => {
  const { role_vars: _old, ...rest } = owner;
  return (vars ? { ...rest, role_vars: vars } : rest) as T;
};

const onHost = (spec: EnclaveSpec, host: number, change: (h: Host) => Host): EnclaveSpec =>
  ({ ...spec, hosts: (spec.hosts || []).map((h, i) => (i === host ? change(h) : h)) });

/**
 * The spec with role_vars.<role>.<name> set, or removed when undefined (and empty groups with it).
 * With host (its index in spec.hosts): that host's own role_vars, where undefined resets the value
 * to the enclave's.
 */
export const withRoleVar = (spec: EnclaveSpec, role: string, name: string, value: unknown, host?: number): EnclaveSpec =>
  host === undefined
    ? withVars(spec, setVar(spec.role_vars, role, name, value))
    : onHost(spec, host, (h) => withVars(h, setVar(h.role_vars, role, name, value)));

/** The spec without role_vars.<role> (and without role_vars when that was the last); with host, that host's. */
export const withoutRole = (spec: EnclaveSpec, role: string, host?: number): EnclaveSpec =>
  host === undefined ? withVars(spec, dropRole(spec.role_vars, role)) : onHost(spec, host, (h) => withVars(h, dropRole(h.role_vars, role)));

/**
 * The variables that need a value and have none, as the server finds them (MISSING_ROLE_VAR): each
 * host with the role needs the enclave's value or its own, for a variable the role requires, and
 * for one its image could provide and doesn't (IMAGE_PROVIDES). role.name when no such host has
 * one (it is the enclave's to set), and "host: role.name" for a host without, when others set
 * their own.
 */
export const missingRoleVars = (spec: EnclaveSpec, roles: Role[], images: Images = []): string[] => {
  const hosts = spec.hosts || [];
  return roles.flatMap((r) => {
    const withRole = hosts.filter((h) => (h.roles || []).includes(r.name));
    if (!withRole.length) return [];
    return Object.entries(r.variables || {}).flatMap(([name, v]) => {
      if (spec.role_vars?.[r.name]?.[name] !== undefined) return [];
      const needing = v.required ? withRole : hostsWithout(spec, images, r.name, name);
      const lacking = needing.filter((h) => v.per_host === false || h.role_vars?.[r.name]?.[name] === undefined);
      return lacking.length === needing.length ? (lacking.length ? [`${r.name}.${name}`] : []) : lacking.map((h) => `${h.name}: ${r.name}.${name}`);
    });
  });
};

/** A host's roles with variables it may set itself. */
const hostRoles = (host: Host, roles: Role[]): Role[] =>
  roles.filter((r) => (host.roles || []).includes(r.name) && Object.values(r.variables || {}).some((v) => v.per_host !== false));

/** Whether a host's row offers its own variables: a role of its has some, or it holds values already. */
export const hasHostVariables = (host: Host, roles: Role[]): boolean =>
  hostRoles(host, roles).length > 0 || Object.keys(host.role_vars || {}).length > 0;

/** How many values a host sets itself. */
export const hostVariableCount = (host: Host): number =>
  Object.values(host.role_vars || {}).reduce((n, group) => n + Object.keys(group || {}).length, 0);

/**
 * One variable's value. inherited: for a host's own value, the enclave's, which applies while this
 * is empty (shown as the placeholder; a secret's is only said to exist).
 */
const Field: React.FC<{
  label: string; name: string; meta: RoleVariable; value: unknown; inherited?: unknown; disabled: boolean; onChange: (v: unknown) => void;
}> = ({ label, name, meta, value, inherited, disabled, onChange }) => {
  const [shown, setShown] = useState(false);
  const theirs = inherited !== undefined;
  if (structured(value) || structured(meta.default) || structured(inherited)) {
    return (
      <span className="gs-muted gs-mono" aria-label={label}>
        {value === undefined ? (theirs ? "the enclave's" : 'not set') : JSON.stringify(value)} (YAML)
      </span>
    );
  }
  if (typeof meta.default === 'boolean' || typeof value === 'boolean' || typeof inherited === 'boolean') {
    return (
      <select aria-label={label} disabled={disabled} value={value === undefined ? '' : String(value)}
        onChange={(e) => onChange(e.target.value === '' ? undefined : e.target.value === 'true')}>
        <option value="">{theirs ? `the enclave's (${String(inherited)})` : meta.default === undefined || meta.default === null ? 'not set' : `default (${String(meta.default)})`}</option>
        <option value="true">true</option>
        <option value="false">false</option>
      </select>
    );
  }
  const numeric = typeof meta.default === 'number';
  const secret = SECRET.test(name);
  const placeholder = theirs ? (secret ? "the enclave's" : String(inherited)) : meta.default === undefined || meta.default === null ? '' : String(meta.default);
  return (
    <div className="gs-row" style={{ gap: 4 }}>
      <input aria-label={label} className="gs-mono" disabled={disabled} type={secret && !shown ? 'password' : numeric ? 'number' : 'text'}
        autoComplete="off" placeholder={placeholder} value={value === undefined ? '' : String(value)}
        onChange={(e) => {
          const text = e.target.value;
          onChange(text === '' ? undefined : numeric && !Number.isNaN(Number(text)) ? Number(text) : text);
        }} />
      {secret && (
        <button className="gs-btn ghost sm" type="button" aria-label={`${shown ? 'Hide' : 'Show'} ${label}`} onClick={() => setShown(!shown)}>
          {shown ? 'Hide' : 'Show'}
        </button>
      )}
    </div>
  );
};

/**
 * A host's own values for its roles' variables, under its row in the hosts table: each empty field
 * shows the enclave's value (or the default), which applies until the host sets its own, and ×
 * resets one. Variables a role keeps for the enclave are named, not offered.
 */
export const HostVariables: React.FC<{ spec: EnclaveSpec; host: number; roles: Role[]; images?: Images; disabled: boolean; onChange: (s: EnclaveSpec) => void }> = ({
  spec, host: index, roles, images = [], disabled, onChange,
}) => {
  const host = (spec.hosts || [])[index];
  if (!host) return null;
  const own = host.role_vars || {};
  const mine = hostRoles(host, roles);
  const unused = Object.keys(own).filter((name) => !(host.roles || []).includes(name));
  const copies = host.count && host.count > 1 ? ` (all ${host.count} copies)` : '';
  return (
    <div style={{ padding: '4px 0 6px 16px' }}>
      <div className="gs-muted" style={{ fontSize: 11 }}>
        {host.name}'s own values{copies}. An empty one is the enclave's (Role variables, below).
      </div>
      <table className="gs-table gs-form-table" style={{ marginTop: 4 }}>
        <tbody>
          {mine.map((role) => {
            const enclaveWide = Object.entries(role.variables || {}).filter(([, meta]) => meta.per_host === false).map(([name]) => name);
            return (
              <React.Fragment key={role.name}>
                <tr>
                  <td colSpan={4}>
                    <b className="gs-mono">{role.name}</b>
                    {enclaveWide.length > 0 && <span className="gs-muted"> ({enclaveWide.join(', ')}: one value for the enclave)</span>}
                  </td>
                </tr>
                {Object.entries(role.variables || {}).filter(([, meta]) => meta.per_host !== false).map(([name, meta]) => {
                  const value = own[role.name]?.[name];
                  const inherited = spec.role_vars?.[role.name]?.[name];
                  const label = `${host.name} ${role.name} ${name}`;
                  return (
                    <tr key={name}>
                      <td className="gs-mono" style={{ width: 160, paddingLeft: 16 }}>
                        {name}{inherited === undefined && (meta.required || hostsWithout(spec, images, role.name, name).includes(host)) && <span title="Required" style={{ color: 'var(--gs-bad)' }}> *</span>}
                      </td>
                      <td style={{ width: 280 }}>
                        <Field label={label} name={name} meta={meta} value={value} inherited={inherited} disabled={disabled}
                          onChange={(v) => onChange(withRoleVar(spec, role.name, name, v, index))} />
                      </td>
                      <td style={{ width: 24 }}>
                        {!disabled && value !== undefined && (
                          <button className="gs-x" aria-label={`Reset ${label} to the enclave's value`} title="Reset to the enclave's value"
                            onClick={() => onChange(withRoleVar(spec, role.name, name, undefined, index))}>×</button>
                        )}
                      </td>
                      <td className="gs-muted" style={{ fontSize: 11 }}>{meta.description}</td>
                    </tr>
                  );
                })}
              </React.Fragment>
            );
          })}
          {unused.map((name) => (
            <tr key={name}>
              <td colSpan={2}>
                <b className="gs-mono">{name}</b> <span className="gs-muted">unused: {host.name} doesn't have this role ({Object.keys(own[name] || {}).join(', ')})</span>
              </td>
              <td colSpan={2}>
                {!disabled && (
                  <button className="gs-x" aria-label={`Clear ${host.name}'s variables of ${name}`} title="Clear these values"
                    onClick={() => onChange(withoutRole(spec, name, index))}>×</button>
                )}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
};

export const RoleVariables: React.FC<{ spec: EnclaveSpec; roles: Role[]; images?: Images; disabled: boolean; onChange: (s: EnclaveSpec) => void }> = ({
  spec, roles, images = [], disabled, onChange,
}) => {
  const hosts = spec.hosts || [];
  const vars = spec.role_vars || {};
  const used = roles.filter((r) => hosts.some((h) => (h.roles || []).includes(r.name)) && Object.keys(r.variables || {}).length);
  const unused = Object.keys(vars).filter((name) => !hosts.some((h) => (h.roles || []).includes(name)));
  const missing = missingRoleVars(spec, roles, images);

  // Opens by itself when a required value goes missing (a role was added), and otherwise as left
  const [open, setOpen] = useState(missing.length > 0);
  const before = useRef(new Set(missing));
  useEffect(() => {
    if (missing.some((m) => !before.current.has(m))) setOpen(true);
    before.current = new Set(missing);
  }, [missing.join(',')]); // eslint-disable-line react-hooks/exhaustive-deps

  if (!used.length && !unused.length) return null;
  const summary = missing.length
    ? `${missing.length} required ${missing.length === 1 ? 'value' : 'values'} not set`
    : `${used.length} ${used.length === 1 ? 'role' : 'roles'}, all set`;
  const hostsOf = (role: string) => hosts.filter((h) => (h.roles || []).includes(role)).map((h) => (h.count && h.count > 1 ? `${h.name} ×${h.count}` : h.name));
  // A value that is missing only because of some hosts' image: which hosts, and the images that need none
  const builtIn = (role: string, name: string) => {
    const without = hostsWithout(spec, images, role, name).filter((h) => h.role_vars?.[role]?.[name] === undefined);
    if (!without.length || vars[role]?.[name] !== undefined) return null;
    const have = images.filter((im) => (im.features || []).includes(IMAGE_PROVIDES[`${role}.${name}`])).map((im) => im.name);
    if (!have.length) return null;
    return `Needed for ${without.map((h) => h.name).join(', ')}. ${have.join(', ')} ${have.length > 1 ? 'have' : 'has'} it built in: hosts on ${have.length > 1 ? 'them' : 'it'} need none.`;
  };

  return (
    <div style={{ marginTop: 12 }}>
      <button className="gs-row gs-plain" aria-expanded={open} onClick={() => setOpen(!open)} style={{ width: '100%', textAlign: 'left', gap: 6 }}>
        <span className="gs-muted" style={{ width: 10 }}>{open ? '▾' : '▸'}</span>
        <span>Role variables</span>
        <span className={missing.length ? '' : 'gs-muted'} style={{ fontSize: 11, color: missing.length ? 'var(--gs-bad)' : undefined }}>{summary}</span>
      </button>
      {open && (
        <table className="gs-table gs-form-table" style={{ marginTop: 4 }}>
          <tbody>
            {used.map((role) => (
              <React.Fragment key={role.name}>
                <tr>
                  <td colSpan={3}>
                    <b className="gs-mono">{role.name}</b> <span className="gs-muted">({hostsOf(role.name).join(', ')})</span>
                  </td>
                </tr>
                {Object.entries(role.variables || {}).map(([name, meta]) => (
                  <tr key={name}>
                    <td className="gs-mono" style={{ width: 160, paddingLeft: 16 }}>
                      {name}{needed(spec, images, role.name, name, meta) && <span title="Required" style={{ color: 'var(--gs-bad)' }}> *</span>}
                    </td>
                    <td style={{ width: 280 }}>
                      <Field label={`${role.name} ${name}`} name={name} meta={meta} value={vars[role.name]?.[name]} disabled={disabled}
                        onChange={(v) => onChange(withRoleVar(spec, role.name, name, v))} />
                    </td>
                    <td className="gs-muted" style={{ fontSize: 11 }}>
                      {meta.description}
                      {builtIn(role.name, name) && <div role="note" style={{ color: 'var(--gs-text)' }}>{builtIn(role.name, name)}</div>}
                    </td>
                  </tr>
                ))}
              </React.Fragment>
            ))}
            {unused.map((name) => (
              <tr key={name}>
                <td colSpan={2}>
                  <b className="gs-mono">{name}</b> <span className="gs-muted">unused: no host has this role ({Object.keys(vars[name] || {}).join(', ')})</span>
                </td>
                <td>
                  {!disabled && (
                    <button className="gs-x" aria-label={`Clear the variables of ${name}`} title="Clear these values"
                      onClick={() => onChange(withoutRole(spec, name))}>×</button>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </div>
  );
};
