/** What every page says while a deployment's backend doesn't answer (core.status "unreachable"). */
import React from 'react';
import { Deployment } from '../types/control';

/** The deployment as people know it: its name, which is its ID when it was given none. */
export const deploymentName = (d: Pick<Deployment, 'id' | 'name'>): string => d.name || d.id;

export const unreachableText = (d: Pick<Deployment, 'id' | 'name'>): string =>
  `Can't reach ${deploymentName(d)}'s backend. Its status is unknown until it responds. An admin can check the server logs.`;

export const Unreachable: React.FC<{ deployment: Deployment }> = ({ deployment }) => (
  <div className="gs-banner warn">{unreachableText(deployment)}</div>
);
