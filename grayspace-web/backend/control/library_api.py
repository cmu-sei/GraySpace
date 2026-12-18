"""/api/v1/library/enclaves: enclaves published for every deployment of this GraySpace (control/library.py).

    GET    /api/v1/library/enclaves                               every published enclave with its versions (anyone signed in)
    GET    /api/v1/library/enclaves/{slug}
    GET    /api/v1/library/enclaves/{slug}/versions/{number}      a version with its spec
    POST   /api/v1/library/enclaves                               publish a deployment's stored spec (builders and admins with build access there); ?dry_run=true
    POST   /api/v1/library/enclaves/{slug}/versions/{number}/use  copy a version into a deployment's store (build access there)
    DELETE /api/v1/library/enclaves/{slug}/versions/{number}      unpublish a version (its publisher, admins)
    DELETE /api/v1/library/enclaves/{slug}                        unpublish the enclave

Publishing reads the spec from the deployment's worker and has it checked there against the
deployment's core; using a version stores a copy through the worker's own PUT /enclaves/{slug}.
Both are made as the caller (proxy.call), after the access the proxy would ask of them: a
deployment that isn't the caller's to see is a 404.
"""
import asyncio
from typing import Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request, Response
from pydantic import ValidationError

from control import api, audit, auth, library, proxy
from control.access import SERVICE, Principal
from control.models import PublishedEnclave, PublishedSpec, PublishedVersion, PublishRequest, PublishResult, UseRequest, UseResult
from models.slices import SLUG, SliceSpec

router = APIRouter(prefix="/api/v1/library/enclaves", tags=["library"], dependencies=[Depends(auth.current)])

Slug = Path(..., pattern=SLUG)
Number = Path(..., ge=1, le=10**9)


def _call(fn, *args):
    try:
        return fn(*args)
    except library.LibraryError as e:
        raise HTTPException(e.status, e.detail) from None


def _admin(principal: Principal) -> bool:
    return principal.can("library:manage")


def _view(index: Dict, principal: Principal) -> PublishedEnclave:
    versions = [PublishedVersion(**v) for v in reversed(index["versions"])]
    return PublishedEnclave(slug=index["slug"], publisher=index.get("publisher") or SERVICE.username, versions=versions, latest=versions[0].number,
                            mine=library._may_change(index, principal.username, _admin(principal)))


async def _worker(deployment_id: str, principal: Principal, method: str, path: str, missing: Optional[str] = None, **kwargs) -> Dict:
    """The worker's JSON answer. Its 404 is `missing`, its 409 and 422 the caller's own; anything else it refuses is a 502."""
    response = await proxy.call(deployment_id, principal, method, path, **kwargs)
    if response.status_code == 404 and missing:
        raise HTTPException(404, missing)
    try:
        body = response.json()
    except ValueError:
        body = {}
    if response.status_code in (409, 422):
        raise HTTPException(response.status_code, body.get("detail") or response.text[:300])
    if response.status_code >= 400:
        raise HTTPException(502, f"Deployment '{deployment_id}' answered {method} {path} with {response.status_code}: "
                                 f"{body.get('detail') or response.text[:300]}")
    return body


@router.get("", response_model=List[PublishedEnclave])
async def list_published(principal: Principal = Depends(auth.current)):
    """The enclaves published for every deployment, each with its versions, newest first: who
    published it, when, from which deployment, and the core it was valid on. Anyone signed in."""
    return [_view(index, principal) for index in library.listing()]


@router.get("/{slug}", response_model=PublishedEnclave)
async def get_published(slug: str = Slug, principal: Principal = Depends(auth.current)):
    return _view(_call(library.get, slug), principal)


@router.get("/{slug}/versions/{number}", response_model=PublishedSpec)
async def get_published_version(slug: str = Slug, number: int = Number):
    """A published version and its spec. Anyone signed in: a published spec is shared with every user
    of this GraySpace, with whatever its role variables hold."""
    entry, spec = _call(library.version, slug, number)
    return PublishedSpec(**entry, slug=slug, spec=spec)


@router.post("", response_model=PublishResult, status_code=201,
             responses={200: {"description": "dry_run: what publishing would do", "model": PublishResult},
                        403: {"description": "Not a builder or an admin, no build access to the deployment, or the slug is someone else's"},
                        404: {"description": "No such deployment (or it isn't yours to see), or no such enclave in it"},
                        409: {"description": "The deployment has no core chosen, or this content is a version of the slug already"},
                        422: {"description": "The spec has errors on the deployment's core; detail.findings lists them"}})
