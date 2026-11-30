# Harvey

Harvey is the autonomous business development and client onboarding system for The Nova Tek.

## Project Structure

- backend: Python backend and business logic
- frontend: Web dashboard
- docs: Architecture and system documentation
- scripts: Development and maintenance scripts

## Security

Secrets and environment variables must never be committed to Git.

## Local authentication

Harvey is a single-business application. Its local authentication foundation
uses SQLite-backed sessions and two roles:

- `admin`: manages accounts and sessions, and has all Harvey capabilities.
- `operator`: has normal business-operation capabilities but cannot manage
accounts, sessions, outreach approvals, or irreversible suppression changes.

Passwords are stored as salted `scrypt` hashes. Session bearer tokens are
generated with 256 bits of entropy; only their SHA-256 hashes are stored in
the database. Use HTTPS when serving the API outside a trusted local network.

The first administrator is deliberately created locally, not through an open
HTTP bootstrap endpoint. From the repository root, run:

```powershell
.\backend\.venv\Scripts\python.exe .\backend\scripts\create_admin.py
```

The command prompts for the password so it is not placed in shell history.
Afterward, sign in at `POST /auth/login` and use its bearer token for protected
routes. API documentation is available at `/docs` while the server is running.

### Business-workflow API

All `/api/*` business routes require a bearer token. Operators can create and
work with companies, prospects, research, scoring, opportunities, and outreach
eligibility. Permanent suppression creation and deactivation remain
administrator-only; deactivation uses the authenticated administrator as the
immutable audit actor instead of accepting an arbitrary name from the request.

### Local dashboard

The backend now serves a responsive operator dashboard at `/dashboard/`. It
uses the same local API and bearer session as the rest of Harvey, so it does
not need a separate frontend login or a browser-stored password. The token is
kept only in the current browser session and is removed on logout.

On Windows, double-click `start_harvey.bat` in the project root. It starts the
local backend and opens the dashboard at `http://127.0.0.1:8000/dashboard/`
only after it is ready. Keep the launcher window open while using Harvey; it
shows any startup error instead of hiding it.
Do not open `frontend/index.html` directly in the browser; the dashboard needs
the local Harvey API to sign in.

Select a company from the pipeline to open its workspace. Operators can add
prospects, save research evidence, review service opportunities, update an
evidence-based lead score, and run outreach eligibility checks from there.

The **Overview** is Harvey's command centre: it displays live company,
prospect, verified-contact, and outreach-approval metrics alongside next-best
actions, pipeline health, delivery pulse, and recent companies. The numbers
come from the local SQLite records rather than sample dashboard data.

### Prospect Finder

The **Prospect finder** starts with company-level discovery. An operator
defines the target market, location, size, and Nova Tek service focus; Harvey
then searches public web results through its no-key local provider and stores
the target brief, result source, and summary in a review queue. A company is
added to the pipeline only when the operator chooses **Add to pipeline**. That
import also preserves the public result as low-confidence, unverified research
evidence. Harvey does not guess or scrape personal emails, phone numbers, or
individual contacts through this feature; those must go through a separate,
approved enrichment and verification workflow.

### Prospecting Autopilot

The administrator can save one ideal-customer mission in **Prospect finder**
and turn on Harvey's **Prospecting Autopilot**. While the local Harvey server
is running, it checks the public company-discovery provider at the saved
interval, records the source result, scores only observable target-profile
evidence, and saves its shortlist decision and explanation for review. It can
optionally add only high-scoring companies to Harvey's local pipeline; it does
not create contacts, infer personal details, send email, schedule a meeting,
or make external contact. The recent-run log makes each automated decision
auditable. A paused or incomplete mission never runs in the background.

Harvey Voice turns a clear task into an executable local mission rather than
only suggesting steps. For example, a request to find United States real-estate
businesses that need a website saves the target profile, starts one discovery
cycle, scores the returned company evidence, and opens the Prospect Finder
workspace with the recorded outcome. It never represents a prospecting result
as a sent email or closed deal. Reliable recurring discovery requires a
validated business-data source: free public search endpoints may block
automation or return irrelevant results, so Harvey rejects unsupported matches
instead of adding them to the pipeline.

### Voice Command Center

The **Voice command** page supports a free, local AI mode powered by Ollama
and the speed-optimised `qwen2.5:3b` model. A deeper `qwen3.5:4b` alternative
remains available when response speed is less important. It needs no API key,
account, or usage billing: conversation content stays on the same computer as
Harvey. English is Harvey's default language; typed messages can be answered
in another clear language. Local replies stream into the dashboard as they are
generated, rather than waiting for the whole reply. The browser asks
for microphone permission only after the user starts listening; typed chat is
always available as a fallback.

On a Windows PC, install Ollama and pull the selected local model before
starting Harvey:

```powershell
ollama pull qwen2.5:3b
```

The dashboard detects the local runtime and model automatically. It uses a
strict action contract: the local assistant can open a Harvey workspace or add
an explicitly named company, but it cannot send email, create calendar events,
or make external contact. A paid cloud Realtime provider remains optional for
users who deliberately configure their own API key; the key is kept only in
Windows Credential Manager.

Voice commands never bypass Harvey's external-action safeguards: requests to
send email or schedule a meeting open the relevant approval workspace instead
of sending a message or creating an event.

### Client onboarding

The dedicated **Onboarding** page opens a delivery engagement for an existing
company, assigns its creator as owner, and tracks accountable tasks through
`todo`, `in progress`, `blocked`, and `completed` states. It is internal to The
Nova Tek and does not introduce tenants, client logins, or automated outbound
communication.

### Outreach approval

The dedicated **Outreach** page is a draft-and-review control, not an email
sending feature. Operators can save a draft and submit it only when its
recipient email is present, marked `verified`, associated with an active
company, and clear of active suppressions. Administrators approve or reject
the submitted draft, with an append-only decision history. Approval means only
that the internal draft passed review; Harvey does not send email, connect to
an inbox, or create an external campaign.

Contact verification can be recorded from a prospect's review panel. Marking a
contact `verified` is a team assertion and should follow a real check of the
contact channel.

### Integrations

Administrators can configure a **cPanel IMAP + SMTP** mailbox from the
Integrations page. Harvey verifies both inbox and sending access before marking
the connection ready. Its password is saved only in the operating system's
credential vault via `keyring`; SQLite, source files, logs, and API responses
never contain the password. SMTP delivery is available only for a single
approved draft at a time and repeats verification and suppression checks at
the point of delivery.

The Google Calendar account connected to Harvey's assistant can be recorded
for availability and Google Meet planning. Calendar actions that create or
invite attendees remain deliberate scheduling actions, separate from email
approval and delivery.
