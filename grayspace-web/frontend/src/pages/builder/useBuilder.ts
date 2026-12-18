/**
 * The builder's state: the draft (base and enclave instances), the enclave library with each
 * enclave's latest spec, what the deployment's base can offer (capabilities), and each selected
 * enclave's findings against the draft's base with the preview of what its instance would get,
 * and the Player view (with the deployment's Player option). Nothing is stored until save(): edited
 * specs (each a new version, which the draft then pins) and then the draft. One exception: adding a
 * published enclave copies it into the deployment's store at once (the server does), and the draft
 * here pins the copy.
 */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { control } from '../../api/control';
import { apiService } from '../../services/api';
import { PublishedEnclave } from '../../types/control';
import { BaseVersion, Capabilities, DraftBase, DraftEnclave, DraftPlayer, EnclaveSpec, Validation } from '../../types/build';
import { SliceSummary } from '../../types/slices';

export interface Builder {
  loading: boolean;
  error: string | null;
  versions: BaseVersion[];
  base: DraftBase | null;
  enclaves: DraftEnclave[];
  library: SliceSummary[];
  specs: Record<string, EnclaveSpec>;
  validations: Record<string, Validation>;
  capabilities: Capabilities | null;
  dirty: boolean;
  saving: boolean;
  savedAt: string | null;
  adopted: boolean;
  setBase: (base: DraftBase | null) => void;
  select: (slug: string, on: boolean, prefix?: string) => void;
  setPrefix: (slug: string, prefix: string) => void;
  /** The deployment has the Player option, so the draft may have a Player view */
  playerEnabled: boolean;
  /** The Player view; null: none. Only with the deployment's Player option */
  player: DraftPlayer | null;
  setPlayer: (player: DraftPlayer | null) => void;
  updateSpec: (spec: EnclaveSpec) => void;
  /** Deletes an enclave from the library (DELETE /enclaves/{slug}, refused while it has instances) and the draft */
  remove: (slug: string) => Promise<boolean>;
  save: () => Promise<boolean>;
  readOnly: (slug: string) => boolean;
  /** The server's library: the enclaves published for every deployment, each version newest first */
  published: PublishedEnclave[];
  /** Reads the server's library again (after publishing or unpublishing) */
  refreshPublished: () => Promise<void>;
  /**
   * Copies a published version into this deployment's store (under storeAs when the slug is taken) and
   * puts it in the draft, pinned; on top of an earlier copy, the draft's entry moves to it. The slug it
   * is stored under, or null when the server refused (error says why).
   */
  addPublished: (slug: string, number: number, storeAs?: string) => Promise<string | null>;
  /** An editable copy of an enclave under a new slug, in the draft in its place when it was chosen */
  customize: (slug: string, newSlug: string) => void;
}

const owned = (s: SliceSummary | undefined) => s?.owner === 'ghosts';
/** A copy of a published enclave: changed by taking another published version, or by customizing it */
const copied = (s: SliceSummary | undefined) => Boolean(s?.library);

/** A new view: one team, no applications yet, no VMs but the ones enclave specs mark crucible: true. */
export const newPlayer = (): DraftPlayer => ({ applications: [], teams: [{ name: 'Blue', role: 'View Member', applications: [] }], guests: [] });

