# Management isolation (mgmt_firewall.tf), with every provider mocked (tests/test_terraform.py runs
# it with the golden tier-1 tfvars, like base_images.tftest.hcl).

mock_provider "proxmox" {}
mock_provider "tls" {}
mock_provider "local" {}
mock_provider "null" {}
mock_provider "random" {}
mock_provider "crucible" {}

variables {
  proxmox_node        = "pve"
  proxmox_host_addr   = "10.0.0.2"
  proxmox_blockstore  = "local-lvm"
  proxmox_filestore   = "local"
  proxmox_mgmt_bridge = "vmbr0"
  proxmox_vm_bridge   = "vmbr1"
  environment_id      = "abc"
  router_password     = "x"
}

run "off_by_default" {
  command = plan
  assert {
    condition     = length(proxmox_virtual_environment_cluster_firewall_security_group.mgmt) == 0 && length(proxmox_virtual_environment_firewall_ipset.mgmt) == 0 && length(module.mgmt_firewall) == 0
    error_message = "Off: no groups, IP sets or guest rules"
  }
  assert {
    condition     = alltrue([for r in proxmox_virtual_environment_container.routers : alltrue([for nic in r.network_interface : nic.firewall != true])])
    error_message = "Off: no NIC meets the Proxmox firewall"
  }
  assert {
    condition     = output.mgmt_firewall == null
    error_message = "Off: enclave jobs see no groups"
  }
}

run "enforce" {
  command = plan
  variables {
    mgmt_firewall = "enforce"
    mgmt_sources  = ["10.0.0.2"]
    mgmt_allow    = [{ dest = "192.0.2.10", dport = "80", comment = "proxy" }, { dest = "10.0.0.1", dport = "53", proto = "udp" }]
  }
  assert {
    condition     = toset([for g in proxmox_virtual_environment_cluster_firewall_security_group.mgmt : g.name]) == toset(["abc-mgmt"]) && length(proxmox_virtual_environment_cluster_firewall_security_group.egress) == 1
    error_message = "The deployment's groups, named after environment_id"
  }
  assert {
    condition     = alltrue([for g in concat(proxmox_virtual_environment_cluster_firewall_security_group.mgmt, proxmox_virtual_environment_cluster_firewall_security_group.exporter, proxmox_virtual_environment_cluster_firewall_security_group.prom, proxmox_virtual_environment_cluster_firewall_security_group.desktop, proxmox_virtual_environment_cluster_firewall_security_group.egress) : length(g.name) <= 18])
    error_message = "Proxmox allows at most 18 characters in a security group name"
  }
  assert {
    condition     = proxmox_virtual_environment_cluster_firewall_security_group.mgmt[0].rule[0].source == "+abc-ctl" && proxmox_virtual_environment_cluster_firewall_security_group.mgmt[0].rule[0].dport == "22"
    error_message = "SSH only from the controller's IP set"
  }
  assert {
    condition     = length(proxmox_virtual_environment_cluster_firewall_security_group.mgmt[0].rule) == 1
    error_message = "The always-on group allows SSH from the controller and nothing else"
  }
  assert {
    condition     = [for r in proxmox_virtual_environment_cluster_firewall_security_group.egress[0].rule : "${r.type} ${coalesce(r.dest, "any")}:${r.dport}/${r.proto}"] == ["out 192.0.2.10:80/tcp", "out 10.0.0.1:53/udp", "out any:80,443/tcp"]
    error_message = "mgmt_allow and direct 80/443 are in the egress window"
  }
  assert {
    condition     = alltrue([for r in proxmox_virtual_environment_cluster_firewall_security_group.egress[0].rule : r.enabled == false])
    error_message = "The egress window is closed unless a job opens it"
  }
  assert {
    condition     = alltrue([for r in proxmox_virtual_environment_container.routers : r.network_interface[length(r.network_interface) - 1].firewall == true && alltrue([for nic in slice(r.network_interface, 0, length(r.network_interface) - 1) : nic.firewall != true])])
    error_message = "Only the management NIC (the last) meets the firewall: the simulation's never do"
  }
  assert {
    condition     = proxmox_virtual_environment_container.prometheus.network_interface[0].firewall
    error_message = "Prometheus's management NIC too"
  }
  assert {
    condition     = output.mgmt_firewall.mode == "enforce" && output.mgmt_firewall.groups.desktop == "abc-dsk"
    error_message = "Enclave jobs read the mode and groups from the output"
  }
}

run "enforce_needs_sources" {
  command = plan
  variables {
    mgmt_firewall = "enforce"
  }
  expect_failures = [proxmox_virtual_environment_firewall_ipset.mgmt]
}
