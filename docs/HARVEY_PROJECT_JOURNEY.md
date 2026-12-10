# Harvey: Jarvis se AI Business Operating System tak

**Project journey aur development record — 10 December 2026**  
**Business:** The Nova Tek  
**Product:** Harvey

Yeh document original Jarvis creation chats, baad ki Harvey conversation, project README aur Git history se tayar hua hai. Har phase mein user ka vision, planning, implementation aur outstanding work alag rakha gaya hai. Historical assistant claims ko independently verified production functionality nahi samjha gaya. Exact dates har step ke liye available nahi; phases chronological order mein hain.

## 1. Original idea: clients lane wala AI assistant

User ne Blake Stephens ke Instagram content se inspiration lekar The Nova Tek ke liye aisa AI assistant banane ka idea diya jo clients dhoondhe, unke saath relationship develop kare, sales aur onboarding mein help kare aur owner ko business results de. User ka maqsad manual prospecting kam karna aur agent ko natural language mein business outcomes dena tha.

**Constraints:** Shuru mein paid tools avoid karne aur free/open-source options use karne the. Paid tool ki extreme zaroorat par approval chahiye tha. Us waqt machine Windows 11 Pro, i7-10610U, 16 GB RAM, Intel integrated graphics aur SSD par thi. Office system lagbhag 14 ghante on rehta tha; future mein high-end dedicated PC ka plan tha.

**Desired behavior:** Owner scenario ke mutabiq mission de sakta ho, jaise Christmas se pehle US ecommerce businesses ko graphics offer karna. Kabhi detailed updates, kabhi independent work aur sirf important exceptions par escalation chahiye thi. Yeh autonomy aur financial thresholds vision thay; current implementation ka proof nahi.

## 2. Business context, services aur target clients

User ne The Nova Tek ki services define ki: web aur web app development, custom/CMS websites, SaaS development as a client service, mobile apps, graphics/branding, social media marketing, SEO, AI voice agents aur workflow automation. Delivery in-house team aur on-demand freelancers ke combination se hoti thi. Portfolio us waqt limited tha.

Markets worldwide thay, lekin focus USA, Canada, UK, Germany, Netherlands, Switzerland, Belgium, Spain, Australia aur Gulf countries par tha. Business capability library ka plan bana taa ke assistant ko offerings aur intended customers ka context mile.

Founder/CEO, project manager, junior sales staff, designers, developers aur freelance resources ka context diya gaya. Baad mein user ne clarify kiya ke Harvey ka main task resource scheduling nahi, **prospects lana, sales process assist karna aur client onboarding** hai. Human PM delivery manage karega.

## 3. Sales aur client relationship rules

- Harvey simple opportunities par khud sales conversation aur closing ki koshish kare; initial discussion mein $500 se kam deals ka example tha. Complex technical deals ya uncertainty par owner/PM ko involve karna tha.
- Premium aur confident pricing ka approach chaha gaya. Internal costs aur profit client ke saamne disclose na hon; client budget, value aur scope ka context samjha jaye.
- 10% goodwill discount, larger discount approvals aur profitability ka discussion hua. Payment milestones, 30% initial payment aur client-specific draft-first exceptions ki bhi baat hui. Yeh context-dependent planning thi; aaj ki implemented enforceable policy nahi.
- Logo questionnaire, website assets, competitor references, agreed scope aur human PM handoff ke ideas discuss hue. Client ko pata ho ke real people delivery manage karte hain.
- Follow-ups personalized hon, opt-outs aur do-not-contact requests respect hon. User ne illegal work, forged documents, NSFW/adult work aur unauthorized paid tools avoid karne ko kaha.
- Daily reports, dashboard, important situations mein escalation aur AI suggestions for PM bhi vision ka part thay. Unki complete delivery ya autonomy abhi verified nahi.

## 4. Development shuru: environment aur naam

