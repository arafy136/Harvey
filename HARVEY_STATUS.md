# Harvey project status

Snapshot: 2026-11-30. Harvey is a single-business, locally run application for The Nova Tek. The intended direction is an autonomous business operating system, not just a CRM.

## Available foundations

- Local authentication, administrator/operator roles, SQLite sessions and centralized permissions.
- A dashboard with Mission Control, Lead Engine, Voice, Prospect Finder, Pipeline, Outreach, Integrations and Onboarding workspaces.
- A Windows desktop window and launcher that start and stop a local Harvey backend; the browser launcher remains available. Closing the desktop window stops its backend and background work.
- System Control can propose a folder listing within Documents, opening a public website, or launching Notepad or Calculator, require an administrator's per-action decision, and record the result and immutable action events. Requests expire and can run only once; folder listings return names only. A few explicit local voice or typed commands prepare those same approval requests.
- An opt-in Chrome page-capture helper is included. Once installed and registered, it can share a user-selected public page title, sanitized URL, and selected text locally into Lead Engine. This is manual capture, not automated browsing or a connected lead provider.
- Nova Tek glass-styled interface with collapsible navigation.
- Mission records, a predefined worker plan, business context and execution receipts. Missions show an explicit blocker when a validated discovery source is unavailable.
- Manual warm lead signal capture, public website audits, lead scoring evidence and a contact verification queue.
- cPanel mailbox configuration and delivery of an individually approved draft, with verification and suppression checks. Configuration stores credentials in the local operating-system credential vault.
- A local voice interface and optional cloud voice configuration. Actual quality and performance depend on the selected provider and computer.
- The local voice model can request bounded read-only tools for business totals, company searches, and recent missions. Tool results come from Harvey's local database, not internet discovery. This tool-loop approach was informed by [JARVIS](https://github.com/ankitjha67/JARVIS); it is an independent implementation, not a bundled JARVIS installation. These tools do not provide desktop control or send messages.

## Not yet complete

- The Mission Control workers are a planning and tracking foundation; they are not yet an end-to-end autonomous execution system.
- Automatic discovery from Upwork, Freelancer, Reddit, LinkedIn and Threads has not been verified or connected. Source setup saves application configuration, but does not implement a complete OAuth flow or working discovery adapter.
- The previous public search autopilot was paused after irrelevant results. Do not treat it as a validated live lead provider.
- Contact discovery and independent verification, automated research, personalized outreach, inbound reply management and follow-up require further implementation.
- A Google Calendar connection marker is not an integrated scheduling or Google Meet workflow.
- General desktop/browser/file control and arbitrary command execution have not been implemented. System Control supports only scoped folder listings, opening a public URL, and launching two specified Windows apps. The Chrome helper is a limited manual page-capture foundation and needs separate installation and verification.
- JARVIS itself has not been installed, connected, or runtime-verified as part of Harvey. Its README states MIT, but the repository does not currently include a separate LICENSE file; verify attribution and licensing before copying source code or assets.
- A Meta developer app was created for Threads, but Threads access and lead-discovery permissions are not verified; permitted uses must be confirmed with Meta.

## Local data and secrets

The application database, database backups, environment files, local Python environment, API secrets and operating-system credential vault are intentionally not stored in this repository. A fresh checkout requires local configuration and its own administrator setup. This repository is not a backup of live leads, sessions, accounts or integrations.

See README.md for local startup and the implementation files and tests for the current behavior. Some older README descriptions may lag behind the actual implementation; check the code and this status note before relying on a capability.
