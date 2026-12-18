/**
 * One job: what it does stage by stage (the stage titles from the API), a rollout's jobs, the log
 * as it streams, and Cancel and Retry for those who build here. A rollout shows the log of the step
 * it is at, and of any step chosen, in place.
 */
import React, { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import { CopyButton } from '../../components/CopyButton';
import { apiService } from '../../services/api';
import { JobRecord, ProgressNode } from '../../types/slices';
import { guestHint, linesAbout, ProgressTree } from './ProgressTree';
import { ago, countdown, duration, isFinished, kindLabel, progressShare, progressText, retryWait, stageStatuses, stageTitle, STATE_TONE, stripAnsi, targetLabel } from './format';

const MARK: Record<string, string> = { done: '✓', current: '⟳', failed: '✕', skipped: '↷', pending: '○' };

export const StatePill: React.FC<{ state: string }> = ({ state }) => (
  <span className={`gs-pill ${STATE_TONE[state] ?? ''}`}>{state === 'running' ? '⟳ ' : ''}{state}</span>
);

export const StageList: React.FC<{ job: JobRecord }> = ({ job }) => {
  const statuses = stageStatuses(job);
  return (
    <ol className="gs-stages">
      {job.stages.map((stage, i) => (
        <li key={stage} className={statuses[i]}>
          <span className="gs-stage-mark">{MARK[statuses[i]]}</span>
          <span>{stageTitle(job, stage)}</span>
          {statuses[i] === 'current' && job.attempt && <span className="gs-muted">· {job.attempt}</span>}
        </li>
      ))}
    </ol>
  );
};

/** The jobs a rollout's stages ran, by stage. */
const childIds = (job: JobRecord): Record<string, string> => ((job.result as { children?: Record<string, string> } | null)?.children) || {};

/**
 * The stage whose log a rollout shows unless one is chosen: the one it is at or stopped at, when a job runs
 * it. Null is the rollout's own log: what it did step by step, and all there is of a preset or the Player view.
 */
export const logStage = (job: JobRecord): string | null =>
  (job.kind === 'rollout' && job.state !== 'succeeded' && job.stage && childIds(job)[job.stage] ? job.stage : null);

/** A rollout's jobs, each with where it is; Log shows a step's log below, Open its own page. */
const Children: React.FC<{ deploymentId: string; job: JobRecord; shown: string | null; onShow: (stage: string) => void }> = ({ deploymentId, job, shown, onShow }) => {
  const [children, setChildren] = useState<JobRecord[]>([]);
  useEffect(() => {
    let stopped = false;
    const load = () => apiService.getJobs({ parent: job.id, limit: 200 }).then((list) => !stopped && setChildren(list.reverse())).catch(() => undefined);
    load();
    const timer = isFinished(job) ? undefined : setInterval(load, 2000);
    return () => {
      stopped = true;
      if (timer) clearInterval(timer);
    };
  }, [job]);
  const planned = job.stages;
  // Stages the rollout runs itself (presets, the Player view) have no child job: their state is the rollout's
  const own = stageStatuses(job);
  const OWN: Record<string, string> = { done: 'succeeded', skipped: 'succeeded', current: 'running', failed: 'failed', pending: 'waiting' };
  const inline = (stage: string) => stage === 'player' || stage === 'preset' || stage.startsWith('preset:');
  const byStage = (stage: string) => children.find((c) => c.id === childIds(job)[stage]);
  return (
    <div className="gs-box">
      <h3>Steps</h3>
      {planned.map((stage, i) => {
        const child = byStage(stage);
        return (
          <div key={stage} className={`gs-child ${child?.state ?? 'queued'}${shown === stage ? ' shown' : ''}`}>
            <div className="gs-row">
              <span>{stageTitle(job, stage)}</span>
              <span className="gs-spacer" />
              {child ? <StatePill state={child.state} />
                : inline(stage) && OWN[own[i]] !== 'waiting' ? <StatePill state={OWN[own[i]]} /> : <span className="gs-pill">waiting</span>}
              {childIds(job)[stage] && (
                <button className="gs-btn ghost sm" aria-pressed={shown === stage} aria-label={`Log of ${stageTitle(job, stage)}`} onClick={() => onShow(stage)}>Log</button>
              )}
              {child && <Link className="gs-btn ghost sm" to={`/d/${deploymentId}/jobs/${child.id}`}>Open</Link>}
            </div>
            {child && child.state !== 'succeeded' && <div className="gs-muted" style={{ marginTop: 4, fontSize: 11 }}>{progressText(child)}</div>}
            {child?.error && <div className="gs-muted" style={{ marginTop: 4 }}>{child.error}</div>}
          </div>
        );
      })}
    </div>
  );
};

/** A failed job's details as text, for whoever looks into it: the job, where it failed, the error and the log's end. */
const failureReport = (deploymentId: string, job: JobRecord, log: string): string => [
  `Deployment: ${deploymentId}`,
  `Job: ${job.id} (${kindLabel(job.kind)}, ${targetLabel(job.target)})`,
  `State: ${progressText(job)}`,
  `Error: ${job.error ?? ''}`,
  '',
  'Log (last 60 lines):',
  ...stripAnsi(log).split('\n').slice(-60),
].join('\n');

/**
 * A job's log as it streams. It follows the log's end until the reader scrolls up, and again once they
 * scroll back down: decided from their scrolling, not after a chunk lands, since a chunk of Terraform or
 * Ansible output is often taller than any "near the end" margin.
 */
const useJobLog = (jobId: string | null) => {
  const [log, setLog] = useState('');
  const ref = useRef<HTMLPreElement>(null);
  const following = useRef(true);
  useEffect(() => {
    setLog('');
    following.current = true;
    if (!jobId) return undefined;
    const controller = new AbortController();
    apiService.streamJobLog(jobId, (text) => setLog((prev) => prev + text), controller.signal).catch(() => undefined);
    return () => controller.abort();
  }, [jobId]);
  useLayoutEffect(() => {
    const el = ref.current;
    if (el && following.current) el.scrollTop = el.scrollHeight;
  }, [log]);
  const onScroll = () => {
    const el = ref.current;
    if (el) following.current = el.scrollHeight - el.scrollTop - el.clientHeight < 24;
  };
  return { log, ref, onScroll };
};

/**
 * summary: where the job is in one line with a progress bar, its error, and the steps and log behind
 * Details (Review's deploy); otherwise all of it.
 */
export const JobDetail: React.FC<{ deploymentId: string; jobId: string; canBuild: boolean; onRetried: (id: string) => void; summary?: boolean }> = ({
  deploymentId, jobId, canBuild, onRetried, summary = false,
}) => {
  const [job, setJob] = useState<JobRecord | null>(null);
  const [error, setError] = useState<string | null>(null);
  // A rollout's step whose log was chosen ('' for the rollout's own); null follows the step it is at
  const [picked, setPicked] = useState<string | null>(null);
  const following = picked === null;
  const stage = !job ? null : following ? logStage(job) : picked || null;
  // What the job has made of each guest, and the guest whose lines of the log are shown
  const [tree, setTree] = useState<ProgressNode | null>(null);
  const [guest, setGuest] = useState<ProgressNode | null>(null);
  const { log, ref: logRef, onScroll: onLogScroll } = useJobLog(!job ? null : guest?.job || (stage && childIds(job)[stage]) || job.id);

  useEffect(() => {
    let stopped = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    setJob(null);
    setError(null);
    setPicked(null);
    setTree(null);
    setGuest(null);
    const poll = async () => {
      try {
        const current = await apiService.getJob(jobId);
        // With the job, so the two agree; a server without the route (or a job with nothing to show) has no tree
        const progress = await apiService.getJobProgress(jobId).catch(() => null);
        if (stopped) return;
        setJob(current);
        setTree(progress?.tree ?? null);
        if (isFinished(current)) return;
      } catch (err) {
        if (!stopped) setError(err instanceof Error ? err.message : String(err));
      }
      if (!stopped) timer = setTimeout(poll, 2000);
    };
    poll();
    return () => {
      stopped = true;
      if (timer) clearTimeout(timer);
    };
  }, [jobId]);

  // An automatic retry counts down to its start
  const [, tick] = useState(0);
  const waiting = job ? retryWait(job) : 0;
  useEffect(() => {
    if (!waiting) return undefined;
    const timer = setInterval(() => tick((n) => n + 1), 1000);
    return () => clearInterval(timer);
  }, [waiting > 0]); // eslint-disable-line react-hooks/exhaustive-deps

  const act = async (fn: () => Promise<void>) => {
    setError(null);
    try {
      await fn();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  };

  if (!job) return <div className="gs-box">{error ? <div className="gs-banner bad">{error}</div> : <span className="gs-muted">Loading {jobId}…</span>}</div>;
  const finished = isFinished(job);
  const retryable = (job.state === 'failed' || job.state === 'cancelled') && !job.parent;
  const rollout = job.kind === 'rollout';
  const steps = rollout
    ? <Children deploymentId={deploymentId} job={job} shown={guest ? null : stage} onShow={(chosen) => { setGuest(null); setPicked(chosen === picked ? null : chosen); }} />
    : null;
  // The guest as the tree has it now: its state moves on while its lines are shown
  const find = (node: ProgressNode | null, id: string): ProgressNode | null =>
    (!node ? null : node.id === id && node.children.length === 0 ? node : node.children.reduce<ProgressNode | null>((hit, c) => hit ?? find(c, id), null));
  const chosen = guest && (find(tree, guest.id) ?? guest);
  // Which log this is, for a rollout: its own, or a step's, and a way back to the one that is running
  const logHead = chosen ? (
    <div className="gs-row" style={{ gap: 6, marginBottom: 6 }}>
      <span className={chosen.state === 'error' ? 'gs-finding bad' : 'gs-muted'} style={{ flex: 1 }}>{guestHint(chosen)}. The lines that name it:</span>
      <button className="gs-btn ghost sm" onClick={() => setGuest(null)}>The whole log</button>
    </div>
  ) : rollout && (
    <div className="gs-row" style={{ gap: 6, marginBottom: 6 }}>
      <span className="gs-muted">{stage ? stageTitle(job, stage) : 'The deploy, step by step'}{following && stage && !finished ? ' (the running step)' : ''}</span>
      <span className="gs-spacer" />
      {stage !== null && <button className="gs-btn ghost sm" onClick={() => setPicked('')}>The deploy's own log</button>}
      {!following && logStage(job) !== stage && <button className="gs-btn ghost sm" onClick={() => setPicked(null)}>{finished ? 'Back' : 'Follow the running step'}</button>}
    </div>
  );
  const shownLog = chosen ? linesAbout(stripAnsi(log), chosen.id) : stripAnsi(log);
  const logText = <pre ref={logRef} className="gs-log" onScroll={onLogScroll}>{shownLog || (chosen ? `Nothing names ${chosen.id} yet.` : finished ? 'No output.' : 'Waiting for output…')}</pre>;
  // A chosen guest's lines are shown with the tree; the log below is the whole one again when it is let go
  const progress = tree && (
    <div className="gs-box">
      <h3>Progress <span className="gs-muted" style={{ fontWeight: 400 }}>{tree.done}/{tree.total} guests done</span></h3>
      <ProgressTree tree={tree} active={!finished} selected={guest?.id ?? null} onSelect={(node) => setGuest(guest?.id === node.id ? null : node)} />
      {chosen && <div style={{ marginTop: 8 }}>{logHead}{logText}</div>}
    </div>
  );

  return (
    <div>
      <div className="gs-box">
        <h3>
          {kindLabel(job.kind)} <span className="gs-tag">{targetLabel(job.target)}</span> <StatePill state={job.state} />
          <span className="gs-spacer" />
          {canBuild && !finished && !job.cancel_requested && (
            <button className="gs-btn ghost sm" onClick={() => act(async () => setJob(await apiService.cancelJob(job.id)))}>Cancel</button>
          )}
          {canBuild && retryable && (
            <button className="gs-btn sm" title={job.stage ? `Resumes at "${stageTitle(job, job.stage)}"` : undefined}
              onClick={() => act(async () => onRetried((await apiService.retryJob(job.id)).job.id))}>
              Retry
            </button>
          )}
        </h3>
        <div className="gs-muted">
          <span className="gs-mono">{job.id}</span>
          {job.by && <> · by {job.by}</>}
          {' · '}queued {ago(job.created)}
          {job.started && <> · {finished ? 'took' : 'running for'} {duration(job)}</>}
          {job.retry_of && <> · retry of <Link to={`/d/${deploymentId}/jobs/${job.retry_of}`}>{job.retry_of}</Link></>}
          {job.retry_number && <> · attempt {job.retry_number + 1}{job.retry_limit ? ` of ${job.retry_limit + 1}` : ''}</>}
        </div>
        {waiting > 0 && !job.cancel_requested && (
          <div className="gs-banner info" style={{ marginTop: 8, marginBottom: 0 }}>
            Retrying in {countdown(waiting)}: the deploy failed, and this deployment retries by itself.{canBuild ? ' Cancel stops it.' : ''}
          </div>
        )}
        {job.parent && (
          <div className="gs-banner info" style={{ marginTop: 8, marginBottom: 0 }}>
            Part of deploy <Link to={`/d/${deploymentId}/jobs/${job.parent}`}>{job.parent}</Link>{job.state === 'failed' ? '; retry the deploy to resume it' : ''}.
          </div>
        )}
        {job.cancel_requested && !finished && <div className="gs-banner warn" style={{ marginTop: 8, marginBottom: 0 }}>Cancelling: interrupting the running command.</div>}
        {summary && (
          <div style={{ marginTop: 8 }}>
            <div>{progressText(job)}</div>
            <div className="gs-bar" style={{ marginTop: 4 }}><i style={{ width: `${Math.round(progressShare(job) * 100)}%`, background: job.state === 'failed' ? 'var(--gs-bad)' : undefined }} /></div>
          </div>
        )}
        {job.error && (
          <div className="gs-banner bad" style={{ marginTop: 8, marginBottom: 0 }}>
            {job.error}
            {(job.state === 'failed' || job.state === 'cancelled') && (
              <div style={{ marginTop: 6 }}>
                <CopyButton text={() => failureReport(deploymentId, job, log)} label="Copy debug info" />
              </div>
            )}
          </div>
        )}
        {error && <div className="gs-banner bad" style={{ marginTop: 8, marginBottom: 0 }}>{error}</div>}
      </div>
      {progress}
      {summary ? (
        <details className="gs-box">
          <summary style={{ cursor: 'pointer' }}>Details</summary>
          {steps ?? <StageList job={job} />}
          {!chosen && logHead}
          {!chosen && logText}
        </details>
      ) : (
        <>
          {steps ?? <div className="gs-box"><h3>Stages</h3><StageList job={job} /></div>}
          {!chosen && (
            <div className="gs-box">
              <h3>Log</h3>
              {logHead}
              {logText}
            </div>
          )}
        </>
      )}
    </div>
  );
};
