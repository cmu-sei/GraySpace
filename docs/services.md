# Core Services

GraySpace deploys two categories of core internet services alongside the router infrastructure: DNS servers and Certificate Authorities. These run as Alpine LXC containers hosted on routers throughout the topology.

## DNS Infrastructure

The DNS infrastructure models a realistic delegation hierarchy with 18 servers across 4 roles, distributed globally.

### Architecture

```
Root Servers (root-a, root-k, root-m)
  └── TLD Servers (dns-gtld, dns-gov, dns-ru, dns-cn, dns-apnic, dns-lacnic)
        └── Hosting Providers (dns-aws, dns-namecheap, dns-ovh, dns-cloudflare, dns-alibaba)

Resolvers (dns-google, dns-quad9, dns-krnic, dns-yandex)
```

### Roles

| Role | Count | Purpose |
|------|-------|---------|
| `root-dns` | 3 | Authoritative for `.` zone, delegates TLDs |
| `tld` | 6 | Authoritative for top-level domains (com, net, org, gov, ru, etc.) |
| `hosting` | 5 | Host zone files for second-level domains (like Cloudflare, AWS Route53) |
| `resolver` | 4 | Recursive resolvers that walk the delegation chain (like Google DNS, Quad9) |

### How It Works

All DNS servers run BIND on Alpine Linux. The delegation chain works like the real internet:

1. **Root servers** contain NS records pointing TLDs to the appropriate TLD server.
2. **TLD servers** contain stub zones with NS records delegating second-level domains to hosting providers.
3. **Hosting providers** start with empty zone directories. Domains are created dynamically through the GraySpace web app or directly via SSH.
4. **Resolvers** use root hints to recursively resolve queries through the full chain.

### Creating Domains

Domains can be created through the GraySpace web application (Core Services → DNS → Create Domain). This:

1. Selects a hosting provider (random if not specified)
2. Adds NS delegation records to the appropriate TLD server
3. Creates a zone file on the hosting provider with SOA, NS, and optional A/MX/CNAME records
4. Reloads BIND on both servers

Domains are also manageable via the REST API at `POST /api/v1/dns/domains`.

### DNS Server Locations

DNS servers are distributed across the topology on various ISP routers. Each server has a dedicated subnet advertised via BGP, making it reachable from anywhere in the simulation. See `bases/grayspace/2026.11/hosted_by.csv` for the full mapping.

---

## Certificate Authorities

