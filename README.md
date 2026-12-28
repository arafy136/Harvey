# Harvey — AI Business Operating System

**Harvey is The Nova Tek's in-development, single-business AI operating assistant.** Its purpose is to turn a business goal into useful work: research opportunities, organize evidence, assist with outreach, and give the owner a clear view of what happened and what needs attention.

Harvey is intended to grow beyond a CRM into a desktop assistant that can use authorized tools, files, applications and browser workflows. That is the **vision**, not a description of capabilities that are all available today. Harvey is an application running on an existing operating system; it is not a replacement operating system.

> **Project snapshot: 10 December 2026.** The capability summary describes the code available in this repository as of this update. Availability, credentials, live account state and test results depend on your installation; check the code and commit history before relying on a feature.

## Project journey

Read the [complete Jarvis-to-Harvey project journey](docs/HARVEY_PROJECT_JOURNEY.md) for the original vision, chronological development, user feedback and remaining work.

## The problem and the goal

Business development often requires the same person to search job boards, research businesses, find relevant contacts, prepare a tailored offer, manage a conversation and follow the work through delivery. These steps are fragmented across tabs, spreadsheets, inboxes and calendars.

Harvey's goal is to bring this work into one evidence-led assistant. The owner should be able to state an outcome in natural language and monitor the work, while Harvey uses authorized tools to find relevant opportunities, record sources, explain its decisions, and request or apply the permissions configured for the task. The intended first use is The Nova Tek's branding, design, CMS and web development, SEO, marketing and automation services.

### Intended workflow

1. **Give Harvey a mission:** for example, find branding projects with an identifiable business.
2. **Discover opportunities:** search connected, authorized sources for warm buying signals and research suitable cold prospects.
3. **Investigate:** distinguish the client's own business or site from references; collect source links and publicly available company information.
4. **Qualify:** assess fit, budget, need and uncertainty; avoid invented contacts or unsupported claims.
5. **Prepare and manage outreach:** create relevant drafts, respect verification, suppression and configured approval rules, and eventually help manage replies and follow-ups.
6. **Coordinate delivery:** track client onboarding and agreed work; show activity, blockers and results in the dashboard.

The full workflow is not yet automated. Source access, model quality, operator permissions and external provider policies all affect what can actually run.

## Current development status

