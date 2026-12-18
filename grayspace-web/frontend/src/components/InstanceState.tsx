/** An enclave instance's state as a pill, as the Enclaves page, the router pane and the map's pane show it */
import React from 'react';

export const ACTIVE = ['pending', 'provisioning', 'configuring', 'destroying'];
const TONE: Record<string, string> = { ready: 'ok', failed: 'bad', destroying: 'warn', destroyed: '', pending: '', provisioning: 'info', configuring: 'info' };

export const InstanceState: React.FC<{ state: string }> = ({ state }) => (
  <span className={`gs-pill ${TONE[state] ?? ''}`}>{ACTIVE.includes(state) ? '⟳ ' : ''}{state}</span>
);