async def publish(body: PublishRequest, request: Request, response: Response,
                  dry_run: bool = Query(False, description="Check and report, publish nothing: the number it would get, the findings on "
                                        "the deployment's core, and the variables that look like secrets or site addresses"),
                  principal: Principal = Depends(auth.require("library:publish"))):
    """Publish a version of an enclave a deployment has stored, for every deployment to use. The server
    reads the spec from the deployment (you need build access to it: sharing its enclaves is its builders' to decide) and checks it against that deployment's
    core, the one its draft names, alone: it must resolve without errors there, and that core is
    recorded with the version. The first to publish a slug is its publisher; new versions of it are
    theirs and admins' to publish.

    Everyone who signs in can read a published spec. `sensitive` lists the role variables and
    container environment variables that look like secrets or addresses of the site; look at them
    in a dry run first. They are a warning: nothing is refused for them."""
    api._get(body.deployment, principal, "build")
    where = f"in deployment '{body.deployment}'"
    stored = await _worker(body.deployment, principal, "GET", f"/api/v1/enclaves/{body.slug}", params={"version": body.version} if body.version else None,
                           missing=f"No enclave '{body.slug}'" + (f" version {body.version}" if body.version else "") + f" {where}")
    try:
        spec = SliceSpec.model_validate({**(stored.get("spec") or {}), "slug": body.publish_as or body.slug})
    except ValidationError as e:
        raise HTTPException(422, f"Enclave '{body.slug}' {where} can't be published as '{body.publish_as or body.slug}': "
                                 f"{'; '.join(err['msg'] for err in e.errors())}") from None
    number = _call(library.next_number, spec.slug, principal.username, _admin(principal), spec.version())
    draft = await _worker(body.deployment, principal, "GET", "/api/v1/draft")
    core = draft.get("core") or draft.get("base")
    if not core or not core.get("version"):
        raise HTTPException(409, f"Deployment '{body.deployment}' has no core chosen: an enclave is published as valid on a core")
    checked = await _worker(body.deployment, principal, "POST", f"/api/v1/enclaves/{spec.slug}/validate", json=spec.canonical(),
                            params={"core": core["version"], "scope": core.get("scope") or "full", "core_only": "true"})
    result = PublishResult(slug=spec.slug, number=number, version=spec.version(), core=core["version"], scope=core.get("scope") or "full",
                           valid=bool(checked.get("valid")), findings=checked.get("findings") or [], sensitive=library.sensitive(spec.canonical()))
    if dry_run:
        audit.annotate(request.scope, skip=True)
        response.status_code = 200
        return result
    errors = [f for f in result.findings if f.severity == "error"]
    if errors:
        raise HTTPException(422, {"message": f"Enclave '{body.slug}' has errors on {result.core}, the core of deployment "
                                             f"'{body.deployment}': " + "; ".join(f"{f.code} {f.message}" for f in errors),
                                  "findings": [f.model_dump() for f in errors]})
    entry = await asyncio.to_thread(_call, library.publish, spec, principal.username, _admin(principal), body.note.strip(), result.core,
                                    result.scope, body.deployment, principal.kind == "user")
    audit.annotate(request.scope, deployment=body.deployment, detail=f"published enclave {spec.slug} version {entry['number']} ({result.core})")
    result.number, result.published = entry["number"], PublishedVersion(**entry)
    return result


@router.post("/{slug}/versions/{number}/use", response_model=UseResult,
             responses={403: {"description": "You can't build the deployment"},
                        404: {"description": "No such version, or no such deployment (or it isn't yours to see)"},
                        409: {"description": "The deployment uses the slug for a spec that isn't a copy of this enclave: name another (store_as)"}})
async def use(body: UseRequest, request: Request, slug: str = Slug, number: int = Number, principal: Principal = Depends(auth.current)):
    """Copy a published version into a deployment's own store, where a draft can then pin it
    (`version`) like any stored enclave. Needs build access to the deployment. The copy is the
    deployment's: later versions, and unpublishing, don't reach it. Where it came from is kept with
    it and returned by the deployment's `GET /api/v1/enclaves` (`library`).

    Refused when the deployment already has that slug for something that isn't a copy of this
    enclave; `store_as` stores it under another."""
    api._get(body.deployment, principal, "build")
    _, spec = _call(library.version, slug, number)
    target = body.store_as or slug
    stored = await _worker(body.deployment, principal, "PUT", f"/api/v1/enclaves/{target}", json={**spec, "slug": target},
                           params={"library": f"{slug}@{number}"})
    audit.annotate(request.scope, deployment=body.deployment,
                   detail=f"copied published enclave {slug} version {number} in" + (f" as {target}" if target != slug else ""))
    return UseResult(deployment=body.deployment, slug=target, version=stored["version"], created=stored["created"],
                     library={"slug": slug, "number": number}, findings=stored.get("findings") or [])


@router.delete("/{slug}/versions/{number}", status_code=204, responses={403: {"description": "Not its publisher or an admin"}})
async def unpublish_version(request: Request, slug: str = Slug, number: int = Number, principal: Principal = Depends(auth.current)):
    """Unpublish one version. Its publisher and admins. Copies deployments made of it stay as they
    are, and its number isn't used again."""
    await asyncio.to_thread(_call, library.unpublish, slug, number, principal.username, _admin(principal))
    audit.annotate(request.scope, detail=f"unpublished enclave {slug} version {number}")
    return Response(status_code=204)


@router.delete("/{slug}", status_code=204, responses={403: {"description": "Not its publisher or an admin"}})
async def unpublish(request: Request, slug: str = Slug, principal: Principal = Depends(auth.current)):
    """Unpublish an enclave with every version. Its publisher and admins. Copies in deployments stay."""
    gone = await asyncio.to_thread(_call, library.unpublish, slug, None, principal.username, _admin(principal))
    audit.annotate(request.scope, detail=f"unpublished enclave {slug} ({len(gone)} version{'s' if len(gone) != 1 else ''})")
    return Response(status_code=204)
