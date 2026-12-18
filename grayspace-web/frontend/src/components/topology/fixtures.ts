/** A realistic instance for the topology's tests: two sites (one NAT, one routed and dual-homed), a counted group, internet hosts. */
import { AllocationPreview, InstanceView, ManifestHost, ManifestSite, Wan } from '../../types/slices';

const wan = (router: string, isp: string, asn: number, location: string, net: string, bridge: string): Wan =>
  ({ router, isp, asn, location, customer_net: `${net}.0/24`, bridge, ip: `${net}.2`, gateway: `${net}.1` });

export const host = (name: string, extra: Partial<ManifestHost> = {}): ManifestHost => ({
  name, hostname: `mb-${name}`, site: 'hq', segment: 'hq-lan', ip: '192.168.0.10', public_ip: null, mgmt_ip: '10.0.5.20',
  fqdns: [], roles: [], labels: {}, image: 'grayspace-ubuntu-lxc', status: 'running', ...extra,
});

/** A counted host (`count: n` in the spec): ws-01, ws-02, … with the segment's next addresses */
export const counted = (name: string, n: number, extra: Partial<ManifestHost> = {}, net = '192.168.0'): ManifestHost[] =>
  Array.from({ length: n }, (_, i) => host(`${name}-${String(i + 1).padStart(2, '0')}`, { ip: `${net}.${10 + i}`, ...extra }));

const HQ: ManifestSite = {
  name: 'hq', router: 'lum-chi', isp: 'Lumen', location: 'Chicago', wan_ip: '209.151.130.2', routed: false, public_prefix: null,
  wans: [wan('lum-chi', 'Lumen', 3356, 'Chicago', '209.151.130', 'v332')],
  edge: 'mb-hq-edge', edge_host: { hostname: 'mb-hq-edge', status: 'running', mgmt_ip: '10.0.5.9', image: 'grayspace-alpine' },
  segments: [{ name: 'hq-lan', cidr: '192.168.0.0/24', gateway: '192.168.0.1' }, { name: 'hq-dmz', cidr: '192.168.20.0/24', gateway: '192.168.20.1' }],
};

const BRANCH: ManifestSite = {
  name: 'branch', router: 'com-nyc', isp: 'Comcast', location: 'New York', wan_ip: '73.12.4.2', routed: true, public_prefix: '73.12.9.0/24',
  wans: [wan('com-nyc', 'Comcast', 7922, 'New York', '73.12.4', 'v340'), wan('are-nyc', 'Arelion', 1299, 'New York', '62.115.8', 'v341')],
  edge: 'mb-branch-edge', edge_host: { hostname: 'mb-branch-edge', status: 'stopped', mgmt_ip: '10.0.5.10', image: 'grayspace-alpine' },
  segments: [{ name: 'br-lan', cidr: '73.12.9.0/25', gateway: '73.12.9.1' }],
};

export const MANIFEST: InstanceView = {
  id: 'mb', slice: { slug: 'meridian-bank', version: 'sha256:1' }, enclave: { slug: 'meridian-bank', version: 'sha256:1' },
  core: { name: 'grayspace/2026.11', csv_sha256: 'x', scope: 'full' }, state: 'ready',
  sites: [HQ, BRANCH],
  hosts: [
    host('web01', { segment: 'hq-dmz', ip: '192.168.20.10', public_ip: '209.151.130.3', roles: ['web'], fqdns: ['www.meridian-bank.com'] }),
    ...counted('ws', 12, { roles: ['ghosts-client'] }),
    ...counted('br-ws', 3, { site: 'branch', segment: 'br-lan', public_ip: null, status: 'unknown' }, '73.12.9'),
    // At a router no site attaches to, and at one a site does
    host('news', { site: null, segment: null, ip: '62.115.40.5', public_ip: '62.115.40.5', image: 'ghosts-pandora' }),
    host('corp', { site: null, segment: null, ip: '209.151.130.7', public_ip: '209.151.130.7', roles: ['web'], status: 'stopped' }),
  ],
  dns: [], certificates: [], created: '2026-11-16T00:00:00+00:00', updated: '2026-11-16T00:00:00+00:00', error: null, stages_done: [], jobs: [],
};

/** The same enclave before it exists: what validation plans for it */
export const PREVIEW: AllocationPreview = {
  sites: MANIFEST.sites.map(({ name, edge, routed, public_prefix, wans, segments }) => ({ name, edge, routed, public_prefix, wans, segments })),
  hosts: MANIFEST.hosts.map(({ name, hostname, site, segment, ip, public_ip, image, roles, fqdns }) => ({ name, hostname, site, segment, ip, public_ip, image, roles, fqdns })),
};
