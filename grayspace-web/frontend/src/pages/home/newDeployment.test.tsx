import React from 'react';
import { act, fireEvent, render, screen } from '@testing-library/react';
import { fakeServer, PLATFORM } from '../../testing';
import { NewDeploymentModal } from './NewDeploymentModal';

const TWO_CRUCIBLES = { ...PLATFORM, crucible: [...PLATFORM.crucible, { ...PLATFORM.crucible[0], id: 'cru2', name: 'Other' }] };

const open = (platform: unknown = PLATFORM, taken?: string[], post: { status: number; body: unknown } = { status: 201, body: { id: 'ex2' } }) => {
  const calls = fakeServer((url, init) => {
    if (url.endsWith('/api/v1/platform')) return { body: platform };
    if (url.endsWith('/api/v1/deployments') && init?.method === 'POST') return post;
    return undefined;
  });
  const created = jest.fn();
  render(<NewDeploymentModal taken={taken} onClose={() => undefined} onCreated={created} />);
  return { calls, created };
};
const create = async () => { await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Create and open the builder' })); }); };

describe('a new deployment', () => {
  it('runs on a connection and node, with a Player view if asked', async () => {
    const { calls, created } = open();
    expect(await screen.findByLabelText('Proxmox connection')).toHaveValue('site');
    expect(screen.getByLabelText('Node')).toHaveValue('pve1');
    fireEvent.change(screen.getByLabelText('ID'), { target: { value: 'ex2' } });
    fireEvent.change(screen.getByLabelText('Node'), { target: { value: 'pve2' } });
    fireEvent.click(screen.getByLabelText(/Create a Player view/));
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Create and open the builder' })); });
    const post = calls.find((c) => c.init?.method === 'POST')!;
    expect(JSON.parse(String(post.init?.body))).toEqual({ id: 'ex2', description: '', placement: { connection: 'site', node: 'pve2' },
      options: { player: true, player_connection: 'cru' } });
    expect(created).toHaveBeenCalled();
  });

  it('retries failed deploys by itself if asked', async () => {
    const { calls } = open();
    await screen.findByLabelText('Proxmox connection');
    fireEvent.change(screen.getByLabelText('ID'), { target: { value: 'ex2' } });
    expect(screen.queryByLabelText('up to')).not.toBeInTheDocument();
    fireEvent.click(screen.getByLabelText('Retry a failed deploy automatically'));
    fireEvent.change(screen.getByLabelText('up to'), { target: { value: '3' } });
    await create();
    expect(JSON.parse(String(calls.find((c) => c.init?.method === 'POST')!.init?.body)).options).toEqual({ player: false, auto_retry: true, auto_retry_attempts: 3 });
  });

  it('asks which Crucible when there are two', async () => {
    open(TWO_CRUCIBLES);
    fireEvent.change(await screen.findByLabelText('ID'), { target: { value: 'ex2' } });
    fireEvent.click(screen.getByLabelText(/Create a Player view/));
    expect(screen.getByRole('button', { name: 'Create and open the builder' })).toBeDisabled();
    fireEvent.change(screen.getByLabelText('Crucible connection'), { target: { value: 'cru2' } });
    expect(screen.getByRole('button', { name: 'Create and open the builder' })).toBeEnabled();
  });

  it('starts at the name, and suggests the ID from it', async () => {
    const { calls } = open(PLATFORM, ['ex1']);
    await screen.findByLabelText('Proxmox connection');
    expect(screen.getByLabelText('Name')).toHaveFocus();
    fireEvent.change(screen.getByLabelText('Name'), { target: { value: 'Exercise' } });
    expect(screen.getByLabelText('ID')).toHaveValue('exer');
    fireEvent.change(screen.getByLabelText('Name'), { target: { value: 'Exercise Bravo' } });
    expect(screen.getByLabelText('ID')).toHaveValue('eb');
    await create();
    expect(JSON.parse(String(calls.find((c) => c.init?.method === 'POST')!.init?.body))).toMatchObject({ id: 'eb', name: 'Exercise Bravo' });
  });

  it('suggests an ID no deployment it knows has', async () => {
    open(PLATFORM, ['eb', 'eb2']);
    fireEvent.change(await screen.findByLabelText('Name'), { target: { value: 'Exercise Bravo' } });
    expect(screen.getByLabelText('ID')).toHaveValue('eb3');
    fireEvent.change(screen.getByLabelText('Name'), { target: { value: '' } });
    expect(screen.getByLabelText('ID')).toHaveValue('');
    expect(screen.getByRole('button', { name: 'Create and open the builder' })).toBeDisabled();
  });

  it('leaves an ID that was typed alone, even an emptied one', async () => {
    open();
    fireEvent.change(await screen.findByLabelText('Name'), { target: { value: 'Exercise Bravo' } });
    fireEvent.change(screen.getByLabelText('ID'), { target: { value: 'XB' } });
    expect(screen.getByLabelText('ID')).toHaveValue('xb');
    fireEvent.change(screen.getByLabelText('Name'), { target: { value: 'Exercise Charlie' } });
    expect(screen.getByLabelText('ID')).toHaveValue('xb');
    fireEvent.change(screen.getByLabelText('ID'), { target: { value: '' } });
    fireEvent.change(screen.getByLabelText('Name'), { target: { value: 'Exercise Delta' } });
    expect(screen.getByLabelText('ID')).toHaveValue('');
  });

  it("says by the ID that it is another deployment's, until it changes", async () => {
    // One this user can't see: only the server knows
    const { created } = open(PLATFORM, [], { status: 409, body: { detail: "A deployment 'eb' already exists" } });
    fireEvent.change(await screen.findByLabelText('Name'), { target: { value: 'Exercise Bravo' } });
    await create();
    expect(screen.getByRole('alert')).toHaveTextContent("A deployment 'eb' already exists");
    expect(screen.getByLabelText('ID')).toHaveAccessibleDescription("A deployment 'eb' already exists");
    expect(created).not.toHaveBeenCalled();
    expect(screen.getByRole('button', { name: 'Create and open the builder' })).toBeEnabled();
    fireEvent.change(screen.getByLabelText('ID'), { target: { value: 'eb5' } });
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  it('says to ask an admin when there is no connection to deploy on', async () => {
    // Builders see only connections that isolate management: none may be left
    open({ proxmox: [], crucible: [], default_proxmox: null });
    expect(await screen.findByText(/keeps\s+users of the simulation off the management network/)).toBeInTheDocument();
    expect(screen.getByText(/Ask an admin to add or enforce one/)).toBeInTheDocument();
  });
});
