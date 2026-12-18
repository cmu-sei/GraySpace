/** What the switcher and the home page say about a deployment, from its record and summary. */
import { Deployment, DeploymentState } from '../types/control';

/** The deployment's backend didn't answer, so whether its core is deployed can't be told (contract 1.34). */
export const isUnreachable = (d: Deployment | null | undefined): boolean => d?.core?.status === 'unreachable';

/** Live: a core is deployed (healthy, degraded, or unknown: deployed, its health unread). The operate views need one. */
export const isLive = (d: Deployment | null | undefined): boolean =>
  Boolean(d?.core && d.core.status !== 'not_deployed' && d.core.status !== 'unreachable');

/** Whether something may be deployed, so settings fixed at creation are locked: also while that can't be told,
 * and after a failure, which may have left guests behind. */
export const mayHaveDeployed = (d: Deployment): boolean =>
  isLive(d) || isUnreachable(d) || busy(deploymentState(d)) || deploymentState(d) === 'failed'
  || Boolean(d.summary?.instances_live || d.summary?.instances_failed);

/** The chip for the job that is queued or running: the summary's active job is the one someone started, so a
 * rollout and not the stage it is at, and an enclave job only when it was started on its own. */
const JOB_STATES: Record<string, DeploymentState> = {
  rollout: 'deploying',
  deploy_base: 'deploying',
  destroy_base: 'destroying',
  configure_base: 'configuring',
  create_instance: 'adding',
  destroy_instance: 'removing',
};

const BUSY: DeploymentState[] = ['deploying', 'destroying', 'configuring', 'adding', 'removing'];

/** A job is queued or running. */
export const busy = (state: DeploymentState): boolean => BUSY.includes(state);

/** The saved draft differs from what is deployed, and nothing is applying it. Only once something is deployed:
 * before that the whole draft is pending, which Draft already says. */
export const changesPending = (d: Deployment): boolean =>
  isLive(d) && Boolean(d.summary?.draft?.changes) && !busy(deploymentState(d));

export const deploymentState = (d: Deployment): DeploymentState => {
  if (d.worker.state !== 'running') return 'down';
  if (isUnreachable(d)) return 'unreachable';
  const summary = d.summary;
  // A job says more than the health it is changing, so its chip wins
  const working = summary?.active_job && JOB_STATES[summary.active_job.kind];
  if (working) return working;
  // Live or not: a deploy that failed partway leaves a core that is deployed, and still failed
  if (summary?.last_core_job?.state === 'failed') return 'failed';
  if (!isLive(d)) return summary?.draft?.saved ? 'draft' : 'none';
  return d.core?.status === 'degraded' ? 'degraded' : 'live';
};

export const STATE_LABELS: Record<DeploymentState, [string, string]> = {
  none: ['', 'Not deployed'],
  draft: ['info', 'Draft'],
  deploying: ['info', 'Deploying'],
  destroying: ['info', 'Destroying'],
  configuring: ['info', 'Configuring'],
  adding: ['info', 'Adding enclave'],
  removing: ['info', 'Removing enclave'],
  live: ['ok', 'Live'],
  degraded: ['warn', 'Degraded'],
  failed: ['bad', 'Failed'],
  down: ['bad', 'Worker down'],
  unreachable: ['warn', 'Not answering'],
};
