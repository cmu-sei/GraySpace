# Management isolation (docs/deployments.md): the Proxmox firewall on every guest's management NIC,
# so users of the simulation can't reach the management network, while GraySpace's own flows keep
# working. Off by default; a Proxmox connection's management_firewall sets the mode (audit or
# enforce) through TF_VAR_mgmt_firewall in the deployment's environment file.
#
# This workspace owns the deployment's cluster IP sets and security groups (Proxmox's, named after
# environment_id: security group names have at most 18 characters, and IDs at most 4) and the core
# guests' rules. Enclave instances attach their guests to the same groups (terraform/slice/,
# from the "mgmt_firewall" output). The datacenter firewall must be on for any of it to apply: that
# is an admin's step, never GraySpace's (docs/install.md).

variable "mgmt_firewall" {
  description = "off, audit (rules in place, unmatched traffic accepted and logged) or enforce"
  type        = string
  default     = "off"
  validation {
    condition     = contains(["off", "audit", "enforce"], var.mgmt_firewall)
    error_message = "mgmt_firewall is off, audit or enforce"
  }
}

variable "mgmt_sources" {
  description = "Addresses or CIDRs the controller reaches the management network from, as the guests see it (a NAT's address when there is one)"
  type        = list(string)
  default     = []
}

variable "mgmt_allow" {
  description = "Destinations guests may reach on management: the proxy, the management resolver. dest is an address or CIDR; no dport allows every port"
  type = list(object({
    dest    = string
    dport   = optional(string)
    proto   = optional(string, "tcp")
    comment = optional(string, "")
  }))
  default = []
}

locals {
  mgmt_firewall_on = var.mgmt_firewall != "off"
  # The groups enclave instances attach to as well
  mgmt_groups = {
    mgmt     = "${var.environment_id}-mgmt"
    exporter = "${var.environment_id}-exp"
    prom     = "${var.environment_id}-prom"
    desktop  = "${var.environment_id}-dsk"
    egress   = "${var.environment_id}-egress"
  }
  mgmt_ipsets = {
    ctl  = "${var.environment_id}-ctl"
    prom = "${var.environment_id}-prom"
    rtr  = "${var.environment_id}-rtr"
  }
  prom_entries   = [coalesce(try(proxmox_virtual_environment_container.prometheus.ipv4["veth0"], null), "127.255.255.254")]
  router_entries = [for i, k in sort(keys(var.routers)) : coalesce(local.core_mgmt_ip[k], cidrhost("127.255.0.0/17", i + 1))]
  # The management address of a core container: its last NIC's
  core_mgmt_ip = {
    for k, c in merge(
      proxmox_virtual_environment_container.routers,
      proxmox_virtual_environment_container.core_dns,
      proxmox_virtual_environment_container.core_ca,
    ) : k => try(c.ipv4["eth${length(merge(var.routers, var.core_dns, var.core_ca)[k].interfaces)}"], null)
  }
}

resource "proxmox_virtual_environment_firewall_ipset" "mgmt" {
  for_each = local.mgmt_firewall_on ? local.mgmt_ipsets : {}
  name     = each.value
  comment  = "GraySpace ${var.environment_id}: ${each.key == "ctl" ? "the controller's sources" : each.key == "prom" ? "Prometheus" : "core routers (scrape targets)"}"

  # A known number of entries in a stable order: one per guest, by name. A count that depends on
  # addresses unknown at plan time is one the provider can't keep ("block count changed"), and
  # entries that shift position replace the set. A guest without an address yet holds a loopback
  # placeholder, unique per position, which no guest sends from.
  dynamic "cidr" {
    for_each = each.key == "ctl" ? var.mgmt_sources : each.key == "prom" ? local.prom_entries : local.router_entries
    content {
      name = cidr.value
    }
  }

  lifecycle {
    precondition {
      condition     = each.key != "ctl" || length(var.mgmt_sources) > 0
      error_message = "mgmt_firewall is on but mgmt_sources is empty: GraySpace couldn't reach its own guests. Set the controller's source addresses (a Proxmox connection's management_sources, or TF_VAR_mgmt_sources)."
    }
  }
}

resource "proxmox_virtual_environment_cluster_firewall_security_group" "mgmt" {
  count   = local.mgmt_firewall_on ? 1 : 0
  name    = local.mgmt_groups.mgmt
  comment = "GraySpace ${var.environment_id}: SSH from the controller"

  rule {
    type    = "in"
    action  = "ACCEPT"
    proto   = "tcp"
    dport   = "22"
    source  = "+${local.mgmt_ipsets.ctl}"
    comment = "Ansible, checks and jobs over SSH"
  }

  depends_on = [proxmox_virtual_environment_firewall_ipset.mgmt]
}

resource "proxmox_virtual_environment_cluster_firewall_security_group" "exporter" {
  count   = local.mgmt_firewall_on ? 1 : 0
  name    = local.mgmt_groups.exporter
  comment = "GraySpace ${var.environment_id}: the exporters, for Prometheus"

  rule {
    type    = "in"
    action  = "ACCEPT"
    proto   = "tcp"
    dport   = "9100,9342"
    source  = "+${local.mgmt_ipsets.prom}"
    comment = "node and frr exporters"
  }

  depends_on = [proxmox_virtual_environment_firewall_ipset.mgmt]
}