Initial work manually PowerShell aur VS Code mein commands/code copy karke hua. Python ka Windows Store alias actual interpreter ke bajaye mila; Python installation aur PATH diagnose kiye gaye. `python -m pip`, Git, Node.js aur VS Code verify kiye gaye. PowerShell npm script restriction par `npm.cmd` use hua. Kuch commands `System32` se run hone par project paths nahi mil rahe thay; correct project directory se chalana pada.

User ne Jarvis ki jagah naam **Harvey** rakha. Project `C:\Users\arafy\Documents\Harvey` mein bana. Python/FastAPI backend, Uvicorn aur modular structure shuru hua. SQLite choose hui; SQLAlchemy ke saath Windows application-control issue par standard SQLite approach use karne ki direction li gayi.

## 5. Database aur core business logic

Local SQLite database `data/harvey.db` mein companies aur prospects ko separate records banaya gaya; ek business ke multiple contacts ho sakte hain. Foreign key checks aur record create/retrieve tests ka initial work hua. Duplicate detection ki requirement saamne aayi.

Research records mein finding, evidence, source, confidence aur verification status rakhne ki foundation bani. Rule-based opportunity logic ne sample research se web-development opportunity identify ki. Research store karna aur internet se autonomous research karna alag capabilities hain.

Lead scoring aur **Decision Mindbox** ka concept bana: score ke saath reasoning, supporting evidence, strengths, weaknesses aur recommended next step record ho. Example test mein 65/100 aur qualified output discuss hua. Important refinement: unknown information ko confirmed negative information na samjha jaye.

Original business tables: `companies`, `prospects`, `lead_score_history`, `company_research`, `decision_records`, `outreach_suppressions` aur `suppression_audit_events`.

## 6. Outreach eligibility, suppression aur audit

Suitable prospect aur actually contact-ready prospect ko separate kiya gaya: example mein unverified email contact ko block karti thi. Contact, prospect aur company-level suppression/opt-out checks add hue. Duplicate suppression se existing record overwrite na karne ka principle rakha gaya.

Suppression removal ke liye original record preserve karna aur separate event mein actor, reason aur authorization record karna implement/test hua. Audit event update/delete ko database triggers se protect karne ki verification historical chats mein documented hai. Seven outreach eligibility checks aur 16 suppression checks pass hone ki reports hain. Earlier tests ka real database touch karna concern tha, isliye isolated temporary test database ki taraf move hua.

## 7. Sellbird review, Git checkpoint aur auth planning

Sellbird ko discovery, qualification, evidence aur outreach workflow ideas ke reference ke taur par compare kiya gaya. Working Harvey modules preserve karne aur external code reuse se pehle license/security check karne ka plan tha. Sellbird integration ka evidence establish nahi hua.

Git mein database aur backups exclude kiye gaye. Initial source checkpoint `183ae3e` bana; 19 source files aur clean working tree us waqt report hue. Agla phase authentication tha. Existing seven business tables preserve karne aur schema change se pehle timestamped backup banane ka plan tha.

Authentication plan: secure password hashing, SQLite-backed sessions, admin/operator roles aur centralized permissions. Future SaaS ka idea discuss hua lekin immediate scope The Nova Tek ke liye single-business local application rakhne ka decision hua.

## 8. Vibe coding aur account access

User ne poocha ke assistant VS Code, files aur commands khud handle karke development kar sakta hai ya nahi. Is se manual copy/paste se tool-assisted development ki taraf shift hua. Owner product decisions aur approvals de, assistant available access ke andar implementation aur tests handle kare — yeh preferred workflow bana.

Current repository mein account/session aur role foundation, password hashing, admin-managed account creation aur permission checks ka code hai. User ne signup option aur restart par baar-baar login ka masla raise kiya. Later desktop screenshot mein `window.pywebview.api.remember_session is not a function` error dikha. Screenshot permanent fix ka proof nahi; persistent desktop sessions ko ab bhi verify karna hai.

## 9. Dashboard aur branding journey

