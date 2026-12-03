import React from 'react';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { apiService } from '../services/api';
import { useTopologyStore } from '../stores/topologyStore';
import { fakeServer } from '../testing';
import { InterfacesTab } from './InterfacesTab';

const LINK = {
  id: 'lum-chi:are-chi', source_hostname: 'lum-chi', target_hostname: 'are-chi', type: 'PEERS_WITH' as const,
  subnet: '100.64.0.0/30', source_ip: '100.64.0.1/30', target_ip: '100.64.0.2/30', source_interface: 'eth1', target_interface: 'eth2',
};

const CUSTOMER = {
  hostname: 'lum-chi', interface_name: 'eth3', customer_net: '198.51.100.0/24', bridge: 'v332', vnet_id: null, zone: null,
  zone_type: null, vlan_tag: null, attached_instances: ['mb', 'acme'],
};

const server = (adminDown: { value: boolean }, customers: object[] = []) => fakeServer((url, init) => {
  if (url.endsWith('/customer-interfaces')) return { body: customers };
  if (url.endsWith('/interface-stats')) return { body: { interfaces: [] } };
  if (url.endsWith('/state')) {
    return { body: { bgp_peers: [], ospf_neighbors: [], interfaces: [{ interface: 'eth1', state: adminDown.value ? 'down' : 'up', admin_down: adminDown.value }] } };
  }
  if (url.endsWith('/api/v1/core/actions') && init?.method === 'POST') {
    adminDown.value = JSON.parse(String(init.body)).action === 'interface.down';
    return { body: { message: 'done', admin_down: adminDown.value } };
  }
  return undefined;
});

beforeEach(() => {
  apiService.setDeployment('ex1');
  act(() => useTopologyStore.getState().setLinks([LINK]));
  jest.spyOn(window, 'confirm').mockReturnValue(true);
});
afterEach(() => {
  apiService.setDeployment(null);
  jest.restoreAllMocks();
});

describe('the interfaces tab', () => {
  it('shuts a backbone interface down and brings it up', async () => {
    const adminDown = { value: false };
    const calls = server(adminDown);
    render(<InterfacesTab hostname="lum-chi" canOperate />);
    fireEvent.click(await screen.findByRole('button', { name: 'Shut down eth1' }));
    expect(window.confirm).toHaveBeenCalledWith('The link to are-chi will go down. Shut down eth1?');
    expect(await screen.findByText('ADMIN DOWN')).toBeInTheDocument();
    const action = calls.find((c) => c.url.endsWith('/api/v1/core/actions'));
    expect(JSON.parse(String(action?.init?.body))).toEqual({ action: 'interface.down', target: 'lum-chi:eth1' });
    fireEvent.click(screen.getByRole('button', { name: 'Bring eth1 up' }));
    await waitFor(() => expect(screen.getByRole('button', { name: 'Shut down eth1' })).toBeInTheDocument());
    expect(screen.getByText('UP')).toBeInTheDocument();
  });

  it('warns which enclaves a customer interface cuts off', async () => {
    const calls = server({ value: false }, [CUSTOMER]);
    render(<InterfacesTab hostname="lum-chi" canOperate />);
    expect(await screen.findByText('mb, acme')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Shut down eth3' }));
    expect(window.confirm).toHaveBeenCalledWith('mb and acme will lose connectivity. Shut down eth3?');
    await waitFor(() => expect(calls.some((c) => String(c.init?.body).includes('lum-chi:eth3'))).toBe(true));
  });

  it('shuts a customer interface with no enclaves down without asking', async () => {
    const calls = server({ value: false }, [{ ...CUSTOMER, attached_instances: [] }]);
    render(<InterfacesTab hostname="lum-chi" canOperate />);
    fireEvent.click(await screen.findByRole('button', { name: 'Shut down eth3' }));
    await waitFor(() => expect(calls.some((c) => String(c.init?.body).includes('lum-chi:eth3'))).toBe(true));
    expect(window.confirm).not.toHaveBeenCalled();
  });

  it('has no button without operate access', async () => {
    server({ value: false });
    render(<InterfacesTab hostname="lum-chi" />);
    expect(await screen.findByText('UP')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /eth1/ })).toBeNull();
  });
});
