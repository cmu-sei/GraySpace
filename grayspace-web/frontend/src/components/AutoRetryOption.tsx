/**
 * A deployment's automatic retry (its auto_retry and auto_retry_attempts options): a deploy that fails is
 * retried without being asked, from the step that failed.
 */
import React from 'react';
import { DeploymentOptions } from '../types/control';
import { Tip } from './Tip';

export const DEFAULT_ATTEMPTS = 2;

export const AutoRetryOption: React.FC<{ options: DeploymentOptions; onChange: (options: DeploymentOptions) => void; idPrefix: string; disabled?: boolean }> = ({
  options, onChange, idPrefix, disabled,
}) => (
  <div className="gs-row" style={{ gap: 8, flexWrap: 'wrap', marginTop: 8 }}>
    <label htmlFor={`${idPrefix}-auto-retry`} style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
      <input id={`${idPrefix}-auto-retry`} type="checkbox" checked={Boolean(options.auto_retry)} disabled={disabled}
        onChange={(e) => onChange({ ...options, auto_retry: e.target.checked })} />
      Retry a failed deploy automatically
    </label>
    <Tip text="A deploy that fails is retried from the step that failed: after a minute, then every five. Not after a check fails (the platform's, the enclaves'), which needs a change first, and not once the configuration has changed. A retry that waits can be cancelled from Jobs." />
    {options.auto_retry && (
      <>
        <label className="gs-muted" htmlFor={`${idPrefix}-auto-retry-attempts`}>up to</label>
        <select id={`${idPrefix}-auto-retry-attempts`} className="gs-input" style={{ width: 60 }} disabled={disabled}
          value={options.auto_retry_attempts ?? DEFAULT_ATTEMPTS} onChange={(e) => onChange({ ...options, auto_retry_attempts: Number(e.target.value) })}>
          {[1, 2, 3, 4, 5].map((n) => <option key={n} value={n}>{n}</option>)}
        </select>
        <span className="gs-muted">time{(options.auto_retry_attempts ?? DEFAULT_ATTEMPTS) === 1 ? '' : 's'}</span>
      </>
    )}
  </div>
);