GraySpace includes 4 independent Certificate Authorities running [step-ca](https://smallstep.com/docs/step-ca/), distributed globally. These allow exercise participants to request SSL/TLS certificates for domains they create.

### CA Servers

| CA Name | Hostname | Location | ISP |
|---------|----------|----------|-----|
| GrayTrust | ca-graytrust | Ashburn, US | Comcast |
| SecureSign | ca-securesign | Copenhagen, EU | TDC |
| NetCert | ca-netcert | Tokyo, APAC | Singtel |
| CyberLock | ca-cyberlock | Frankfurt, EU | Lumen |

Each CA is fully independent with its own root certificate, intermediate CA, and signing endpoint — modeling how real-world CAs (DigiCert, Let's Encrypt, Sectigo) operate as separate trust anchors.

### Requesting Certificates

Certificates can be requested through two interfaces:

**In-simulation web UI** (accessible from within the topology):

- Browse to the CA's service IP (e.g., `http://63.140.38.10`). Port 80 redirects to the page, served over HTTPS on port 8443 with a certificate the CA issues to itself (step-ca itself has port 443), so guests that trust the GraySpace CAs get no warning
- Create an account (a name and a password of 8 characters or more), or sign in
- Enter a domain name and click "Issue Certificate"
- Download the `.crt` and `.key` files

See [Accounts on a CA's Web UI](#accounts-on-a-cas-web-ui) for what an account sees.

**GraySpace management web app** (Core Services → Certificate Authorities):

- Click a CA card to open the detail modal
- Enter a domain name in the "Issue Certificate" form
- Download the certificate and key from the result

**REST API**:

```
POST /api/v1/ca/certificates/issue
{
  "domain": "example.com",
  "ca_hostname": "ca-graytrust"  // optional, random if omitted
}
```

### Accounts on a CA's Web UI

Each CA's web UI has its own accounts, which users of the simulated internet register themselves. An account belongs to one CA: the same person registers again at another CA.

- A signed-in user issues certificates and sees and revokes their own, and nobody else's. Asking to revoke someone else's certificate is answered as one that doesn't exist
- Anyone with an account can still issue for any name: there is no domain validation
- Names have 3 to 32 characters (lowercase letters, digits, `.`, `_`, `-`, starting with a letter); passwords 8 or more. A user can change their password, which signs out their other sessions. There is no password reset: register another account
- Passwords are stored hashed (scrypt, a salt per account) in a SQLite database on the CA, `/etc/step-ca/web-ui/ca-web-ui.db`; the session is a signed cookie. Failed sign-ins (10 in 5 minutes) and registrations (60 an hour) are limited per client address; a site behind NAT is one address
- The root certificate stays public: `http://<CA>/api/root`, also over plain HTTP

**GraySpace is the admin.** The app makes a random admin token on the CA, in `/etc/step-ca/web-ui/admin.token`, which only root reads. GraySpace reads it on the CA itself, in the same SSH command that asks the app (`curl` to `http://localhost`, the one client plain HTTP still serves), so the token never leaves the host. With it GraySpace lists every certificate with its owner, issues and revokes any:

- What GraySpace issues belongs to the owner `grayspace`, a name no account can take: the certificates of enclaves (noted with the enclave, e.g. `enclave mb`) and those issued in the CAs tab (noted with who asked). No user of a CA's page sees them
- Certificates a CA issued before its web UI had accounts became `grayspace`'s when the new app first started; the old list is kept on the CA as `/etc/step-ca/issued_certs.json.migrated`
- The CAs tab lists every certificate with its owner

A deployed core's CAs get the accounts at their next `task configure` (or the API's configure job). Until then GraySpace works with the old app as before, and its list has no owners.

### Certificate Properties

- Issued without domain validation (no DNS-01 challenge in current implementation)
- Default duration: 24 hours
- Format: PEM (ECDSA P-256)
- Private keys are returned at issuance time only and never stored server-side

### Revoking Certificates

Revoking a certificate stops the CA from renewing it, and nothing else: the CAs publish no revocation list (no CRL or OCSP is configured), so clients accept a revoked certificate until it expires (24 hours by default; an enclave's certificates 720 hours). The CA's page and the CAs tab say so where they revoke.

A user revokes their own certificates on the CA's web UI. Any certificate can be revoked through the GraySpace web app (click the "Revoke" button in the CA detail modal) or via the API, which ask the CA's web UI, so its list and the owner's own show it as revoked:

```
POST /api/v1/ca/{hostname}/certificates/revoke
{
  "serial": "certificate-serial-number"
}
```

---

## Desktops

A desktop in the simulated internet is an enclave host made from the GraySpace desktop image
(`grayspace-desktop`, built by `packer/desktop-lxc/`): an Ubuntu 24.04 container with a Fluxbox
desktop reachable in the browser over noVNC. `examples/slices/residential-customer.yaml` is a
household with one, behind a home router on Comcast.

### What's Installed

- Fluxbox, with desktop icons (pcmanfm) and a panel (tint2) for the applications below
- Firefox (Mozilla's package), set to use the simulated DNS and to trust the GraySpace CAs
- A terminal (LXTerminal), a text editor (Mousepad) and a file manager (PCManFM)
- Admin and network tools: ping, traceroute, mtr, dig, curl, nc, tcpdump, nmap, ssh, vim, tmux and more
- x11vnc (on localhost, no password) and websockify for the browser's VNC session. Configure sets
  websockify to require the host's credential, which only GraySpace's desktop proxy sends

The desktop runs as the user `user`, who has passwordless sudo.

### Accessing Desktops

Desktop hosts have a **Desktop** button next to Console in the web app's Enclaves page. It opens an
in-browser noVNC session connected to the host's VNC server.

Core versions up to `grayspace/2026.10` had a desktop client (`lum-fluxbox`); the core's clients were
retired with that version.
