"""GraySpace Web Application - FastAPI Backend."""
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from routers import topology, websocket, containers, traffic, console, desktop, networks, reset, link_traffic, interface_zones, dns, ca, changes, presets, base, base_actions, capabilities, player
from routers import api_docs, ca_bundle, events, images, instances, jobs, map as map_router, rollout, slices, summary
from config import settings
from services.auth import TokenAuthMiddleware
from services.request_user import RequestUserMiddleware
import asyncio
import logging

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s"
)
logger = logging.getLogger(__name__)

# Create FastAPI application
app = FastAPI(
    title="GraySpace Management API",
    description="API for managing and visualizing GraySpace network simulation",
    version="1.0.0"
)

# Token auth on write routes and console/desktop sessions (services/auth.py). CORS is added
# after it so that it wraps it, and 401s still carry CORS headers.
app.add_middleware(TokenAuthMiddleware)
# Who the control plane says made the request, for attribution (services/request_user.py)
app.add_middleware(RequestUserMiddleware)

# Only the configured origins (GRAYSPACE_CORS_ORIGINS) may call the API from a browser. The token
# travels in a header, not a cookie, so credentials are not allowed.
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["Authorization", "Content-Type"],
)

# Include routers
app.include_router(topology.router)
app.include_router(websocket.router)
app.include_router(containers.router)
app.include_router(traffic.router)
app.include_router(console.router)
app.include_router(desktop.router)
app.include_router(networks.router)
app.include_router(reset.router)
app.include_router(link_traffic.router)
app.include_router(interface_zones.router)
app.include_router(dns.router)
app.include_router(ca.router)
app.include_router(changes.router)
app.include_router(changes.legacy_router)
app.include_router(presets.router)
app.include_router(presets.legacy_router)
app.include_router(base_actions.router)
app.include_router(base_actions.legacy_router)
app.include_router(player.router)
app.include_router(base.router)
app.include_router(base.legacy_router)
app.include_router(capabilities.router)
app.include_router(slices.router)
app.include_router(slices.legacy_router)
app.include_router(instances.router)
app.include_router(jobs.router)
app.include_router(images.router)
app.include_router(map_router.router)
app.include_router(events.router)
app.include_router(ca_bundle.router)
app.include_router(summary.router)
app.include_router(rollout.router)
# Swagger for the Terrain API contract at /api/docs
app.include_router(api_docs.router)
api_docs.mount_assets(app)


@app.on_event("startup")
async def startup_event():
    """Application startup tasks."""
    logger.info("=" * 80)
    logger.info("GraySpace Web Application Starting")
    logger.info("=" * 80)
    from pathlib import Path
    from services import dev_simulation
    from services.proxmox_client import proxmox_client
    logger.info(f"Environment ID: {settings.environment_id}")
    logger.info(f"Proxmox: {proxmox_client.url()}, node {settings.proxmox_node or '(none)'}, {proxmox_client.auth_summary()}, "
                f"TLS verification {'on' if settings.proxmox_verify_ssl else 'off'}")
    logger.info(f"Tfvars: {settings.tfvars_path} ({'present: a core version is deployed or parsed' if Path(settings.tfvars_path).is_file() else 'absent: nothing deployed'})")
    logger.info(f"Data: {settings.data_path}; environment file: {settings.environment_file or '(none)'}")
    logger.info(f"Prometheus URL: {settings.prometheus_url}")
    from services import mgmt_net
    try:
        logger.info(f"Guests on the management network are reached {mgmt_net.describe()}")
    except ValueError as e:
        logger.error(f"GRAYSPACE_MGMT_PROXY: {e}; connections to guests will fail")
    if not settings.api_token:
        logger.warning("GRAYSPACE_API_TOKEN is not set: the Terrain API and every write route will refuse requests")
    logger.info("=" * 80)

    # Whether Proxmox answers, in the log once at start (without delaying it): the readiness checks
    # say so later, but only when someone opens them
    if not dev_simulation.enabled() and settings.proxmox_api_host:
        async def probe_proxmox():
            status = await asyncio.to_thread(proxmox_client.get_node_status)
            if status is not None:
                logger.info(f"Proxmox at {proxmox_client.url()} answers: node {settings.proxmox_node} is up")
            else:
                logger.error(f"Proxmox at {proxmox_client.url()} didn't answer for node {settings.proxmox_node}: "
                             f"{proxmox_client.last_error}. Admin > Platform's Test reaches it from the control plane, "
                             f"on the connection's port; this is where the deployment's own calls go")
        asyncio.create_task(probe_proxmox())

    # Load persisted mutations
    from services.mutation_tracker import mutation_tracker
    from services.topology_service import topology_service
    mutation_tracker.load()
    mutation_tracker.validate_against_tfvars(topology_service.tfvars_data)

    # Job runner for base and slice jobs (only where a GraySpace checkout can run Terraform and Ansible)
    from services import base_jobs, rollout  # noqa: F401  (registers the base job and rollout kinds)
    from services.slices import stages  # noqa: F401  (registers the job kinds)
    from services.slices.runner import runner
    from services import dev_simulation
    if dev_simulation.enabled():
        from services import dev_jobs
        dev_jobs.register()
    else:
        # Before any job runs: a job that died with the management firewall's egress rule open
        from services import mgmt_firewall
        try:
            await asyncio.wait_for(mgmt_firewall.close_egress_on_start(), 20)
        except asyncio.TimeoutError:
            logger.warning("Timed out checking the management firewall's egress rule")
        if settings.mgmt_ipfilter_refresh_seconds > 0:
            # Under enforce, the IP filter follows the guests' DHCP leases
            asyncio.create_task(mgmt_firewall.ipfilter_loop(settings.mgmt_ipfilter_refresh_seconds))
    await runner.start()

    # Start state monitoring background task
    from tasks.state_monitor import state_monitor
    asyncio.create_task(state_monitor.start())
    logger.info("State monitor background task started")

    # Start console manager
    from services.console_service import console_manager
    await console_manager.start()
    logger.info("Console manager started")


@app.on_event("shutdown")
async def shutdown_event():
    """Application shutdown tasks."""
    from services.prometheus_client import prometheus_client
    from services.console_service import console_manager
    from tasks.state_monitor import state_monitor

    # Stop state monitor
    await state_monitor.stop()

    from services.slices.runner import runner
    await runner.stop()

    # Stop console manager
    await console_manager.stop()

    # Close clients
    await prometheus_client.close()

    logger.info("GraySpace Web Application Shutdown")


@app.get("/")
async def root():
    """Root endpoint."""
    return {
        "name": "GraySpace Management API",
        "version": "1.0.0",
        "environment_id": settings.environment_id
    }


@app.get("/health")
async def health():
    """Health check endpoint."""
    return {"status": "healthy"}


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000)