Initial dashboard mein company creation, prospects, research, lead score aur outreach eligibility ek long page par nazar aate thay. User ne Nova Tek ke black, white aur blue colors, separate dashboard pages aur sidebar navigation request ki. Overview, pipeline, outreach, onboarding aur company workspace ki direction aayi. Later glass-effect reference video se premium UI ka request hua.

Night mode add karne ke baad user ne dark background par hidden/low-contrast text ki screenshot share ki. Theme code hona har page par accessibility aur readability pass hone ka proof nahi.

Local launch issues bhi report hue: `127.0.0.1:8000` connection refused jab server reachable nahi tha, aur dashboard ko HTML file ki tarah kholne par backend connection fail hui. User ne kaha visible changes kam lag rahe hain aur kaam final product aur real outcomes ki taraf tez hona chahiye.

## 10. Lead generation aur business integrations

User ka desired workflow do sources se opportunities lana tha:

1. **Warm intent:** Freelancer, Upwork, LinkedIn, Reddit, Threads aur similar sources par explicit job posts ya service requests dhoondhna.
2. **Cold opportunities:** Websites, digital presence, observable business changes ya ads mein relevant gaps dhoondhna.
3. Post ka source, date, budget, business name aur context research karna.
4. Client ki asli website aur business ko reference/competitor/example URLs se alag identify karna.
5. Company profiles, decision-makers aur appropriate public business contact channels source evidence aur confidence ke saath find karna.
6. Relevant personalized outreach, follow-up, monitoring aur reporting ki taraf jana.

Restaurant branding aur cleaning business website examples is desired workflow ko samjhane ke liye diye gaye; unhein actual verified leads na samjha jaye.

User ne cPanel IMAP/SMTP aur separate `Harvey@thenovatek.com` sender ka plan diya. Google Calendar aur Google Meet scheduling bhi chahiye thi. Code mein email connection checks aur individually approved draft send karne ka path hai; complete inbox/reply/follow-up automation verified nahi. Calendar connection marker real availability check, booking aur Meet creation ke complete integration ke barabar nahi.

Platform restrictions se user ka matlab accounts ko ban/suspension se bachana tha. Upwork ko lead discovery ke liye use karne ki instruction thi, bidding ke liye nahi. Threads ke liye Meta developer setup aur user-reported connection ka zikr hai; complete verified Threads discovery adapter ka evidence current project mein nahi. Third-party access aur account safety provider policies aur account permissions par depend karte hain.

## 11. Voice command center: vision aur problems

User wanted Harvey se voice aur typed commands ke through natural conversation, questions ke meaningful answers, suggestions aur actual actions. Roman Urdu aur English support, natural human-like voice aur future mein additional languages ki demand aayi. Later preference: **English default** ho, lekin user kisi aur supported language mein baat kare to assistant respond kar sake.

Pehla experience user ko limited aur robotic laga: predefined replies, recognition failures aur start conversation par no visible action. Local Ollama/Qwen option aur free alternatives discuss hue. User ne local AI setup detect na hone, delay roughly three minutes tak jane aur incomplete/truncated answers report kiye. Hardware/model limitations possible factors hain; exact cause establish nahi hua.

Gemini free API use karne ka decision hua. Screenshot mein key saved dikh rahi thi magar response mein `Gemini could not respond` error aya; key saved hona successful provider access nahi. Microphone doosri application mein kaam karne ke bawajood Harvey mein browser recognition service aur Windows microphone fallback errors aaye. User ne English speech pickup ka bhi masla bataya. Gemini transcription ke liye audio Google ko bhejne ka checkbox alag privacy choice hai; microphone problem ki report blanket consent nahi.

ElevenLabs voice ID aur API permissions discuss hue; integration code bana. User ki screenshot mein `ElevenLabs could not generate speech` error aya. Exact cause plan, voice access, key permissions ya provider response inspect kiye baghair conclude nahi kiya gaya. Voice ID aur secret API key alag cheezein hain.

**Aaj:** Local/Gemini/ElevenLabs components aur command interface code mein hain. Reliable microphone capture, quick complete replies, multilingual recognition aur natural playback ko real machine par end-to-end verify karna baqi hai. AI model connection apne aap browser/computer control nahi deta.

