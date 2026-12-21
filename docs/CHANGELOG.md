# Changelog
## 6.0.0
- Full rewrite: modular package, UTC storage + Tehran display, JSON-only list serialization, WAL SQLite with versioned migrations (v1, v2).
- Tracker, analytics (year summary/heatmap/streaks/score/forecast), Pomodoro (persistent), projects (kanban, dependencies w/ cycle check, Gantt, milestones, sprints, health), planner (free slots, auto-schedule, buffers, Eisenhower, estimate learning).
- Billing (rates, invoices from time, payments, retainers, currencies, HTML/PDF), search operators, offline smart suggestions, automation rules, habits/OKRs, undo/redo, AES-256-GCM backups.
- Integrations: ICS export, webhook (opt-in), Toggl/Clockify import, git commits, legacy v5 import.
- Liquid Glass UI (PyQt5).

## 6.0.1 (this build)
- Migrations v3/v4: team, comments, activity events, saved filters, fuller project fields, completion time, private notes.
- Version history + time travel (audit snapshots, gzip compression of old ones), nestable transactions.
- Multi-timer, quick capture, recurrence, reminders (20-20-20/posture/water), folder sync, soundscapes, hotkey parsing.
- Insights: WoW/YoY, flow sessions, context switches, early-start effect, Sankey data, year-in-review, weekly review, funnels, cohorts, KPIs, saved dashboards, week/month planner views, time-box adherence.
- Integrations: Google Calendar plugin, CalDAV, Telegram/Slack, local HTTP API (+ web activity), RescueTime import, autostart.
- UI: 7 themes, accent, wallpaper, English/Persian, planner/analytics/habits/team pages, mini timer, focus mode, toasts, button ripple.
- Fake-Qt harness so UI code paths run in CI without a display.

## 6.0.2 (this build)
- New screens: PM (Gantt with dependency arrows, milestone rings, sprints, subtasks/dependencies), Eisenhower matrix (drag-drop), Tools hub (OKR/SMART, templates, saved filters, custom fields/formulas, time travel, bulk entry, reports, recurring invoices, KPIs, blueprints, dashboard layout).
- Analytics: Sankey diagram. Dashboard: configurable order/visibility. Timer: energy 1-5.
- Ambient screensaver, multi-window (detach page), dynamic tray icon (elapsed minutes).
- Services: reports (Markdown/HTML/per-client), recurring invoices, bulk entry, resume-after-idle, Telegram polling, smart task names, typing-mood heuristic, energy analysis, SMART validation, same-week-last-year, activity feed, Eisenhower setters, config + DB recovery.
- Reliability tests: 2 concurrent writers, kill mid-write, corrupt DB recovery, network blocked, cold start.

## 6.1.0 - Liquid
- New shell (`ui/app.py`), 19 pages, liquid effects engine, icon set, IRANSans loader, global stylesheet, responsive layout.
- Rich dialogs, forced work-report prompt, auto-tracking, hourly zipped screenshots, tips, full report builder, sectioned settings.
- Data: migration v5 (task form fields, rank, source, screenshots, hour log, prompt log). **Fixed: INSERT OR REPLACE cascade deleted child rows on every edit.**

## 6.2.0
- Floating quick-access bubble + quick panel (one-line grammar with time ranges), formal daily report (fa/en), routines (hourly/daily/weekly/monthly check boxes with notifications),
  full sprint lifecycle (carry-over, burndown, velocity, forecast), accurate export/restore (.wtpack with SHA-256 manifest, atomic restore, safety backup, merge, optional AES-256) and
  settings export/import, automatic daily backup, English/LTR + Gregorian mode, live palette switching, engagement model (frozen screen / passive presence), screenshot at start-up with reasons.
- Fixed: infinite loop in hour spreading for entries with fractional seconds crossing an hour; restore no longer writes settings of its own.

## 6.3.0
- Hourly ledger (exact active/passive/idle seconds per clock hour and app, sleep gaps ignored), screen-signature frozen-screen detection, hour-aligned prompts about the measured *unlogged* part of each hour,
  hour strip on Today, "same as last" in the prompt. Lists page (Google-Tasks style) + two-way Google Tasks sync, check-list mode in the floating panel, Markdown outline parser, bulk paste,
  project breakdown from an outline (phases/tasks/sub-tasks, templates), task split with shared estimate, project split. Dialogs are sized before they are placed (footer buttons stay inside the window);
  pages scroll instead of squashing cards; dashboard has 1-3 columns and minimum card heights.
- Fixed: a task deleted locally could be re-imported from Google before the remote delete was sent; semicolon-separated quick lists were read as sub-tasks.

