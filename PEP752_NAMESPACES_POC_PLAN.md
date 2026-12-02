# POC: PEP 752 Namespace Reservations (Organizations-only)

> POC / AI-mockup work intended for the private `pypi/warehouse-pocs` repo, not the
> production warehouse. Reviewed jointly by Claude (Opus 4.8) + Codex (gpt-5.5, xhigh).

## Context

PyPI has no concept of prefix/namespace reservation today. The goal: reserve a prefix
like `litestar-*` so that **new** projects under it can only be created by the owning
organization — like a domain registration covering a subtree. This is
[PEP 752 "Implicit namespaces"](https://peps.python.org/pep-0752/). We build a **POC
branch** that follows PEP 752 as written, with one deliberate divergence: grants may be
held **only by Organizations**, never individual users.

PEP 752 behavior we honor:
- Matching is on the **normalized** name at a **hyphen-component boundary** (`foo`
  covers `foo-bar`, `foo-bar-baz`; NOT `foobar`).
- New-project creation under a reserved prefix **MUST 403** unless the project is owned
  by an org holding an active grant.
- Grants are **open** (anyone may create new matching projects, flagged *unauthorized*)
  or **restricted** (default; only orgs with a grant may create).
- Existing projects are **grandfathered**.
- Namespaces **MUST NOT overlap** (can't reserve both `foo` and `foo-bar`).

## Decisions (locked with user)
1. **Schema:** two tables — `namespaces` (prefix) + `namespace_grants` (org ↔ namespace),
   full PEP 752 multi-org-capable shape.
2. **Authority:** **admin-granted** in the POC (mirrors prohibited-project-names admin).
   No org self-service yet.
3. **Open mode:** included now → the **`authorized` badge** is therefore in scope.
4. **Pre-validation:** also pre-validate in name-entry forms, not just the hard 403 at
   create-time → the gate logic is factored into a reusable service method.

## Data model — `warehouse/organizations/models.py`

### `Namespace` (the reserved prefix)
- `id` UUID PK
- `name: Mapped[str]` — as entered
- `normalized_name` — PEP 503 normalized, **unique**, a DB **generated column**
  (`Computed("normalize_pep426_name(name)")`) so it can never drift from `name`
- `is_open: Mapped[bool_false]` — namespace-level open/restricted flag (PEP 752 "open"
  is a property of the reservation, not per-grant)
- `created: Mapped[datetime_now]`
- inline `CheckConstraint` on `name` using the project-name regex (copy the literal, as
  `ProhibitedProjectName` does — do NOT import `PROJECT_NAME_RE` from packaging;
  `packaging.models` already imports `organizations.models`, so the reverse import is
  circular)
- `grants` relationship (cascade delete)

### `NamespaceGrant` (org's claim on a namespace)
- `id` UUID PK
- `namespace_id` FK `namespaces.id` CASCADE, indexed
- `organization_id` FK `organizations.id` CASCADE, indexed
- `is_owner: Mapped[bool_false]` — True for the reserving org; False for delegated orgs
  (forward-compat; POC creates exactly one owner grant per namespace)
- `created: Mapped[datetime_now]`
- `UniqueConstraint(namespace_id, organization_id)` (mirrors `OrganizationProject`)
- Organization side: `namespace_grants` relationship.

## Gate + reusable check — `warehouse/packaging/services.py`

Leave stateless `check_project_name(name)` UNCHANGED. Add ONE reusable method used by
both the hard gate and the form validators:

`check_namespace(name, *, organization_id) -> None  # raises ProjectNameUnavailableNamespaceError`

Logic:
- find covering namespace (normalized equals OR `LIKE normalized || '-%'`; safe because
  the generated/normalized name can't contain `%`/`_`). None → return.
- grant exists for `organization_id` on it → allow (authorized).
- else `is_open` → allow (unauthorized — badge reflects this).
- else (restricted, no grant) → raise.

Wire it:
- **Hard gate:** call inside `create_project` after `check_project_name`. New error type
  in `warehouse/packaging/interfaces.py` (follow `ProjectNameUnavailableError` base;
  carry `reserved_prefix`, `reserving_organization_name`), mapped to **`HTTPForbidden`
  (403)** per PEP 752 (distinct from the 400/409 of the other name errors).
- **Pre-validation:** call from the new-project-name form validators (OIDC
  pending-publisher forms + manage-org create-project form), passing the form's known
  `organization_id` (None for personal pending publishers).

### Org-context decoupling (P0 fix — load-bearing)
The manage-org create path (`manage/views/organizations.py:866`) calls `create_project`
WITHOUT `organization_id` and attaches ownership AFTER via
`add_organization_project_and_notify` → `add_organization_project`. So the gate would see
`None` and wrongly 403 an org creating under its OWN prefix; and passing `organization_id`
naively double-inserts `OrganizationProject`. **Fix:** add an authz-only parameter to
`create_project`, e.g. `for_organization_id` (used ONLY by `check_namespace`, never the
ownership side-effect). Manage path passes `for_organization_id=self.organization.id`;
OIDC path keeps `organization_id`; upload path passes neither.

### Known/accepted gaps
- **Forklift direct upload** has no org context → a new name under a restricted namespace
  403s even for an owning-org member uploading directly. PEP-OK: org-owned creation goes
  through OIDC / manage-UI. Documented + tested.
- **Admin prohibited-name release** constructs `Project` directly, bypassing the service
  gate. **Intentional admin override** — add a test asserting release is NOT gated.

## `authorized` badge (open mode is in scope)
Compute dynamically (don't store): a project is *authorized* under a covering namespace
iff it's owned (join `OrganizationProject`→`NamespaceGrant`, NOT the viewonly
`Project.organization`) by an org with a grant on that namespace. Render a badge on the
project detail template. Index-API JSON field is a noted stretch.

## Service methods — `warehouse/organizations/{interfaces,services}.py`
`add_namespace(name, *, is_open)` with overlap guard; `add_namespace_grant(...,
is_owner)`; `delete_namespace` / `delete_namespace_grant` (don't delete the last owner
grant without the namespace); `get_namespace`, `get_organization_namespace_grants`,
`find_covering_namespace`.

## Self-service request + approval queue (NEXT PHASE — designed, not yet built)
Org owners cannot currently request a reservation; only admins create them. Add a
request→approval flow **modeled on `OrganizationApplication`** (the user explicitly wants
"a similar approval queue like org apps"):

- **Model** `NamespaceApplication`: `name`/`normalized_name`, requesting `organization_id`,
  requested `is_open`, `submitted_by`, `submitted`, `status`
  (Submitted/Approved/Declined/MoreInfoNeeded), `message`. Mirror
  `OrganizationApplication` + its `OrganizationApplicationStatus`.
- **User-facing** (manage org, e.g. `/manage/organization/{slug}/` namespaces subpage):
  org owners see their reservations + pending requests and a "Request a namespace" form.
  Submitting creates a `NamespaceApplication` (Submitted). Gated by `OrganizationsManage`.
- **Admin queue**: `/admin/namespace_applications/` list (filter by status) + detail +
  approve/decline, mirroring `admin/views/organization_applications.py`. **Approve →
  creates the `Namespace` + owner grant** (reusing `add_namespace`/`add_namespace_grant`).
- **Emails**: request-submitted / approved / declined (mirror org-application emails;
  remember `bin/flushes` when adding email templates).
- **Billing hook**: approval is where a Company-org charge/subscription would attach;
  admin approval is the free/comp path. See Billing below.

## Admin UX backlog (from live testing — partially done)
- [x] Approve crashed (`has_translations=True` missing on approve/decline view_config —
      unit tests mocked the email so they missed it; **fixed**). Lesson: view-predicate
      bugs need functional coverage, not email-mocked unit tests.
- [x] User-detail: Namespace Requests card + summary count row.
- [x] Org-detail: Namespaces card (reserve/release) + Namespace Requests card.
- [x] Release button → **reason + confirmation modal** (admin list + org-detail);
      `delete_namespace` requires + records the reason.
- [x] Namespace-app **detail page** with full insights (like org-application detail).
- [x] Queue: **filter by org type** (Community/Company) + **sortable** columns.
- [x] **Turbo mode** — after approve/decline, advance to the next pending request.
- [x] Generic **application-queue helpers** (`admin/views/_applications.py`:
      `parse_status_filter` + `turbo_redirect`) — the abstraction seed, adoptable by
      org-apps. (Incremental: org-apps not yet ported.)
- [ ] Manage-org request UI: clarify Community-vs-Company + cost implication.
- [ ] **Functional test** through the router for the approve email path (would catch the
      `has_translations` class of bug that unit tests with mocked email miss).

## Phase A (DONE): shared rich application-detail scaffold
- `admin/templates/admin/application_detail_base.html` — a shared 3-column triage
  scaffold (summary + **Actions rail** / main fields / right **context**) with blocks
  any approval flow fills. The real shared component the user asked for.
- Namespace-app detail rebuilt on it richly (org-app parity): Actions rail
  (Approve + Waive-billing/Turbo switches, Decline), full fields (applicant + verified
  emails, org link/type/billable, prefix, mode, message), and right-column context
  (org's namespaces, submitter's other requests, org's projects) — all via existing
  relationships, no view change.
- **Follow-up:** port the existing org-application detail onto the same base for true
  parity (left as a clean, separate step — it's large, central, well-tested).

## Core loose ends (DONE)
- **Both namespace detail pages paginate** covered projects (admin + manage) via shared
  `namespace_covered_projects_query` / `namespace_authorized_project_ids` /
  `namespace_coverage_counts` — scales to `aws-*` with thousands of projects. The old
  inline-dump + `namespace_coverage` list method were removed.
- **Functional test** `tests/functional/admin/test_namespace_applications.py` drives
  approve through the real router (renders the email → exercises `has_translations`);
  catches the bug class email-mocked unit tests miss.
- DataTables JS for the (small) list tables is wired in `warehouse.js` — needs a static
  rebuild (`make build`) to appear. Transfer remains a consent-safe link to the Projects
  tab (POC-acceptable; per-project button is a future enhancement).

## Phase C (DONE): user-facing namespace insight
- Shared `IOrganizationService.namespace_coverage(namespace)` → `(authorized,
  unauthorized)` covered projects. Admin namespace-detail view refactored to use it
  (DRY); manage-org namespaces page now shows, per reserved namespace, the covered
  projects split authorized/unauthorized, with a consent-safe pointer to the **Projects
  tab** to bring owned grandfathered projects into the org (reusing the existing
  org-project transfer flow — no un-consented seizure).

## ARCHITECTURE FORK (user idea, undecided): generic Application/Request framework
User suggested abstracting applications/requests into a reusable thing so org-apps,
namespace-apps, and future approval-queue features share one base (status enum, submit,
admin list/detail/approve/decline/turbo, filters). This is a real refactor that would
RE-IMPLEMENT the namespace-app + org-app queues on a shared core. Decision pending —
several backlog items above (detail page, turbo, filters) would be built on that base if
we go this route, so it gates whether to build them namespace-specifically now.

## Billing-gated activation (DESIGN LOCKED — next phase, not yet built)
**Approval ≠ reservation.** Approval only unlocks the ability to pay; the namespace is
not held/enforcing until billing clears. This is the fix for the PyPI-orgs failure mode
(6500 company orgs approved, ~800 paying — orgs bill in *arrears*; namespaces will NOT).

**Paid UPFRONT, like buying any service: card on file AND a successful charge.** Not
arrears, not card-on-file-without-charge.

Two timelines — initial activation, and lapse of an already-active reservation:
```
INITIAL:  request → approve
   ├─ Community org   → ACTIVE immediately (free)
   ├─ Company + comp  → ACTIVE immediately (admin OOB / is_manual)
   └─ Company normal  → PENDING_BILLING  (holds the name, does NOT enforce 403)
                          ├─ upfront invoice paid → ACTIVE
                          └─ 30 days unpaid       → RELEASED (name freed immediately;
                                                     never activated, so no grace)

LAPSE:    ACTIVE → payment lapses
   ├─ 0–30 days delinquent  → grace: still ACTIVE, dunning/reminder emails
   ├─ 30 days unpaid        → FROZEN: name still HELD but unusable by ANYONE
   │                          (owner loses the benefit; no one else can take it either)
   └─ 90 days unpaid        → RELEASED (name freed; others may create under it)
```
- **Gate enforces only for ACTIVE.** `pending_billing` 403s no one — an unpaid approval
  grants nothing. `frozen` parks the name (blocks everyone, owner included) for the
  30→90-day window so the owner can fix billing and reactivate before it's freed.
- States: `pending_billing` · `active` · `frozen` · (released = row gone).
- **Soft-hold throughout** `pending_billing`/`frozen`: no one else can reserve the prefix.
- **Stripe:** approve(Company) → Checkout for the upfront fee; flip
  `pending_billing → active` on the `invoice.paid` webhook (not on card-on-file alone).
- **Celery beat:** daily scan of `pending_billing` → reminder emails (day 7/14/28) →
  hard release at day 30. Uses existing redbeat/beat.

Build pieces: `status` column + migration; gate change to check `active`; Stripe checkout
on approve + webhook activation; beat task; 3 reminder emails. (Real money flow — confirm
before building.)

## Billing — earlier notes (superseded by the locked design above)
Namespace reservations will carry a cost — roughly **$500–1000/month for Company
orgs** — while **admins can always manually reserve for free** (comp), especially for
**Community orgs** or **Company orgs with out-of-band contracts**.

Implications for the model the POC should stay compatible with:
- The current **admin-granted flow IS the manual/comp path** — it creates reservations
  with no charge. Keep that path permanent (free admin override).
- A future **self-service** flow for Company orgs would attach a Stripe subscription to
  the reservation; non-payment/cancellation would presumably release it.
- Distinguish **manual/comped** reservations from **billed** ones (e.g. an `is_manual`
  flag and/or a nullable subscription link on `Namespace`). Org `orgtype`
  (Community/Company) already exists and gates who would be billed.

Open design questions (decide before building Stripe):
1. Price source — fixed setting, Stripe Price object, or per-namespace?
2. Subscription lifecycle — what happens to the namespace (and its already-published
   projects) on cancellation / non-payment? Hard release, grace period, or freeze?
3. Per-namespace subscription vs a namespace add-on to the existing org subscription?
4. Community orgs — always free, or free up to N namespaces?

## Admin CRUD (admin-granted) — mirror prohibited project names
`warehouse/admin/views/namespaces.py` (list/add/remove; `AdminOrganizationsRead|Write`),
routes in `warehouse/admin/routes.py`, templates under
`admin/templates/admin/namespaces/`, org-detail read-only grant list.

## Implementation order (each step independently testable)
1. **Models + factories + migration** — `Namespace`, `NamespaceGrant`; factories;
   FK/index/unique/CHECK + generated `normalized_name`. `make checkdb`.
2. **Org service** — namespace + grant CRUD, `find_covering_namespace`, overlap guard +
   owner-grant invariant. Test first.
3. **Packaging interface** — `ProjectNameUnavailableNamespaceError`, `check_namespace`,
   `for_organization_id` (keep `verifyClass` green).
4. **Gate** — `check_namespace` + `organization_id`/`for_organization_id` conflict guard
   + 403 mapping; unit-test allow/deny/open.
5. **Manage-org** — pass `for_organization_id` (no duplicate ownership) + form
   pre-validation closure.
6. **OIDC forms/views** — context-aware check closures (account=None, org=id); catch the
   error in `oidc/forms/_core.py`.
7. **Badge** — join-based helper + detail template render test.
8. **Admin CRUD** — views/routes/templates + org-detail list; prohibited-release override
   test.
9. **Gate green** — full `make tests` (100%), `make lint`, `make checkdb`.

## Reuse (don't reinvent)
- `func.normalize_pep426_name` (SQL) / `canonicalize_name` (Python).
- `make_repr`, `db.Model` UUID PK, `datetime_now`/`bool_false` mapped types.
- `OrganizationProject` association shape; `WarehouseFactory` + `OrganizationFactory`
  `_create` side-effect pattern.
- `ProhibitedProjectName` inline `CheckConstraint` + its admin views/routes/templates.
- Hyphen-boundary rule is intentionally stricter than `policies/filters.py`
  `_name_pattern_matches` (plain `startswith`, would match `foobar`).

## Verification
- Per-file (coverage OFF): `make tests T=tests/unit/packaging/test_services.py`,
  `T=tests/unit/organizations/test_models.py`, `T=tests/unit/admin/views/test_namespaces.py`.
- FULL suite for the 100% gate: `make tests` (T= disables coverage).
- `make lint` (ruff + ruff format --check + mypy -p warehouse, mypy_zope).
- `make checkdb` (alembic upgrade + drift check).
- Manual (`make serve`): admin-grant `litestar` to org A (restricted) → unaffiliated user
  new `litestar-plugin` = 403; org A via OIDC/manage = success + authorized badge;
  pre-existing `litestar-legacy` = unaffected. Flip to open → outsider create allowed,
  badge shows *unauthorized*.