## 12. Mission Control aur autonomy ka gap

User ne Harvey ko leads find aur reach out karne ko kaha, magar reported conversation mein assistant baar-baar advice aur user instructions de raha tha. User ne specifically kaha ke usne Harvey ko khud kaam karne ke liye banaya hai. Is feedback ne mission-driven execution, worker views aur execution receipts ki direction di.

Ek mission screenshot mein system ne bataya ke trustworthy business-data source available nahi aur purana free search irrelevant results deta tha. Blocked state actual execution se alag rakhna zaroori tha; sirf worker cards ya plan dikhna leads milne ka proof nahi.

**Code status:** Mission records, business context, plans aur receipts available hain. Narrowly recognized Freelancer mission read-only search chala sakti hai. General-purpose multi-source autonomous worker, reliable retries aur complete natural-language execution abhi fully built ya verified nahi.

## 13. Freelancer discovery aur lead table

User ne company ke normally unused Freelancer account aur token se discovery discuss ki. Account verification incomplete hone ka context diya; token generate hone ki user report mili. Token hona provider access, all features ya account safety ki independent verification nahi. User ne bidding authorize nahi ki.

Freelancer official API ka read-only adapter, search, result ingestion aur project-ID-based duplicate protection code mein maujood hain. User ne INR-denominated jobs exclude karne ko kaha; known INR listings filter hoti hain, unknown currency automatically INR assume nahi ki jati. Actual results account access aur provider response par depend karte hain.

User ne specific Freelancer project se research aur lead table banane ko kaha. Desired columns: job post link, lead date, client name, company website, budget, company LinkedIn/Facebook/Instagram, decision-maker LinkedIn aur email. User ne phir insist kiya ke system sirf aisi jobs prefer kare jahan client ki apni company ka name ya URL ho, aur reference/competitor URLs skip hon.

Found Leads view aur conservative rules-based screening ka foundation available hai. Yeh trained model nahi; ambiguity ki wajah se valid lead miss ya wrong match ho sakta hai. Automatic cross-source enrichment, verified decision-maker identities aur har desired column ka accurate population abhi baqi hai.

## 14. Web dashboard se desktop assistant tak

User ne ChatGPT desktop app jaisa assistant chaha jo approved access ke saath local files, applications aur browser workflows handle kare. Example command: already logged-in Freelancer aur Upwork se branding, CMS, design aur SEO opportunities dhoondo. User ne first approval ke baad practical autonomy aur revocation ka direction diya.

Harvey “business operating system” product vision hai. Current code Windows par chalne wali application hai; Windows replacement operating system nahi.

**Available foundation:** Windows desktop launcher using pywebview, limited system-action proposals, action/event audit, aur selected permissions save/revoke karne ka code. Specific supported actions mein permitted Documents names list karna, public website kholna, Notepad aur Calculator launch karna shamil hain. Optional Chrome helper selected public-page text manually share kar sakta hai.

**Abhi missing:** arbitrary files read/edit karna, general terminal commands, screen ko dekh/control karna aur user ke existing logged-in browser tabs par autonomous navigation. Desktop wrapper ya browser helper ko general computer takeover nahi samajhna chahiye.

User ne startup par desktop hang aur Not Responding report kiya. RAM available hone ke bawajood blocking ya other bottlenecks ho sakte hain; actual root cause aur permanent fix verify nahi hua.

## 15. GitHub aur reference projects