## 7.0.0 - FreeLog
- Product renamed **FreeLog** (author Amirhossein Barzegar, company barzanics); logo, multi-size icons (png / ico / icns), taskbar identity (AppUserModelID), tray icon with menu, Desktop / Start-menu shortcuts, MIT license, pyproject.
- Client reporting edition: migration v6, weighted progress + RAG health with reasons, client health score, silence alert, promises, onboarding, meetings, risks, deliverable approvals, change log; report engine (daily / weekly / milestone / invoice / snapshot) with US locale, charts, HTML + PDF + Markdown + JSON, privacy gate; client reports page; client dialog fields.
- Screenshots record the active folder / tab / file (migration v7); private schedule (hours, days off, jitter, 1-minute minimum).
- Catch-up: scoring, five actions, capacity-aware plan, honest postponement log, morning briefing, missed routine check boxes.
- Calendar engine (migration v8): recurring events, reminders (day / hour / minutes / start), safe links, auto-open, quick text parser, day analysis, geometry, operations. Hourly check-in service.
- Floating bubble glow can no longer clip into a square; quick project in the task dialog.
- FreeLog Blue design: new shell (sidebar with the BARZANICS logo and nine sections, header with greeting / search / bell / theme / window controls, status strip) and seven dashboard cards painted in the mockup's own coordinates, mirrored for RTL; frameless window with native move / resize; every existing page stays reachable through section sub-navigation and Ctrl+K.
- Hourly check-in popup (forced, modal), calendar UI (time grids, month, drag / resize / create, insights), event reminder pop-up with countdown / Join / auto-open, quick event mode in the floating panel.
- Fixed: a finished task without an end time was counted as tracked time until "now" (day analysis and ledger).
- Fixed the icon parser (circle / rounded-rect icons such as clock, calendar, gear, search were not drawn). Password vault (scrypt + AES-256-GCM), tray background mode with a full context menu, friendly Persian nudges, profile with photo, autostart (the original simple autostart API is kept).
- E-mail sender (approval gate, per-recipient delivery log, open tracking), local client portal, report scheduler, encrypted secret store for the SMTP password.
- Client-success services: communication composer + honest log + suggestions + Upwork workflow, scope / change-request manager, deliverable lifecycle with versions, revisions and review dates (migrations v9, v10).
- Attachments on tasks / sub-tasks / list items / check-list items (migration v11): content-addressed safe storage, paste / drag-drop / voice recording, viewer & player, pen / highlighter / eraser image editor, WAV trim, quick-submit from the quick panel.
- Graphics pass: shell parts laid out in real pixels (round avatar / icons can no longer become ovals), responsive header / sidebar / status strip, one uniform scale for all dashboard cards, right-to-left decided by the language (labels, titles, sidebar), modal panel never smaller than its content when animations are off, the day's tip as a single line under the greeting, redesigned Pomodoro card (phase chips, glowing ring, cycle dots, skip), iOS / MIUI / Aurora themes, attachments reachable from anywhere in the new-task dialog.
- Fixes from real screenshots: the stray white box in the header (hidden legacy widgets now live under a hidden parent), responsive dashboard layout that never overflows / overlaps / stretches (tested for widths 520-2400), Persian text right-aligned by its own direction even in the English interface, numbers kept in LTR order, tasks filter chips / chart labels / legend / status strip sized from measured text, project-health card keeps its L-shape in right-to-left.
- Task Triage + Project Radar pages (services/triage.py, services/radar.py), message drafts (comm_ui), universal search (services/usearch.py + search palette), roomy rounded calendar-popup cells, styled combo drop-downs, attachments on the first tab of the task dialog.
- Tech News page (background feed refresh, offline cache, sources manager) and Notification Centre page (severity, snooze, quiet hours, bell badge) built on the services / tables prepared in migration v12; universal search pages updated.
- Root cause of left-aligned Persian titles fixed: painters now use a fixed left-to-right layout direction (Qt mirrors Left / Right alignment in right-to-left windows) and each text keeps its own reading direction. Radar: wrapped labels, Persian explanations, stacked layout on narrow pages. Pages may scroll sideways instead of being cut. Project Control page with burndown replaces the Gantt page (Gantt + sprints kept as 'Sprints & Gantt').
- Password manager overhaul: record cards with per-record copy buttons (password / user name / live TOTP code), favourites, password history (last 5), last-used, password age, filters and sort, security summary, inline unlock, configurable auto-lock, clipboard countdown, browser CSV import, RFC 6238 two-factor codes (tested against the RFC vectors).
- HOTFIX: every custom-painted card / sidebar / header drew no text (PyQt5 refuses to OR alignment flags with text flags: TypeError, swallowed by the paint guard). Flags are now one plain int via text_flags(); a failing flag combination can no longer hide the text. Premium global stylesheet pass, clearer bar chart, reports page that stacks instead of being cut off.
- Insights page + engine (services/insight_engine.py): period KPIs with deltas, findings, time per project, rhythm, estimate accuracy, delivery trend, income by client. Donut chart with legend. The previous analytics page is kept as 'Deep analytics'.
- HOTFIX 2: custom-painted text is drawn only with long-documented Qt flags (AlignAbsolute + a per-text painter direction); the TextForceLeftToRight / TextForceRightToLeft flags (possibly absent from a PyQt5 build, which aborted every card after its first text) are removed and a test forbids them. A paint failure is logged once per widget in logs/app.log as 'paint failed in <Widget>'.