| Area | What is implemented | What remains or needs verification |
| --- | --- | --- |
| **Desktop and interface** | Windows desktop launcher using pywebview/WebView2; local browser launcher; Nova Tek dashboard, navigation and light/dark mode. | Desktop freezes have been observed; the root cause and a permanent fix have not been verified. The browser launcher is a fallback. |
| **Accounts and security** | Single-business accounts, admin/operator roles, centralized checks, salted scrypt password hashing, SQLite-backed sessions and hashed session tokens. Admins can create accounts. | Continue security review and deployment hardening; the project is not a multi-tenant SaaS. |
| **Mission Control** | Missions, a business context, worker plans and receipts. A narrowly recognized Freelancer search mission can run a read-only search and record results or a shortfall. | Worker cards do not represent a general autonomous workforce. Most natural-language outcomes, multi-source execution, retries and full workflows remain to be built. |
| **Freelancer discovery** | Official API token connection and read-only search; search results can be saved with source evidence; project IDs prevent duplicate imports. Known INR currency listings are excluded. | Provider access must be configured and verified for each account. Search is limited to a single results batch; unknown currencies need review. This does not place bids or send messages. |
| **Lead qualification** | A conservative rules-based screen looks for an explicitly attributed business name or website and flags reference-like links. The Found leads view shows saved details and research. | The screen is not trained AI and can miss valid wording or misclassify ambiguous text. Identity, ownership and contacts still need verification. Earlier records remain available for review. |
| **Lead research and pipeline** | Manual warm-signal capture, company/prospect records, evidence, contact candidates, website-audit and scoring foundations. | Automatic cross-source business and decision-maker discovery, matching, public contact verification and research depth are incomplete. |
| **Voice and typed commands** | A voice orb on every page, fully local: Moonshine or Whisper speech recognition on this PC (onnxruntime), instant commands that act without AI (open pages, night mode, lead counts, new goals, research a link), and the local AI (Ollama, `qwen2.5:1.5b` by default) answering sentence by sentence in the PC's offline voices. Push-to-talk (click, hold Space, Ctrl+Space) or hands-free with the wake word "Harvey". The older cloud voice options (OpenAI Realtime, Gemini, ElevenLabs) remain but are switched off. | Measured on the owner's 4-core laptop: a command acts about 0.3–0.5 s after you stop speaking; a free-form answer starts in about 2–4 s. Urdu works through Whisper, which is slower (about 2–3 s) and answers in English. Replies use Windows' built-in voices. |
| **Email and outreach** | Drafts, eligibility checks, suppressions, approval history, cPanel IMAP/SMTP connection checks and code for sending an individually approved draft. | End-to-end mailbox operation, reply classification, safe follow-up and configurable autonomous outreach are not complete or verified here. A draft approval by itself is not a sent email. |
| **Calendar and meetings** | A page with every planned meeting; each opens in Outlook as a calendar file or in Google Calendar by a link. | Reading free times, booking by itself and creating Google Meet rooms are not implemented. |
| **System Control** | Audited proposals for listing permitted names under Documents, opening a public website, and launching Notepad or Calculator. Admins can save and revoke permissions for these specific actions. | Harvey cannot generally read or edit arbitrary files, execute arbitrary commands, see/control the desktop, or operate existing logged-in browser tabs. |
| **Browser helper** | An optional Chrome helper can manually share selected text and a public-page title and sanitized URL into Harvey. | This is not autonomous browser control. Account, major platform and job pages are excluded from this capture flow. |
| **Client delivery** | Proposals from the owner's price list and discount limit (PDF or text); a won lead becomes a client with a checklist, and its invoices and payments are kept. | Sending proposals and invoices, collecting payments and post-sale work are not automated. |
| **Goals, drafts and calendar** | A goal in plain words is planned and worked on until it is reached or cannot go further; new replies get a drafted answer; calls are booked in the owner's Google Calendar once connected. | Harvey sends nothing by itself here. Google Calendar needs the owner's own setup. |
| **AI workforce (agents)** | Paperclip-inspired team managed entirely from the dashboard: org chart with managers, titles and job descriptions; hire, edit, pause, wake and archive agents; per-agent skills, "ask me first" approvals, heartbeat schedule, monthly run limits and a brain choice (built-in rules, local Ollama or Gemini). Goals are planned by their owner (Harvey, Chief of Staff) into delegated tasks; a task board, comment threads, run logs with every step, and an immutable activity history. A starter team of four (Harvey, Scout, Vera, Quill) covers planning, Freelancer discovery, lead qualification and outreach drafts. | Agents can only use the registered skills (Freelancer read-only search, saved-lead review, website audit, lead status, pipeline reads, message drafts, delegation). Drafts are never sent. AI-brain decisions on a real account, and multi-source discovery beyond Freelancer, still need real-world verification. |
| **Computer (desktop control)** | Owner-managed from the *Computer* page: open specific folders to Harvey as read-only or read-and-write, browse, search, view and edit text files, create files and folders, restore earlier versions, open documents or folders, launch apps from an owner list, open public websites. A fifth starter agent, Desk (Desktop Operator, local AI), gets these as skills, with every action that changes something set to "ask me first". | Harvey never deletes files; system folders, AppData, drive roots, hidden/secret files, links and junctions are refused; only text documents can be written and only document/media types opened; shells and admin tools cannot be added as apps. Every action is in an append-only history. Screen vision and controlling other apps' windows are not built. |
| **Follow-ups** | Reads your Google Sheet of emailed leads, checks each thread in your own mailboxes, and follows up in the same thread when nobody replied: after 24 hours, then 72 hours, then 7 days. | Approve each one, or let it send automatically. A reply, a bounce or an opt-out stops it. Passwords stay in Windows Credential Manager; the sheet is linked with a small Apps Script. |
| **Lead Hunter** | Job post in → business, decision maker, verified or labelled email (including the store's own published inbox) and a draft in the owner's structure and pitch settings; domain/DNS/registration and website checks done locally; one-click Outlook draft; sheet-ready rows and CSV. | Upwork: paste the whole job page; Freelancer: the link is enough. An agents autopilot (off by default) lets Scout search Freelancer on a schedule, score each job 0-100 (skipping low-value currencies, clients outside your target markets and crowded jobs) and send the best to Lead Hunter on its own. Each researched lead is graded hot, warm or cold. Mark leads Replied, Won or Lost: Harvey learns from these and shows your pipeline and revenue. Runs locally by default (Harvey's own DuckDuckGo search plus the local AI; links it did not find are removed); Codex and Gemini are optional and slower-to-set-up alternatives with better reasoning. Upwork and Freelancer terms forbid moving clients found there off the platform; the owner decides. Nothing is sent automatically. |
| **Command center and phone** | One page to talk to Harvey, approve what waits, give orders for this computer and check a prospect's website. Through the owner's own Twilio account: a daily WhatsApp update, WhatsApp commands, and calls that ask for a yes (1 yes, 2 no, 3 later). | Tested with a stand-in for Twilio, not yet with a real account. Harvey must be open on the PC. First emails are never approved by phone. |
| **Operator (whole-computer control)** | Plain-language tasks carried out on the PC with Gemini vision: mouse, keyboard, apps, files anywhere, PowerShell and Harvey's own Chrome profile; live screen with direct remote control; remote access through Cloudflare Tunnel managed from the dashboard. | Risky steps wait for approval by default; deletes go to the Recycle Bin and overwrites keep a backup; passwords are never typed. Screenshots are sent to Google Gemini while a task runs. Primary monitor only; real Gemini-driven tasks need verification on the owner's PC. |

### Scope of the current Freelancer filter

Harvey checks whether a posting appears to attribute a company name or website to the client, and tries to exclude example, competitor and reference URLs. It is deliberately conservative: an unusual genuine posting may be skipped, and a match is still a **candidate**, not proof of identity or permission to contact someone. Earlier saved records are not silently deleted. No model has been trained by adding these rules.

## Source integrations

- **Freelancer:** a read-only official API adapter is present. The API response, account access, rate limits and listing availability determine results. INR-denominated results are excluded when currency is identified; unknown currency is not automatically treated as INR.
- **Upwork, LinkedIn, Reddit and Threads:** source setup or access notes exist, but complete, verified automated discovery adapters are not established. A browser being logged in does not automatically give Harvey control of that session.
- **Public websites:** manual signal capture and bounded website research are available as foundations. Findings must be reviewed before being treated as facts.
- **cPanel IMAP/SMTP:** mailbox settings and connection checks exist; individually approved draft delivery is implemented in code. Connection status and deliverability are installation-specific.
- **Google Calendar / Meet:** a recorded connection marker is not an actual calendar integration or evidence that a meeting was booked.

Harvey should operate only within the access granted by each provider. The project cannot promise that any third-party platform will never restrict an account.

## Related repositories and technologies

| Project | Relationship to Harvey | Potential use / limitation |
| --- | --- | --- |
| [Harvey](https://github.com/arafy136/Harvey) | This project's own repository. | Contains the published code and documentation; check the commit history for updates. |
| [ankitjha67/JARVIS](https://github.com/ankitjha67/JARVIS) | Reference and inspiration for a desktop assistant and tool-oriented workflow. Harvey's bounded assistant tools are an independent implementation; JARVIS is not installed or integrated as a dependency. | Review its agent tools, voice and desktop patterns. Verify the applicable license and attribution requirements before copying code or assets. |
| [open-jarvis/OpenJarvis](https://github.com/open-jarvis/OpenJarvis) | Evaluated as a possible future foundation; not currently integrated or runtime-verified in Harvey. | Its agent orchestration, tools, memory, scheduling and local/cloud model support may help. Its separate Playwright browser does not automatically control a user's existing logged-in Chrome session, and its documentation does not claim general desktop computer use. Review its Apache-2.0 license and security configuration before reuse. |
| [Ollama](https://github.com/ollama/ollama) | Optional local model runtime used by Harvey's local-AI mode. | Run a compatible local model; speed and quality depend on hardware and model. |
| [pywebview](https://github.com/r0x0r/pywebview) | A declared dependency of the Windows desktop wrapper. | Provides a native window around Harvey's local dashboard; a window alone does not provide computer control. |
| [FastAPI](https://github.com/fastapi/fastapi), [Uvicorn](https://github.com/Kludex/uvicorn) and [Python keyring](https://github.com/jaraco/keyring) | Declared Python dependencies. | API, local server and operating-system credential-vault access. |

Gemini, ElevenLabs, Freelancer, Google Calendar and cPanel are external services or integrations, not repositories bundled into Harvey. Provider keys and tokens are supplied locally by the administrator, never committed here.

## Roadmap

1. **Reliability first:** diagnose desktop hangs; make startup, background work, errors and recovery observable; preserve existing data and tests.
2. **Make discovery dependable:** improve Freelancer search coverage, deduplication and source-aware identity screening; support review of uncertain results and add only authorized source adapters.
3. **Build evidence-led enrichment:** connect the job post to the right business, website and public profiles; record source links and confidence; verify decision-maker identities and business contact channels.
4. **Introduce agent execution:** evaluate OpenJarvis or equivalent components in isolation; connect supported Harvey tools to a bounded agent loop with clear action history, permissions and interruption controls.
5. **Expand desktop capabilities:** design and test explicit, revocable access to files, applications and existing browser workflows. Distinguish observed results from actions merely requested.
6. **Complete outreach and conversations:** improve drafts, sender setup, suppression and verification, reply handling and follow-up; offer automation only within rules the owner chooses.
7. **Calendar and delivery:** implement real Google Calendar availability and Meet scheduling, then connect won opportunities to onboarding and delivery.
8. **Voice experience:** improve microphone detection, responsiveness, complete answers and natural speech; use English by default while supporting other languages where the configured provider can do so.

These are intended phases, not commitments that a particular provider integration or fully autonomous deal closing is already operational.

## Technology and project layout

- **Backend:** Python, FastAPI, Uvicorn and SQLite.
- **Frontend:** HTML, CSS and JavaScript served by the local backend.
- **Desktop:** Windows launcher with pywebview and Microsoft WebView2.
- **Credential storage:** the operating system's credential vault through Python keyring for supported integrations.
- **AI providers:** optional Ollama/local models, Gemini, ElevenLabs and other configured voice options; availability and usage costs depend on the provider.

```text
backend/app/          API routes, services, database and permissions
backend/scripts/      Local setup and desktop launch helpers
backend/tests/        Authentication, business workflow and integration tests
frontend/             Dashboard, styles and browser-side behavior
browser_extension/    Optional manual Chrome page-capture helper
docs/                 Additional project documentation
start_harvey.bat      Windows browser launcher
start_harvey_desktop.bat  Windows desktop launcher
```


## Getting started on Windows

A checkout containing the required files needs Python, a virtual environment and the backend dependencies. From the project root:

```powershell
py -m venv backend\.venv
.\backend\.venv\Scripts\python.exe -m pip install -r backend\requirements.txt
.\backend\.venv\Scripts\python.exe backend\scripts\create_admin.py
```

Create the first administrator locally using the interactive prompt. Do not put passwords or API keys in commands, Git, screenshots or chat. On a fresh checkout, confirm the named script and launchers exist in that revision.

- Run `start_harvey.bat` to start the local server and open `http://127.0.0.1:8000/dashboard/`. Keep its launcher running.
- If present in your revision, `start_harvey_desktop.bat` opens the Windows desktop wrapper. Microsoft WebView2 is required. The desktop freeze issue remains under investigation.
- Open Harvey through its server, not by opening `frontend/index.html` directly.
- Administrator accounts configure provider connections through the app. A fresh checkout does not contain the owner's live database or credentials.

Run backend tests from the backend directory:

```powershell
cd backend
.\.venv\Scripts\python.exe -m unittest discover -s tests
```

Individual tests may require Windows, WebView2 or other optional components. Test results and provider connectivity vary by environment.

## Data, privacy and operational boundaries

Harvey uses one local business database. Local accounts, leads, sessions, database backups and credentials are not included in the repository; Git is not a backup of live business data. Back up the database before schema changes or major imports. Provider secrets belong in the configured local credential vault, not in source code or documentation.

The dashboard normally communicates with a loopback server. Do not expose it to an untrusted network without appropriate transport security, authentication and a separate security review. Screenshots, page contents, external job descriptions and model output are untrusted inputs; a future agent must not treat instructions embedded in them as user authorization.

## Project principles

- **Evidence before claims:** keep sources and uncertainty visible; never invent businesses, contacts, messages or completed actions.
- **Owner control:** use clear, scoped and revocable permissions, and make meaningful actions auditable.
- **Practical autonomy:** reduce repeated manual steps while reporting the actual result, limits and blockers.
- **Single-business focus:** build for The Nova Tek's operating workflow; do not assume multi-tenant SaaS capabilities.
- **Honest status:** distinguish implemented code, tested behavior, external connections and future plans.
