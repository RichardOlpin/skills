---
name: family-field-guide
description: >-
  Builds comprehensive, kid-calibrated road trip field guides, modular A/B/C interval itineraries,
  and offline HTML adventure apps. Use whenever the user asks to plan a family road trip,
  outdoor adventure, day trip, or national/state park excursion with kids, minivans/vehicles,
  time-budget menus, odometer logs, and offline maps.
---

# Family Field Guide & Modular Road Trip Planner

This skill builds flexible, "choose-your-own-adventure" family road trip field guides and standalone offline HTML apps. Rather than locking families into a rigid schedule where skipping a stop feels like falling behind, it organizes trips into **Modular Time Intervals (Morning: Options A, B, C • Midday: Options D, E, F • Afternoon: Options G, H, I)** with transparent time-consumption budgets, road surface checks, cell-signal checkpoints, rich storytelling, and embedded offline photos.

---

## 🧭 Core Travel Philosophy: Modular Interval Menus

1. **Flexible A / B / CMenus Per Interval:**
   - Group points of interest into **3–4 geographic/time intervals** (e.g., *Morning Corridor*, *Midday Canyon Spine*, *Afternoon Overlook & Exit*).
   - Label stops as **Option A, Option B, Option C** within each zone.
   - Explicitly design the day so hitting **1 or 2 options per interval is a complete win**, while giving full preparation if the group has energy for all 3.
2. **Time-Consumption Transparency:**
   - For every Option, break down the exact time cost:
     - **Detour Drive Time:** Extra driving off the main route spine (e.g., *"+25 min RT spur"* vs *"0 min — right on main road"*).
     - **Quick Look vs. Full Explore:** (e.g., *"Quick Look: 10 min | Full Hike: 45–60 min"*).
   - Provide **"Pick This If / Skip If" Decision Rules** for in-the-moment calls based on kid energy, naps, weather, or daylight.
3. **Spine Route vs. Optional Spurs:**
   - Clearly distinguish the **Baseline Drive Spine** (total miles, hours, exit numbers, road surfaces) from optional side spurs, and always include a **Fast-Track / Bailout Option** to reach pavement early if needed.

---

## Step 1: Profile Group, Rig & Corridor Constraints

Always establish or verify:
1. **Party Roster & Ages:** Exact kid ages, carrier backpacks vs strollers, max hike distance ($\le 1\text{--}3$ mi RT).
2. **Vehicle Clearance & Surface Vetting:** Minivan (low clearance $\sim 5.5"$, dry graded gravel/dirt & paved only) vs AWD vs 4x4. Always includehighway exit numbers, county road codes (e.g., `EM332`), and recommended speeds on washboard/gravel.
3. **📶 Cell Service & Offline Checkpoints:**
   - Explicitly flag **Last Reliable 5G/LTE** (where to download maps & send texts), **Dead Zones** (0 bars in canyons/washes), **Faint Rim Signal**, and **Signal Restored** points.
4. **⛽ Bookend Logistics & Daylight Cutoff:**
   - Identify the last gas station + flush toilet before leaving the highway, the first gas/food on return, and the **Sunset / Last-Light Dirt Road Cutoff** (to avoid driving open-range cattle roads in the dark).

---

## Step 2: Rich Option Schema (A, B, C... per Interval)

Every Option card in the guide must include:

| Component | Required Details |
| :--- | :--- |
| **Option Letter & Title** | e.g., `Option A: Crystal Geyser & Travertine Terraces` + Priority Badge (`⭐ Anchor Stop`, `🦖 Kid Magnet`, `⚡ 5-Min Roadside`, `🥾 Leg-Stretcher`) |
| **⏱️ Time Budget** | **Total Time Range** = `Detour Drive Time` + `On-Site Time (Quick vs. Deep)` |
| **🔀 Decision Rule** | **Pick if:** [high energy / right on road] • **Skip if:** [running late / kids napping] |
| **🛣️ Drive & Surface** | Highway exit or odometer mile, road surface rating (`Minivan Pass - Dry Graded Gravel`), distance & drive time from previous stop |
| **📶 Cell & 🚻 Restrooms** | Explicit cell signal status + toilet/shade availability |
| **🖼️ Embedded Offline Photos** | 1–2 compressed Base64 photos (`data:image/jpeg;base64,...`) showing the attraction AND the micro-navigation landmark from the road |
| **📖 Read-Aloud Story** | 2–3 paragraphs of engaging geology, history, and cultural context parents can read aloud in the van while driving up |
| **🔍 On-Site Spotter Guide** | Micro-navigation once parked (*"Climb 10 ft up the east pink sandstone ledge, 30 yds past the cattle guard"*) + a Kid Scavenger Prompt |
| **🗺️ Google Maps Link** | One-tap Google Maps link (`https://www.google.com/maps/search/?api=1&query={lat},{lng}`). **Do NOT include Apple Maps links.** |

*See [references/constraints-and-safety.md](./references/constraints-and-safety.md) for clearance, daylight, and kid trail matrices.*

---

## Step 3: Mile-by-Mile Offline Odometer Log

For any backcountry or unpaved corridor, include a cumulative odometer table:
- **Mile 0.0 Reset Point:** Highway exit ramp, cattle guard, or pavement end.
- **Cumulative Dashboard Miles:** Show both cumulative miles and interval delta miles (`+3.8 mi`).
- **Every Option, Turn Junction, Restroom, and Signal Checkpoint:** Clearly marked in sequence through pavement return.

---

## Step 4: iPhone + Android Proof Offline HTML Web App

Deliver a standalone `.html` file (`<destination>-family-guide.html`) engineered to work on **both Android (Chrome/Files) and iPhone (Safari, Files Quick Look, and offline mode)**:

### Critical iOS / iPhone Compatibility Rules:
1. **NEVER Hide Content Behind JS-Only `display: none` Tabs:**
   - iOS `Files` / *Quick Look* completely disables `<script>` tags when previewing local `.html` files. If a section has `style="display:none"`, iPhone users can never see it.
   - Instead, render all sections (Intervals 1, 2, 3, Odometer Log, Packlist) in a single scrollable page using **sticky anchor jump-pills (`href="#interval-1"`)** and native HTML5 **`<details open>` / `<details>`** accordions, which work 100% natively on iPhones even with JavaScript disabled!
2. **Never Use Implicit `event.target` in Inline Handlers:**
   - Always pass `this` explicitly (e.g., `onchange="toggleOption('opt-a', this)"`) so strict WebKit/Safari contexts never fail.
3. **100% Base64-Embedded Photos (`data:image/jpeg;base64,...`):**
   - External `<img src="https://...">` URLs break as soon as cell service drops. Resize photos to ~400px (`~35–55 KB` JPEG) and embed them directly as Base64 data URIs so images load instantly with 0 bars of service.
4. **Interactive Day & Time-Budget Calculator:**
   - Let users check/toggle which Options (`A`, `B`, `C`...) they plan to hit (plus 1-tap preset buttons like *Relaxed Highlights*, *Full Explorer*, *Express*) and dynamically calculate total drive + stop hours and estimated highway return time.
5. **Google Maps Only:**
   - Include a header button for the **Full Multi-Stop Route in Google Maps** (`https://www.google.com/maps/dir/...`) and a single Google Maps pin button per stop.

Use the updated template at:
[templates/field-guide-template.html](./templates/field-guide-template.html)
