import React from 'react';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { apiService } from '../services/api';
import { fakeServer } from '../testing';
import { CAServer } from '../types';
import { CADetailModal } from './CADetailModal';

const SERVER: CAServer = {
  hostname: 'ca-graytrust', ca_name: 'GrayTrust', role: 'ca', ip_address: '63.140.38.10', subnet: '63.140.38.0/24', router: 'com-ash',
  router_location: null, router_isp: 'Comcast', cores: 2, memory: 512, disk: 32, deployed: true,
};

const cert = (serial: string, subject: string, owner: string | null, extra: object = {}) => ({
  serial, subject, names: [subject], not_before: 'Dec 18 10:00:00 2026 GMT', not_after: 'Dec 19 10:00:00 2026 GMT', status: 'active',
  revoked_at: null, owner, note: null, ...extra,
});

beforeEach(() => apiService.setDeployment('ex1'));
afterEach(() => apiService.setDeployment(null));

const server = (certificates: object[]) => fakeServer((url, init) => {
  if (url.endsWith('/api/v1/ca/ca-graytrust/certificates')) return { body: { hostname: 'ca-graytrust', certificates: certificates.map((c) => ({ ...c })) } };
  if (url.endsWith('/api/v1/ca/ca-graytrust/certificates/revoke') && init?.method === 'POST') {
    const { serial } = JSON.parse(String(init.body));
    certificates.forEach((c: any) => { if (c.serial === serial) c.status = 'revoked'; });
    return { body: { success: true, message: 'revoked' } };
  }
  return undefined;
});

const open = () => render(<CADetailModal server={SERVER} onClose={() => undefined} onOpenConsole={() => undefined} />);

describe('a CA\'s certificates', () => {
  it('lists every certificate with its owner: the CA\'s accounts and GraySpace', async () => {
    server([
      cert('7', 'www.alice.example', 'alice'),
      cert('6', 'www.meridian-bank.com', 'grayspace', { note: 'enclave mb' }),
      cert('5', 'old.example', 'bob', { status: 'revoked' }),
    ]);
    open();
    const alice = (await screen.findByText('www.alice.example')).closest('tr') as HTMLElement;
    expect(screen.getByRole('columnheader', { name: 'Owner' })).toBeInTheDocument();
    expect(within(alice).getByText('alice')).toBeInTheDocument();
    const enclave = screen.getByText('www.meridian-bank.com').closest('tr') as HTMLElement;
    expect(within(enclave).getByText('grayspace')).toBeInTheDocument();
    expect(within(enclave).getByText('(enclave mb)')).toBeInTheDocument();
    // A revoked one says so and can't be revoked again
    const revoked = screen.getByText('old.example').closest('tr') as HTMLElement;
    expect(within(revoked).getByText('revoked')).toBeInTheDocument();
    expect(within(revoked).queryByRole('button', { name: 'Revoke' })).toBeNull();
    expect(screen.getAllByRole('button', { name: 'Revoke' })).toHaveLength(2);
  });

  it('says what revoking does before it revokes anyone\'s certificate', async () => {
    const calls = server([cert('7', 'www.alice.example', 'alice')]);
    window.confirm = jest.fn(() => true);
    open();
    await screen.findByText('www.alice.example');
    expect(screen.getByText(/Clients accept it until it expires: the CA publishes no revocation list/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Revoke' }));
    expect(window.confirm).toHaveBeenCalledWith(expect.stringContaining('Revoking stops the CA from renewing a certificate'));
    await waitFor(() => expect(screen.getByText('revoked')).toBeInTheDocument());
    const revoke = calls.find((c) => c.url.endsWith('/deployments/ex1/api/v1/ca/ca-graytrust/certificates/revoke'));
    expect(JSON.parse(String(revoke?.init?.body)).serial).toBe('7');
  });

  it('shows no owner for a CA whose app has no accounts yet', async () => {
    server([{ serial: '1F', subject: 'old.example', not_before: 'a', not_after: 'b', status: 'active', owner: null, note: null }]);
    open();
    const row = (await screen.findByText('old.example')).closest('tr') as HTMLElement;
    expect(within(row).getByText('-')).toBeInTheDocument();
  });
});
