# Management isolation (../mgmt_firewall.tf, docs/deployments.md): the instance's guests join the
# deployment's security groups on their management NIC. The job renders the mode and the groups
# from the core's state (services/mgmt_firewall.py), so an instance follows what the core applied:
# off until the core has the groups. OCI hosts have no management NIC.

variable "mgmt_firewall" {
  description = "off, audit or enforce: the core's applied mode"
  type        = string
  default     = "off"
  validation {
    condition     = contains(["off", "audit", "enforce"], var.mgmt_firewall)
    error_message = "mgmt_firewall is off, audit or enforce"
  }
}

variable "mgmt_groups" {
  description = "The deployment's security groups, from the core's mgmt_firewall output: mgmt, desktop, egress"
  type        = map(string)
  default     = {}
}

variable "mgmt_desktops" {
  description = "Hosts whose desktop the web UI's proxy opens (:6080 from the controller)"
  type        = list(string)
  default     = []
}

variable "mgmt_rules" {
  description = "Extra outbound rules per host, e.g. a ghosts-client host's GHOSTS API"
  type = map(list(object({
    type    = string
    dest    = optional(string)
    proto   = optional(string)
    dport   = optional(string)
    comment = optional(string)
  })))
  default = {}
}

locals {
  mgmt_firewall_on = var.mgmt_firewall != "off"
  mgmt_base_groups = [for g in ["mgmt", "egress"] : lookup(var.mgmt_groups, g, "")]
  mgmt_desktop     = lookup(var.mgmt_groups, "desktop", "")
}

# Without the core's groups, the guests' rules would name groups Proxmox doesn't have
check "mgmt_groups" {
  assert {
    condition     = !local.mgmt_firewall_on || alltrue([for g in ["mgmt", "desktop", "egress"] : lookup(var.mgmt_groups, g, "") != ""])
    error_message = "mgmt_firewall is on but mgmt_groups lacks mgmt, desktop or egress (the core's mgmt_firewall output)"
  }
}

module "mgmt_firewall" {
  count     = local.mgmt_firewall_on ? 1 : 0
  source    = "../modules/mgmt-firewall"
  mode      = var.mgmt_firewall
  node_name = var.proxmox_node

  guests = merge(
    {
      for k, c in proxmox_virtual_environment_container.edge : k => {
        vm_id    = c.vm_id
        instance = c.network_interface[length(c.network_interface) - 1].mac_address
        kind     = "lxc"
        iface    = "net${length(var.edges[k].interfaces)}"
        mgmt_ip  = try(c.ipv4["eth${length(var.edges[k].interfaces)}"], null)
        groups   = local.mgmt_base_groups
        rules    = lookup(var.mgmt_rules, k, [])
      }
    },
    {
      for k, c in proxmox_virtual_environment_container.lxc : k => {
        vm_id    = c.vm_id
        instance = c.network_interface[1].mac_address
        kind     = "lxc"
        iface    = "net1"
        mgmt_ip  = try(c.ipv4["eth1"], null)
        groups   = concat(local.mgmt_base_groups, contains(var.mgmt_desktops, k) ? [local.mgmt_desktop] : [])
        rules    = lookup(var.mgmt_rules, k, [])
      }
    },
    {
      for k, v in proxmox_virtual_environment_vm.vm : k => {
        vm_id    = v.vm_id
        instance = v.network_device[1].mac_address
        kind     = "vm"
        iface    = "net1"
        # As the guests output: the agent's address that is neither loopback nor the simulated one
        mgmt_ip = try([
          for a in flatten(v.ipv4_addresses) : a
          if a != split("/", var.vm_hosts[k].address)[0] && !startswith(a, "127.")
        ][0], null)
        groups = concat(local.mgmt_base_groups, contains(var.mgmt_desktops, k) ? [local.mgmt_desktop] : [])
        rules  = lookup(var.mgmt_rules, k, [])
      }
    },
  )
}