export const useBuilder = (canBuild: boolean, playerEnabled = false): Builder => {
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [versions, setVersions] = useState<BaseVersion[]>([]);
  const [base, setBaseState] = useState<DraftBase | null>(null);
  const [enclaves, setEnclaves] = useState<DraftEnclave[]>([]);
  const [library, setLibrary] = useState<SliceSummary[]>([]);
  const [specs, setSpecs] = useState<Record<string, EnclaveSpec>>({});
  const [validations, setValidations] = useState<Record<string, Validation>>({});
  const [capabilities, setCapabilities] = useState<Capabilities | null>(null);
  const [draftDirty, setDraftDirty] = useState(false);
  const [dirtySpecs, setDirtySpecs] = useState<Set<string>>(new Set());
  const [saving, setSaving] = useState(false);
  const [savedAt, setSavedAt] = useState<string | null>(null);
  const [adopted, setAdopted] = useState(false);
  const [player, setPlayerState] = useState<DraftPlayer | null>(null);
  const [published, setPublished] = useState<PublishedEnclave[]>([]);

  // The library is the server's, not the deployment's: the builder works without it
  const refreshPublished = useCallback(() => control.library().then(setPublished).catch(() => undefined), []);
  useEffect(() => {
    refreshPublished();
  }, [refreshPublished]);

  useEffect(() => {
    let stopped = false;
    (async () => {
      try {
        const [draft, found, slices] = await Promise.all([apiService.getDraft(), apiService.getBaseVersions(), apiService.getSlices()]);
        const mine = slices.filter((s) => s.kind === 'slice');
        const details = await Promise.all(mine.map((s) => apiService.getSlice(s.slug).catch(() => null)));
        if (stopped) return;
        setVersions(found);
        setLibrary(mine);
        setSpecs(Object.fromEntries(details.filter((d) => d?.spec).map((d) => [d!.slug, d!.spec as unknown as EnclaveSpec])));
        const deployed = found.find((v) => v.deployed);
        setBaseState(draft.core ?? (deployed ? { version: deployed.name, scope: 'full', configure: true } : found[0] ? { version: found[0].name, scope: 'full', configure: true } : null));
        setEnclaves(draft.enclaves);
        setPlayerState(draft.player ?? (playerEnabled ? newPlayer() : null));
        setAdopted(Boolean(draft.adopted));
        setSavedAt(draft.updated ?? null);
        setDraftDirty(!draft.core && !deployed && Boolean(found[0]));
      } catch (err) {
        if (!stopped) setError(err instanceof Error ? err.message : String(err));
      } finally {
        if (!stopped) setLoading(false);
      }
    })();
    return () => {
      stopped = true;
    };
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  // What the draft's base offers enclaves: ISPs and locations, images, roles, DNS servers, CAs
  useEffect(() => {
    if (!base) return;
    let stopped = false;
    apiService.getCapabilities(base.version, base.scope).then((c) => !stopped && setCapabilities(c)).catch(() => !stopped && setCapabilities(null));
    return () => {
      stopped = true;
    };
  }, [base?.version, base?.scope]); // eslint-disable-line react-hooks/exhaustive-deps

  // Each selected (or edited) enclave against the draft's base, a moment after it last changed, as
  // the draft's instance (its prefix): the instance already built from it isn't a conflict
  const timers = useRef<Record<string, ReturnType<typeof setTimeout>>>({});
  const prefixes = useRef<Record<string, string>>({});
  prefixes.current = Object.fromEntries(enclaves.map((e) => [e.slug, e.prefix]));
  const validate = useCallback((spec: EnclaveSpec) => {
    clearTimeout(timers.current[spec.slug]);
    setValidations((v) => ({ ...v, [spec.slug]: { ...(v[spec.slug] || { valid: true, findings: [] }), checking: true } }));
    timers.current[spec.slug] = setTimeout(async () => {
      try {
        const prefix = prefixes.current[spec.slug];
        const result = await apiService.validateSlice(spec, base, prefix && /^[a-z][a-z0-9]{0,7}$/.test(prefix) ? prefix : undefined);
        setValidations((v) => ({ ...v, [spec.slug]: { valid: result.valid, findings: result.findings, version: result.version, preview: result.preview ?? null } }));
      } catch (err) {
        setValidations((v) => ({ ...v, [spec.slug]: { valid: false, findings: [{ code: 'INVALID_SPEC', severity: 'error', path: '', message: err instanceof Error ? err.message : String(err) }] } }));
      }
    }, 500);
  }, [base]);

  const selectedKey = enclaves.map((e) => `${e.slug}:${e.prefix}`).join(',');
  useEffect(() => {
    enclaves.forEach((e) => specs[e.slug] && validate(specs[e.slug]));
  }, [selectedKey, validate]); // eslint-disable-line react-hooks/exhaustive-deps

  const setBase = (next: DraftBase | null) => {
    setBaseState(next);
    setDraftDirty(true);
  };

  /** prefix: the spec's default prefix, when the spec isn't in state yet (a new enclave) */
  const select = (slug: string, on: boolean, defaultPrefix?: string) => {
    setDraftDirty(true);
    setEnclaves((list) => {
      if (!on) return list.filter((e) => e.slug !== slug);
      if (list.some((e) => e.slug === slug)) return list;
      const used = new Set(list.map((e) => e.prefix));
      const wanted = defaultPrefix || specs[slug]?.prefix || slug.replace(/[^a-z0-9]/g, '').slice(0, 2) || 'e';
      let prefix = wanted;
      for (let i = 2; used.has(prefix); i++) prefix = `${wanted.slice(0, 6)}${i}`;
      return [...list, { slug, prefix, version: null }];
    });
  };

  const setPrefix = (slug: string, prefix: string) => {
    setDraftDirty(true);
    setEnclaves((list) => list.map((e) => (e.slug === slug ? { ...e, prefix } : e)));
  };

  const setPlayer = (next: DraftPlayer | null) => {
    setDraftDirty(true);
    setPlayerState(next);
  };

  const updateSpec = (spec: EnclaveSpec) => {
    setSpecs((all) => ({ ...all, [spec.slug]: spec }));
    setDirtySpecs((d) => new Set(d).add(spec.slug));
    if (!library.some((s) => s.slug === spec.slug)) {
      setLibrary((l) => [...l, { slug: spec.slug, kind: 'slice', description: spec.description || '', versions: [], instances: [], owner: null }]);
    }
    validate(spec);
  };

  const remove = async (slug: string) => {
    setError(null);
    try {
      if (library.find((s) => s.slug === slug)?.versions.length) await apiService.deleteSlice(slug);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
      return false;
    }
    const without = <T,>(all: Record<string, T>) => Object.fromEntries(Object.entries(all).filter(([k]) => k !== slug));
    setLibrary((l) => l.filter((s) => s.slug !== slug));
    setSpecs(without);
    setValidations(without);
    setDirtySpecs((d) => new Set(Array.from(d).filter((s) => s !== slug)));
    const entry = enclaves.find((e) => e.slug === slug);
    if (entry) {
      setEnclaves((list) => list.filter((e) => e.slug !== slug));
      // Its hosts and sites go from the Player view too
      if (player) setPlayerState({ ...player, guests: player.guests.filter((g) => g.instance !== entry.prefix) });
      setDraftDirty(true);
    }
    return true;
  };

  const addPublished = async (slug: string, number: number, storeAs?: string): Promise<string | null> => {
    setError(null);
    try {
      const stored = await control.copyPublished(slug, number, apiService.deployment || '', storeAs);
      const detail = await apiService.getSlice(stored.slug);
      const spec = detail.spec as unknown as EnclaveSpec;
      const { spec: _spec, version: _version, base: _base, ...summary } = detail;
      setLibrary((l) => (l.some((s) => s.slug === stored.slug) ? l.map((s) => (s.slug === stored.slug ? summary : s)) : [...l, summary]));
      setSpecs((all) => ({ ...all, [stored.slug]: spec }));
      setDirtySpecs((d) => new Set(Array.from(d).filter((s) => s !== stored.slug)));
      setDraftDirty(true);
      setEnclaves((list) => {
        if (list.some((e) => e.slug === stored.slug)) return list.map((e) => (e.slug === stored.slug ? { ...e, version: stored.version } : e));
        const used = new Set(list.map((e) => e.prefix));
        let prefix = spec.prefix;
        for (let i = 2; used.has(prefix); i++) prefix = `${spec.prefix.slice(0, 6)}${i}`;
        return [...list, { slug: stored.slug, prefix, version: stored.version }];
      });
      validate(spec);
      return stored.slug;
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
      return null;
    }
  };

  const customize = (slug: string, newSlug: string) => {
    const source = specs[slug];
    if (!source || specs[newSlug]) return;
    const entry = enclaves.find((e) => e.slug === slug);
    updateSpec({ ...source, slug: newSlug });
    setDraftDirty(true);
    // In the draft it takes the copy's place, with its prefix: the instance is then built from it
    if (entry) setEnclaves((list) => list.map((e) => (e.slug === slug ? { slug: newSlug, prefix: e.prefix, version: null } : e)));
    else select(newSlug, true, source.prefix);
  };

  const save = async (): Promise<boolean> => {
    if (!canBuild) return true;
    setSaving(true);
    setError(null);
    try {
      let next = enclaves;
      for (const slug of Array.from(dirtySpecs)) {
        const stored = await apiService.putEnclave(specs[slug]);
        // The draft builds the version just saved
        next = next.map((e) => (e.slug === slug ? { ...e, version: stored.version } : e));
      }
      if (draftDirty || dirtySpecs.size) {
        const saved = await apiService.putDraft({ core: base, enclaves: next, ...(playerEnabled ? { player } : {}) });
        setEnclaves(saved.enclaves);
        setSavedAt(saved.updated ?? null);
        setAdopted(false);
      }
      setDirtySpecs(new Set());
      setDraftDirty(false);
      return true;
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
      return false;
    } finally {
      setSaving(false);
    }
  };

  const readOnly = useCallback((slug: string) => {
    const summary = library.find((s) => s.slug === slug);
    return !canBuild || owned(summary) || copied(summary);
  }, [canBuild, library]);

  return useMemo(() => ({
    loading, error, versions, base, enclaves, library, specs, validations, capabilities, dirty: draftDirty || dirtySpecs.size > 0, saving,
    savedAt, adopted, setBase, select, setPrefix, playerEnabled, player, setPlayer, updateSpec, remove, save, readOnly,
    published, refreshPublished, addPublished, customize,
  }), [loading, error, versions, base, enclaves, library, specs, validations, capabilities, draftDirty, dirtySpecs, saving, savedAt, adopted, playerEnabled, player, readOnly, published, refreshPublished]); // eslint-disable-line react-hooks/exhaustive-deps
};