resource "proxmox_virtual_environment_cluster_firewall_security_group" "prom" {
  count   = local.mgmt_firewall_on ? 1 : 0
  name    = local.mgmt_groups.prom
  comment = "GraySpace ${var.environment_id}: Prometheus"

  rule {
    type    = "in"
    action  = "ACCEPT"
    proto   = "tcp"
    dport   = "9090"
    source  = "+${local.mgmt_ipsets.ctl}"
    comment = "The web app's queries"
  }
  rule {
    type    = "out"
    action  = "ACCEPT"
    proto   = "tcp"
    dport   = "9100,9342"
    dest    = "+${local.mgmt_ipsets.rtr}"
    comment = "Scrapes"
  }

  depends_on = [proxmox_virtual_environment_firewall_ipset.mgmt]
}

resource "proxmox_virtual_environment_cluster_firewall_security_group" "desktop" {
  count   = local.mgmt_firewall_on ? 1 : 0
  name    = local.mgmt_groups.desktop
  comment = "GraySpace ${var.environment_id}: enclave desktops, for the web UI's desktop proxy"

  rule {
    type    = "in"
    action  = "ACCEPT"
    proto   = "tcp"
    dport   = "6080"
    source  = "+${local.mgmt_ipsets.ctl}"
    comment = "websockify"
  }

  depends_on = [proxmox_virtual_environment_firewall_ipset.mgmt]
}

# What guests reach on management while GraySpace configures them: management_allow (the proxy,
# the resolver) and, for package installs without a proxy, the internet on 80 and 443 through the
# management gateway. Every rule stays off: jobs that run Ansible turn them on for the run and off
# again (services/mgmt_firewall.py; scripts/mgmt_egress.py for task configure), so outside a job a
# guest reaches nothing on management, not even the site's proxy or resolver.
resource "proxmox_virtual_environment_cluster_firewall_security_group" "egress" {
  count   = local.mgmt_firewall_on ? 1 : 0
  name    = local.mgmt_groups.egress
  comment = "GraySpace ${var.environment_id}: the proxy, the resolver and package installs, on only while a job runs Ansible"

  dynamic "rule" {
    for_each = var.mgmt_allow
    content {
      type    = "out"
      action  = "ACCEPT"
      dest    = rule.value.dest
      proto   = rule.value.proto
      dport   = rule.value.dport
      enabled = false
      comment = rule.value.comment
    }
  }
  rule {
    type    = "out"
    action  = "ACCEPT"
    proto   = "tcp"
    dport   = "80,443"
    enabled = false
    comment = "Opened by GraySpace jobs"
  }
}

module "mgmt_firewall" {
  count     = local.mgmt_firewall_on ? 1 : 0
  source    = "./modules/mgmt-firewall"
  mode      = var.mgmt_firewall
  node_name = var.proxmox_node

  guests = merge(
    {
      for k, c in proxmox_virtual_environment_container.routers : k => {
        vm_id    = c.vm_id
        instance = c.network_interface[length(c.network_interface) - 1].mac_address
        kind     = "lxc"
        iface    = "net${length(var.routers[k].interfaces)}"
        mgmt_ip  = local.core_mgmt_ip[k]
        groups   = [local.mgmt_groups.mgmt, local.mgmt_groups.exporter, local.mgmt_groups.egress]
      }
    },
    {
      for k, c in merge(proxmox_virtual_environment_container.core_dns, proxmox_virtual_environment_container.core_ca) : k => {
        vm_id    = c.vm_id
        instance = c.network_interface[length(c.network_interface) - 1].mac_address
        kind     = "lxc"
        iface    = "net${length(merge(var.core_dns, var.core_ca)[k].interfaces)}"
        mgmt_ip  = local.core_mgmt_ip[k]
        groups   = [local.mgmt_groups.mgmt, local.mgmt_groups.egress]
      }
    },
    {
      prometheus = {
        vm_id    = proxmox_virtual_environment_container.prometheus.vm_id
        instance = proxmox_virtual_environment_container.prometheus.network_interface[0].mac_address
        kind     = "lxc"
        iface    = "net0"
        mgmt_ip  = try(proxmox_virtual_environment_container.prometheus.ipv4["veth0"], null)
        groups   = [local.mgmt_groups.mgmt, local.mgmt_groups.prom, local.mgmt_groups.egress]
      }
    },
  )

  depends_on = [
    proxmox_virtual_environment_cluster_firewall_security_group.mgmt,
    proxmox_virtual_environment_cluster_firewall_security_group.exporter,
    proxmox_virtual_environment_cluster_firewall_security_group.prom,
    proxmox_virtual_environment_cluster_firewall_security_group.egress,
  ]
}

# Read by enclave jobs from this state (services/mgmt_firewall.py): the mode the core applied and
# the groups to attach to. Null when off.
output "mgmt_firewall" {
  value = local.mgmt_firewall_on ? {
    mode       = var.mgmt_firewall
    groups     = local.mgmt_groups
    sources    = var.mgmt_sources
    prometheus = try(proxmox_virtual_environment_container.prometheus.ipv4["veth0"], null)
  } : null
}
