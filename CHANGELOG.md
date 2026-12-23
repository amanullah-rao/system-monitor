# Changelog

## 1.4.0 — 2026-12-23

- **Load history**: a record of when CPU, memory or graphics stayed at 90% or
  more, day by day: from when to when, how long, the peak, and which app was
  behind it, with a 24-hour timeline. Open it with the clock button in the app
  window or from the tray menu. The level can be changed, and recording turned
  off, under Settings → Load history. It stays on your PC, for 90 days.
- **GPU usage for Intel and AMD graphics**, through Windows' own counters.
- **Apps by GPU and read/write**: the process list shows how much each app uses
  the graphics and reads and writes, and a button on it chooses the order: CPU,
  GPU, memory or read/write.
- With more than one graphics card, the strip, tray icon and compact view show
  the busiest one instead of the average.

## 1.3.3 — 2026-12-23

- Security: the CPU temperature reader, which runs as administrator, now starts
  PowerShell by its full path. Before, a folder in PATH that other users can
  write to could have supplied a different program. Install this version to
  update the reader.
- Fixed: the CPU temperature disappeared for up to half a minute, again and
  again, because the reader stopped whenever its file was in use.
- Fixed: the saved data usage could be lost if its file was locked or damaged
  when the app started. The app now waits for it and keeps a backup.
- Fixed: Mobile Hotspot, VPN and virtual-switch traffic was counted twice with
  "All adapters". Only real network hardware is added up now.
- Fixed: no readings at all when PowerShell was blocked by antivirus or a policy.
- Fixed: the taskbar strip came back over a full-screen video when you clicked
  on another screen.
- Fixed: the chosen option couldn't be read in the Fluent and 3D styles.
- The welcome page scrolls on small screens, with "Get started" always in view.
- Alerts: no more repeats while a drive hovers around the level, no false CPU
  alert after sleep, and no data limit alert while you're still typing the limit.
- Lighter: network counters are read once per sample, and the process list less
  often while nothing shows it.

## 1.3.2 — 2026-11-26

- Settings always opens on the screen the app window is on, and comes to the front.
  Before, with two screens, a Settings window left on the other screen made the
  Settings button seem to do nothing.

## 1.3.1 — 2026-11-05

- The taskbar strip can show on **every screen's taskbar**: pick "All screens"
  under Settings → Taskbar strip → Screen (offered when more than one screen is
  connected). Screens you plug in or unplug are picked up automatically.
- "LEFT" shows "Full" at 100% on the charger and "Charging" otherwise, for
  laptops that don't report the charging power.

## 1.3.0 — 2026-11-05

- **Seven interface styles**, chosen under Settings → Appearance → Style (and
  on the welcome page), each in a dark and a light version:
  - **Classic** — flat cards with thin outlines (the default).
  - **Soft** — rounded neumorphic shapes pressed out of the surface.
  - **Fluent** — calm cards and controls like Windows 11's own settings.
  - **Modern** — clean cards with soft shadows, a colored accent on each card,
    gradient buttons and a gentle glow.
  - **Glass** — frosted, see-through cards over a colorful background.
  - **3D** — raised, glossy hardware-style panels, buttons, switches and gauges.
  - **HUD** — a futuristic display with glowing outlines, segmented gauges and
    bars, and a technical grid (always dark).
- Switches slide, and buttons fade to their hover color, in the styles that
  draw their own controls.
- The hover details panel over the taskbar strip follows the chosen style.
- Fixed: changing a setting (or the style) added the latest reading to the
  charts a second time.

## 1.2.0 — 2026-11-03

- **Welcome page** on the first start: language, theme, what the taskbar strip
  shows, and start with Windows. It can be run again from Settings → About.
- **Korean (한국어)** interface, next to English. The language changes after a
  restart, which the app offers to do.
- **Hover details**: rest the mouse on the taskbar strip to see every CPU core,
  the busiest apps and each connection's speed.
- **Internet data**: a chart of the last 30 days, and an optional monthly
  limit that warns at 80% and when it is reached.
- **All drives** are listed on the dashboard, and the low-space alert covers
  every drive.
- **Speed unit**: show internet speed in bytes (KB/s, MB/s) or bits (Kbps,
  Mbps).
- **Temperature unit**: °C or °F everywhere.
- **Processes**: right-click an app to end it or open its folder, and click CPU
  or Memory to sort the list.
- **Taskbar strip looks**: choose the font, a backdrop behind the text, and a
  color for each reading.
- **Alert levels** are now yours to set: CPU, memory, drive space and battery.
- **Laptops**: the time left on battery, and the charging power where the
  laptop reports it (a new reading for the strip).
- **Updates**: Check for updates can now download the installer, check it
  against GitHub's checksum, and open it.
- **Soft style** (neumorphism): an optional look with rounded shapes that seem
  pressed out of, or into, one surface, in both the dark and the light theme.
  Choose it under Settings → Appearance → Style; Classic stays the default.

## 1.1.2 — 2026-11-03

- Fixed: the taskbar strip stayed on screen during some games and remote
  desktops. Borderless games and Parsec fill the screen while carrying the
  "maximized" flag, which the full-screen check wrongly ruled out. It now also
  asks Windows whether a full-screen app or presentation is active.
- Fixed: the strip's right-click menu opened partly behind the taskbar, which
  hid its lower entries. It now opens fully above the taskbar.

## 1.1.1 — 2026-10-22

- Fixed: a schtasks.exe error could appear when shutting down or signing out
  of Windows. The app no longer starts any program once Windows begins to
  shut down.
- The taskbar strip now steps aside for full-screen apps such as games,
  videos and Parsec, like the Windows taskbar does (Settings → Taskbar strip
  → Hide during full-screen apps).
- GPU temperature: a new reading for the strip and tray icon, also shown in
  the tray tooltip. Temperatures for graphics cards that NVML can't read
  (and as a fallback for NVIDIA) now come from the sensor reader.
- Better CPU temperature support for AMD Ryzen processors.
- When CPU temperature is unavailable, the app says why (for example a
  missing PawnIO driver).
- Settings → About → Copy diagnostic info, for problem reports.

## 1.1.0 — 2026-10-21

First public release.

- Dashboard with CPU, memory, drive, network and GPU readings, history graphs
  and the busiest processes; compact view.
- Taskbar strip with live readings next to the clock: choose the items, order,
  one or two lines, text size and screen. It stays visible when the taskbar or
  the hidden icons are open, and follows an auto-hiding taskbar.
- Data used today and this month, for all network adapters or one connection.
- CPU temperature through the LibreHardwareMonitor library, with no extra
  window or tray icon.
- Single tray icon, usage alerts, start with Windows.
- Dark and light themes, or match Windows.
- Check for updates in Settings → About.
