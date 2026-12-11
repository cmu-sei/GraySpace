/**
 * One desktop host, full window: what Player opens for a desktop in a new tab (services/player.py
 * gives its VM this page's URL, /d/<deployment>/desktop/<hostname>). No header, no navigation. Who
 * may open it is the server's to say (GET /api/v1/deployments/{id}/desktops/{hostname}): one who
 * operates the deployment, or a member of a Player team that sees the desktop, who may open nothing
 * else of the deployment and so never sees it in their list.
 */
import React, { useEffect, useLayoutEffect, useState } from 'react';
import { useParams } from 'react-router-dom';
import { control } from '../../api/control';
import { DesktopViewer } from '../../components/DesktopViewer';
import { APIError, apiService } from '../../services/api';
import { DesktopAccess } from '../../types/control';

export const DesktopPage: React.FC = () => {
  const { dep = '', hostname = '' } = useParams();
  const [found, setFound] = useState<DesktopAccess | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    setFound(null);
    setError(null);
    control.desktop(dep, hostname)
      .then((d) => !cancelled && setFound(d))
      .catch((e) => !cancelled && setError(e instanceof APIError && e.status === 404
        ? `No desktop ${hostname} in ${dep}, or it isn't yours to open.`
        : `Couldn't check the desktop: ${e instanceof Error ? e.message : String(e)}`));
    return () => { cancelled = true; };
  }, [dep, hostname]);

  useEffect(() => {
    document.title = `${hostname} · ${found?.name || dep} · GraySpace`;
  }, [hostname, dep, found]);

  // The viewer's websocket is the deployment's: set it before the viewer mounts
  const id = found?.deployment;
  const [opened, setOpened] = useState<string | null>(null);
  useLayoutEffect(() => {
    if (!id) return;
    apiService.setDeployment(id);
    setOpened(id);
  }, [id]);

  if (error) return <div className="gs-page"><div className="gs-empty">{error}</div></div>;
  if (!found) return <div className="gs-page"><div className="gs-empty">Loading…</div></div>;
  if (found.worker.state !== 'running') {
    return (
      <div className="gs-page"><div className="gs-banner warn">
        {found.name}'s backend is {found.worker.state}. It restarts on its own; reload this page to connect.
      </div></div>
    );
  }
  if (opened !== found.deployment) return null;
  return (
    <div className="desktop-page">
      <DesktopViewer hostname={hostname} />
    </div>
  );
};