User ne platform ko GitHub par push karne aur public karne ko kaha. Repository: [arafy136/Harvey](https://github.com/arafy136/Harvey).

Known Git checkpoints:

- `183ae3e` — initial backend foundation.
- `133ca9a` — earlier platform/status snapshot.
- `a2d7e2b` — project vision aur status README.
- `5e89164` — latest platform code aur README published on 10 December 2026.

Latest publication ke waqt frontend syntax, theme aur login checks pass hue. Backend ke 105-test run mein ek outdated schema expectation fail hui aur 4 tests skip hue. Expectation update ke baad targeted authentication suite ke 8 tests pass hue; full backend rerun complete nahi hua. Original local working copy us publication ke baad bhi uncommitted aur published branch se behind thi; publication separate checkout se hui. Local database, backups aur credentials staged nahi kiye gaye.

Referenced external projects:

- [ankitjha67/JARVIS](https://github.com/ankitjha67/JARVIS): desktop assistant aur tool workflows ke liye reference; Harvey dependency ke taur par integrated hone ka proof nahi.
- [open-jarvis/OpenJarvis](https://github.com/open-jarvis/OpenJarvis): agent orchestration, tools, memory aur scheduling ke liye possible future evaluation; Harvey mein integrated/runtime verified nahi. Separate browser automation automatically existing logged-in browser ko control nahi karti.
- Sellbird: early workflow and feature comparison; actual code integration establish nahi.
- [Ollama](https://github.com/ollama/ollama), [pywebview](https://github.com/r0x0r/pywebview) aur [FastAPI](https://github.com/fastapi/fastapi): local model runtime, desktop wrapper aur backend framework se related technologies.

External code use karne se pehle license, security, compatibility aur attribution verify karni hogi.

## 16. Status: kya bana aur kya reh gaya

| Area | Present foundation | Missing / verification |
|---|---|---|
| Product | Local API, SQLite, dashboard aur desktop wrapper. | Startup reliability, freeze diagnosis, recovery aur deployment hardening. |
| Accounts | Admin/operator, hashed passwords, sessions aur checks. | Security review aur desktop session persistence ki real verification. |
| Business records | Company, prospect, research, scoring, evidence aur suppression. | Dependable automatic research aur real-world data verification. |
| Missions | Mission state, worker plans, receipts aur narrow Freelancer execution. | General agent loop, multi-source execution, retries aur measurable outcomes. |
| Freelancer | Read-only API adapter, known INR filter, duplicate protection. | Provider/account verification, broader search, identity matching aur review. |
| Other sources | Source notes aur manual public capture foundation. | Complete authorized Upwork, LinkedIn, Threads aur other adapters. |
| Lead enrichment | Found Leads aur rules-based client-identity screening. | Automatic company matching, social profiles, decision-maker aur verified contacts. |
| Outreach | Drafts, eligibility, suppression aur approved individual send code. | Working inbox, reply interpretation, follow-ups aur configured autonomy. |
| Calendar | Connection marker. | Actual Google Calendar availability, booking aur Meet creation. |
| Voice | Local, Gemini aur ElevenLabs components. | Reliable mic, latency, complete answers, multilingual accuracy aur natural playback. |
| Computer access | Specific audited actions aur scoped permissions. | General desktop, filesystem aur existing browser session control. |
| Deal closing | Negotiation, pricing aur human handoff requirements discussed. | Approved enforceable policies, agent tools aur real end-to-end validation. |
| Client delivery | Onboarding workspace/task foundation. | Agreed scope, asset/payment collection aur PM handoff workflow. |

## 17. Recommended next phases

1. **Reliability:** desktop hang reproduce aur diagnose karo; startup, background work, logs aur recovery improve karo; full tests run karo aur local/GitHub states carefully reconcile karo.
2. **First complete outcome:** authorized Freelancer discovery se relevant leads, source evidence, qualification aur reviewable table ka working loop banao; missing results honestly report karo.
3. **Research quality:** client-owned company vs reference link differentiate karo; website, social profiles aur contact candidates ke liye sources, confidence aur uncertainty track karo.
4. **Agent execution:** model ko bounded real tools, mission state, retries aur action receipts se connect karo. OpenJarvis ya similar ko separate evaluation ke baad adopt karne ka decision lo.
5. **Desktop/browser access:** clear scoped, visible aur revocable permissions ke saath file, application aur existing browser workflows ka design aur testing karo.
6. **Outreach loop:** mailbox setup, deliverability, opt-out, replies, follow-up timing, human escalation aur owner-configured sending policy connect karo.
7. **Calendar aur delivery:** Google authorization, availability, Meet scheduling aur onboarding-to-PM handoff end-to-end implement/test karo.
8. **Voice:** real microphone input diagnose karo; English default, multilingual recognition, latency, complete answers aur ElevenLabs playback verify karo.
9. **Business autonomy:** pricing, discounts, payment terms, authority limits aur escalation ki concrete policies finalize karke scenario tests banao.

## 18. User journey ka meaning

User ko starting mein manual commands aur code paste karna pada; baad mein launch, sign-in, voice recognition aur desktop hang issues aaye. UI changes initially visible nahi lag rahe thay aur agent baar-baar advice deta tha jab user actual leads aur actions chahta tha. In observations ne requirement clear ki: Harvey ko measurable results dene wala practical assistant banna hai.

Foundation maujood hai: local business records, security and workflow components, dashboard, specific source discovery code, bounded desktop actions aur published repository. Final vision — broad computer use, dependable multi-source lead research, contact verification, personalized outreach, negotiation aur human delivery handoff — abhi development aur verification ka kaam hai.

## 19. Source index

The original chat links below require access to the owner's ChatGPT conversations; they are not public source files.

Original chats aur unka primary subject:

- [Jarvis creation](chatgpt-conversation://6afae699-eec0-83e8-9554-be7287600529): original idea, budget, hardware aur adaptive assistant.
- [Jarvis creation (1)](chatgpt-conversation://6afaf065-c378-83e8-9214-c857c79f2b03): services, target markets aur team.
- [Jarvis creation (2)](chatgpt-conversation://6afafb4e-0e04-83ee-803d-093a59b4d64d): sales authority, pricing aur onboarding.
- [Jarvis creation (3)](chatgpt-conversation://6afb0cdd-0590-83ee-a834-264c31851601): business restrictions, discounts, voice aur follow-up.
- [Jarvis creation (4)](chatgpt-conversation://6afb4548-fe5c-83ee-987f-662f1fab1ffa): reporting, dashboard, objection handling aur development start.
- [Jarvis creation (5)](chatgpt-conversation://6afc3e1f-67ec-83e8-b0cb-4cc8112678c2): setup aur Harvey naming.
- [Jarvis creation (6)](chatgpt-conversation://6afc46c0-b648-83ec-bd15-ea014b8a5456): SQLite, companies aur prospects.
- [Jarvis creation (7)](chatgpt-conversation://6afc4bf0-c1a8-83e8-aa8d-148379d70388) aur [(8)](chatgpt-conversation://6afc5173-e90c-83e8-ad90-805257911443): research, scoring aur decision intelligence.
- [Jarvis creation (9)](chatgpt-conversation://6afc5729-b560-83ec-bf9e-edd77e9cc536), [(10)](chatgpt-conversation://6afc5d31-1354-83e8-b6d2-f5913eb4dbc1), [(11)](chatgpt-conversation://6afc6197-3634-83ee-80a5-9975cc336a16), [(12)](chatgpt-conversation://6afc6d28-c4e4-83ee-9fac-46919bf47b46) aur [(13)](chatgpt-conversation://6afc6f5f-b988-83ee-87f9-00fdbf7caeca): outreach, suppression, Sellbird review, audit aur tests.
- [Jarvis creation (14)](chatgpt-conversation://6afd8943-0404-83ee-97f5-20f08e4d824f) aur [(15)](chatgpt-conversation://6afd8f5c-ab34-83e8-ad2d-87b4535f06bf): isolated tests, Git checkpoint, authentication aur vibe coding.
- Current Harvey continuation chat: dashboard, integrations, voice, desktop, discovery, feedback aur GitHub publication.
- [Published README](https://github.com/arafy136/Harvey/blob/master/README.md) aur [code checkpoint](https://github.com/arafy136/Harvey/commit/5e89164): current public code aur status overview.
