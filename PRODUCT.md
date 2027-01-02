# Product

<!-- impeccable:product-schema 1 -->

## Platform

web

MediaVault has two surfaces: the main app is a PyQt6 Widgets desktop app
(Windows and Linux), and `mobile/` is an installable web app for iPhone and
iPad. `web` is the closest value the schema offers; web-only rules and checks
apply to `mobile/`, not to the desktop app.

## Users

Primary user: Ben, the author, with a growing collection of images and videos.
Ben uses the desktop app with mouse and keyboard and the phone viewer on the go.
These needs decide design questions.

Others may use the app (it is open source; the README names fan art collectors
and photographers), but they do not drive the design.

## Product Purpose

MediaVault brings back images and videos from a collection that would otherwise
be forgotten. Rediscovery is the core job: random picks, the Smart mode (weighs
score, views and time since the last view) and the prize wheel. Rating, grouping
and importing exist to make those picks better.

Success means that opening the app quickly leads to something worth seeing again.

## Positioning

A local library whose own ratings and viewing history decide what comes back,
instead of a feed or an online service.

## Operating Context

- Files live in ordinary folders; each library has its own folder and database.
  A library can also live on a USB stick.
- New media arrives through import plugins, file import, folder scans and
  uploads from the phone.
- A library can be synced with the user's own cloud storage (MEGA, rclone).
  The phone viewer reads the library from MEGA; its ratings reach the desktop
  app through small change files.

## Capabilities and Constraints

- Scores from 1 to 100 (quick rating 1 to 5), groups, search, sorting, batch
  actions, duplicate detection.
- Random picks: Normal, Smart, Alles, Alles Smart, Aus Gruppen; prize wheel.
- Everything stays local: no MediaVault server and no MediaVault account. Cloud
  access only goes through storage the user already owns.
- The phone viewer keeps the look and the terms of the desktop app.
- The interface is in German; code and documentation are in English.
- The desktop app currently has keyboard shortcuts for the grid and detail view
  and three themes (dark, light, neon). Both exist today but were not named as
  fixed commitments.

## Brand Commitments

- Name: MediaVault.
- Desktop and phone are recognizably the same product.

## Evidence on Hand

- Screenshots of the real app: `docs/screenshots/` (regenerate with
  `python scripts/screenshots.py`).
- Feature and behavior documentation: `README.md`, `docs/usage.md`,
  `docs/phone-viewer.md`, `docs/cloud-storage.md`.
- There are no testimonials, user numbers or press. Do not invent any.

## Product Principles

1. Rediscovery first: when features compete for attention, the one that brings
   something back wins.
2. Easy to use: common actions are obvious and take few steps.
3. Organizing serves rediscovery and never becomes the work itself.
4. Local and owned: no feature may require a MediaVault server or account.
5. One product on two devices: what is learned on the desktop works on the phone.

## Accessibility & Inclusion

No standard was set as a requirement. `tests/test_theme.py` checks the contrast
of the desktop themes; those checks must keep passing.
