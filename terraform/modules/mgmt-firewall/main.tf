# The Proxmox firewall on guests' management NICs (docs/deployments.md, Management isolation).
#
# Used by the core (terraform/mgmt_firewall.tf) and by each enclave instance (terraform/slice/),
# only when the mode isn't "off". The guest's management NIC must have firewall = true; no other NIC
# does, so the simulation's traffic never meets these rules. Per guest:
#
# - options: DROP both ways, DHCP allowed, the MAC filter, and (enforce) the IP filter;
# - rules: the deployment's security groups on the management NIC, the guest's own extra rules,
#   and (audit) a final logged ACCEPT each way, so the log shows what enforce would drop;
# - ipfilter-net<N>: the management address the guest reports, which the IP filter allows as
#   its only source. A changed lease is picked up by the next apply.

terraform {
  required_providers {
    proxmox = {
      source = "bpg/proxmox"
    }
  }
}

variable "mode" {
  description = "audit or enforce"
  type        = string
  validation {
    condition     = contains(["audit", "enforce"], var.mode)
    error_message = "mode is audit or enforce (callers skip the module when it is off)"
  }
}

variable "node_name" {
  type = string
}

variable "guests" {
  description = "Guests by name: Proxmox ID, lxc or vm, the management NIC's config key (net3), its address once known, the security groups and extra rules"
  type = map(object({
    vm_id = number
    # New with every create of the guest (its management NIC's MAC): the firewall resources are
    # replaced with the guest, since the provider can't move a guest's rules to a new container
    instance = string
    kind     = string
    iface    = string
    mgmt_ip  = optional(string)
    groups   = list(string)
    rules = optional(list(object({
      type    = string
      dest    = optional(string)
      source  = optional(string)
      proto   = optional(string)
      dport   = optional(string)
      comment = optional(string)
    })), [])
  }))
}

locals {
  enforce = var.mode == "enforce"
}

resource "terraform_data" "guest" {
  for_each = var.guests
  input    = each.value.instance
}

resource "proxmox_virtual_environment_firewall_ipset" "ipfilter" {
  for_each     = local.enforce ? var.guests : {}
  node_name    = var.node_name
  container_id = each.value.kind == "lxc" ? each.value.vm_id : null
  vm_id        = each.value.kind == "vm" ? each.value.vm_id : null
  name         = "ipfilter-${each.value.iface}"
  comment      = "GraySpace: the management address, the only source the IP filter allows"

  lifecycle {
    replace_triggered_by = [terraform_data.guest[each.key]]
  }

  # Always one entry: a block count that depends on an address unknown at plan time is one the
  # provider can't keep (bpg 0.114: "block count changed from 0 to 1"). Without an address the IP
  # filter is off (options below), so the placeholder filters nothing. A plain address, as Proxmox
  # stores it: "0.0.0.0/32" comes back as "0.0.0.0" and would replace the set at every apply.
  cidr {
    name    = coalesce(each.value.mgmt_ip, "0.0.0.0")
    comment = "The guest's management address"
  }
}

resource "proxmox_virtual_environment_firewall_rules" "guest" {
  for_each     = var.guests
  node_name    = var.node_name
  container_id = each.value.kind == "lxc" ? each.value.vm_id : null
  vm_id        = each.value.kind == "vm" ? each.value.vm_id : null

  lifecycle {
    replace_triggered_by = [terraform_data.guest[each.key]]
  }

  dynamic "rule" {
    for_each = each.value.groups
    content {
      security_group = rule.value
      iface          = each.value.iface
      comment        = "GraySpace management access"
    }
  }
  dynamic "rule" {
    for_each = each.value.rules
    content {
      type    = rule.value.type
      action  = "ACCEPT"
      dest    = rule.value.dest
      source  = rule.value.source
      proto   = rule.value.proto
      dport   = rule.value.dport
      iface   = each.value.iface
      comment = rule.value.comment
    }
  }
  # Audit: everything the policies would drop is accepted here, and logged
  dynamic "rule" {
    for_each = local.enforce ? [] : ["in", "out"]
    content {
      type    = rule.value
      action  = "ACCEPT"
      iface   = each.value.iface
      log     = "info"
      comment = "GraySpace audit: enforce would drop this"
    }
  }
}

resource "proxmox_virtual_environment_firewall_options" "guest" {
  for_each      = var.guests
  node_name     = var.node_name
  container_id  = each.value.kind == "lxc" ? each.value.vm_id : null
  vm_id         = each.value.kind == "vm" ? each.value.vm_id : null
  enabled       = true
  input_policy  = "DROP"
  output_policy = "DROP"
  dhcp          = true
  macfilter     = true
  # Without the address in ipfilter-net<N>, the IP filter would drop the guest's own traffic
  ipfilter = local.enforce && each.value.mgmt_ip != null
  ndp      = true
  radv     = false

  lifecycle {
    replace_triggered_by = [terraform_data.guest[each.key]]
  }

  # The rules first, so turning the firewall on never leaves a guest without them
  depends_on = [proxmox_virtual_environment_firewall_rules.guest, proxmox_virtual_environment_firewall_ipset.ipfilter]
}
