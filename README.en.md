# Xiaoyan AI (小言 AI)

[中文](README.md) | **English**

Xiaoyan is an AI assistant that lives on a Windows computer. You tell it in one sentence what you want, and it does the job from start to finish by operating the browser, files, Office documents and everyday programs, then reports back. It never pretends a job is done.

This repository is Xiaoyan's **complete source code**, released under the MIT licence. It contains everything: the brain loop, browser and desktop control, vision, voice and the desktop orb, as well as social-media management, video editing and many everyday tools.

If you only want a few parts that work on their own, such as scam checks, e-invoice parsing, video stabilisation or Windows OCR, use [xiaoyan-skills](https://github.com/Shenglin-wU/xiaoyan-skills). Each skill there is a standalone package with Chinese and English documentation.

---

## What Xiaoyan can do

| Area | Capabilities |
|---|---|
| Operating the computer | Works in **the Chrome / Edge the user is already signed in to**: opens pages, fills forms, picks from drop-downs, uploads files, presses buttons and checks the result. Operates desktop programs (Notepad, LINE, Office…) through Windows UI Automation. Lets you circle part of the screen and ask about it. |
| Vision | When a page's structure cannot be read, it sends a screenshot to a vision model with numbered marks drawn on it (Set-of-Mark), converts the answer into exact screen coordinates (DPI aware) and clicks. Afterwards it checks that the screen really changed. |
| Files and documents | Searches, sorts, renames and files documents, and every change can be undone. Reads Word / Excel / PDF / PPT / ODF. Creates Excel files, Word documents and slide decks, designing each deck for its content rather than filling a fixed template. Converts to PDF. Indexes a folder of documents and answers questions from it. |
| Video and pictures | Edits short videos: highlights, subtitles, transitions, sound effects, covers, music, stabilisation, noise reduction, and cutting out spoken mistakes. Makes a whole film from one sentence. Translates and dubs videos. Draws pictures, posters and QR codes. Prepares photos for print. |
| Voice | Wakes when called by name. A voiceprint lets it answer only its owner. Runs two recognisers side by side and can be interrupted at any time. Adapts to how fast the speaker talks and corrects spoken slips. |
| Social media | Writes, schedules and replies to comments on Facebook Pages, personal profiles, Threads and Instagram. Keeps its actions under a rate limit and always asks the owner before publishing. |
| Everyday | Weather, exchange rates, stock prices, calendar, reminders, a morning briefing, e-invoice prize checks, scam-message checks, mortgage and income-tax estimates, the lunar calendar, Gmail tidying, disk clean-up and antivirus checks. |
| Memory and learning | Remembers facts and rules the owner states, with versions that can be restored. Learns from corrections. Turns repeated jobs into skills or workflows. |
| Background work | Runs at logon, executes scheduled tasks and standing assignments (for example preparing one post a day), and takes commands remotely from a phone or LINE. |

## Design principles

- **One execution path.** `/api/chat` → router → **the single** agent loop → tool registry → local safety check → execution → verification → reply. There are no fixed flows and no second loop.
- **The AI thinks; the local app acts and guards.** The language model decides what to do. Tools, safety checks, confirmations and the check after every action all live on the local machine. Risk is never judged by the AI.
- **Never fake success.** Every tool reports two separate things: whether it ran, and whether a real effect was observed. Without evidence, nothing is reported as done.
- **A tool is shown to the AI only when its full contract holds.** That means a schema, a mapping, a handler, a capability check and recorded integration-test evidence. Unfinished tools stay hidden.
- **Outward actions always ask first.** Publishing, sending mail, paying, deleting and overwriting all need the owner's yes at that moment. Xiaoyan never types passwords or verification codes and never works around security checks.

For the architecture in detail, see [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md), [docs/CANONICAL_MODULES.md](docs/CANONICAL_MODULES.md) and [docs/project_plan.md](docs/project_plan.md).

## Running from source (Windows)

You need Python 3.11.

```bash
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
.venv\Scripts\python -m playwright install chromium
.venv\Scripts\python -m uvicorn app.main:app --host 127.0.0.1 --port 8800
```

Open http://127.0.0.1:8800 and paste your own AI key (Gemini, OpenAI, Claude or OpenRouter) under Settings. The key is stored only on this computer, in the Windows Credential Manager.

- **Voice:** also install `requirements-voice.txt`.
- **The desktop orb:** run `python -m app.orb`. By default the orb asks you to sign in with an account on the Xiaoyan website. If you host your own, set the environment variable `XIAOYAN_SITE_URL` to your site.
- **macOS:** see [docs/MAC_PORT.md](docs/MAC_PORT.md). Some features are Windows-only, such as UI Automation, Windows OCR and face detection.

A guide for everyday users is in [docs/USER_GUIDE.md](docs/USER_GUIDE.md).

## Layout

| Path | Contents |
|---|---|
| `app/agent/` | The brain: understanding, routing, the agent loop, safety, confirmation, replies, memory |
| `app/tools/` | Every tool's definition (schema, mapping, handler) and the registry |
| `app/browser/` | Operating the user's normal browser: UI Automation, vision, clicking, verification |
| `app/desktop/` | Windows desktop control: windows, keyboard, mouse, screenshots |
| `app/media/` | Video, picture and sound processing |
| `app/voice/`, `app/orb/` | Speech recognition and synthesis, voiceprint, the desktop orb |
| `app/social/`, `app/assignments/` | Social-media management, standing assignments |
| `app/files/`, `app/routines/`, `app/mail/` | Files, schedules and reminders, Gmail |
| `app/safety/`, `app/security/` | Password and verification-code guards, account safety pauses, key storage |
| `tests/unit/` | Offline unit tests |
| `tests/integration/` | Integration tests that operate a real desktop and browser (run them on a test machine of your own) |
| `scripts/` | Packaging, benchmarks, live-test tools |

## Tests

```bash
.venv\Scripts\python -m pytest tests/unit
```

`tests/integration/` really opens a browser and uses the keyboard and mouse. Run it only on a test computer it is allowed to operate.

109 unit tests are currently known not to pass. They are listed in [tests/known_failures.txt](tests/known_failures.txt) and marked xfail automatically, each with its reason. Some are real issues already present on the development branch. Others need development records or build files that are not published.

## Not included in this open-source release

- **Development history.** The git history holds a lot of personal data, so this is a fresh first version.
- **Development logs and live-test records,** such as conversations, observation records of real accounts and Pages, and screenshots. These are personal records, not technology. The historical acceptance tests that read them were removed too.
- **Any keys, accounts or certificates.** Users bring their own AI keys, and the code-signing certificate is not here.

All names, shops, phone numbers and addresses in tests and examples are made up.

## Licence

MIT. See [LICENSE](LICENSE). Third-party licences are listed in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

Issues and pull requests are welcome.
