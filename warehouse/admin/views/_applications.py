# SPDX-License-Identifier: Apache-2.0
"""Reusable admin "application / request" queue helpers.

Shared by the organization-application and namespace-application admin queues
(and adoptable by future approval-queue features). Encapsulates the bits that
every review queue repeats: parsing the status filter and "turbo mode"
(jumping straight to the next pending item after acting on one).
"""

from __future__ import annotations

import typing

from pyramid.httpexceptions import HTTPSeeOther

if typing.TYPE_CHECKING:
    from pyramid.request import Request


def turbo_redirect(
    request: Request,
    *,
    next_item,
    detail_route,
    id_param,
    done_route,
    done_message,
):
    """If ``turbo`` is requested, advance to the next pending item's detail.

    Returns an ``HTTPSeeOther`` when turbo mode is on (to ``next_item``'s detail,
    or to ``done_route`` with ``done_message`` flashed when the queue is empty),
    or ``None`` when turbo is off so the caller can fall back to its normal
    redirect.
    """
    if not request.params.get("turbo"):
        return None
    if next_item is not None:
        return HTTPSeeOther(
            request.route_path(detail_route, **{id_param: next_item.id})
        )
    request.session.flash(done_message, queue="success")
    return HTTPSeeOther(request.route_path(done_route))
