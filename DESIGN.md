---
name: Néa Reporter
description: A dated record of nightly readings, session traces and printable summaries.
colors:
  ink: "#063e40"
  accent: "#096960"
  soft: "#e6f4ee"
  bar: "#21867f"
  bar-short: "#638d86"
  session: "#39867d"
  dawn: "#f5965d"
  night: "#052b31"
  ivory: "#fffaf1"
  mist: "#d3e4e0"
  fg: "#102f31"
  fg-2: "#304d50"
  muted: "#536e70"
  surface: "#f3f6f3"
  paper: "#ffffff"
  border: "#cddbd6"
  border-soft: "#dce5df"
typography:
  date:
    fontFamily: "Newsreader Variable, Georgia, serif"
    fontSize: "clamp(35px, 3.5vw, 49px)"
    fontWeight: 450
    lineHeight: 1.08
    letterSpacing: "-.03em"
  headline:
    fontFamily: "Newsreader Variable, Georgia, serif"
    fontSize: "clamp(30px, 3vw, 40px)"
    fontWeight: 510
    lineHeight: 1.25
    letterSpacing: "-.03em"
  reading:
    fontFamily: "DM Sans Variable, sans-serif"
    fontSize: "clamp(24px, 2.18vw, 31px)"
    fontWeight: 560
    lineHeight: 1.2
    letterSpacing: "-.025em"
  average:
    fontFamily: "DM Sans Variable, sans-serif"
    fontSize: "23px"
    fontWeight: 630
    lineHeight: 1.35
    letterSpacing: "-.025em"
  section:
    fontFamily: "DM Sans Variable, sans-serif"
    fontSize: "23px"
    fontWeight: 650
    lineHeight: 1.25
    letterSpacing: "-.035em"
  title:
    fontFamily: "DM Sans Variable, sans-serif"
    fontSize: "19px"
    fontWeight: 660
    lineHeight: 1.25
    letterSpacing: "-.035em"
  body:
    fontFamily: "DM Sans Variable, sans-serif"
    fontSize: "15px"
    fontWeight: 400
    lineHeight: 1.5
    letterSpacing: "-.012em"
  control:
    fontFamily: "DM Sans Variable, sans-serif"
    fontSize: "14px"
    fontWeight: 600
    lineHeight: 1.25
  helper:
    fontFamily: "DM Sans Variable, sans-serif"
    fontSize: "13px"
    fontWeight: 400
    lineHeight: 1.55
rounded:
  track: "4px"
  preset: "7px"
  field: "8px"
  button: "9px"
  group: "10px"
  summary: "12px"
  radius: "16px"
  circle: "50%"
spacing:
  icon: "8px"
  actions: "10px"
  fields: "12px"
  tracks: "16px"
  gap: "24px"
  inset: "clamp(18px, 2.2vw, 28px)"
components:
  button-primary:
    backgroundColor: "{colors.ink}"
    textColor: "{colors.paper}"
    typography: "{typography.control}"
    rounded: "{rounded.button}"
    padding: "0 15px"
  button-primary-hover:
    backgroundColor: "#084e49"
  button-secondary:
    backgroundColor: "{colors.paper}"
    textColor: "{colors.fg}"
    typography: "{typography.control}"
    rounded: "{rounded.button}"
    padding: "0 15px"
  button-secondary-hover:
    backgroundColor: "#f5faf7"
  button-night:
    backgroundColor: "#f5faf5"
    textColor: "#093638"
    typography: "{typography.control}"
    rounded: "{rounded.button}"
    padding: "0 18px"
  button-night-hover:
    backgroundColor: "#ffd8ae"
  button-sample:
    backgroundColor: "#073a40"
    textColor: "{colors.paper}"
    typography: "{typography.control}"
    rounded: "{rounded.button}"
    padding: "0 18px"
  button-sample-hover:
    backgroundColor: "#ffd8ae"
    textColor: "{colors.ink}"
  sample-chip:
    backgroundColor: "#ffecd2"
    textColor: "#613513"
    rounded: "{rounded.preset}"
    padding: "6px 8px"
  navigation:
    backgroundColor: "{colors.paper}"
    textColor: "{colors.muted}"
  navigation-current:
    textColor: "{colors.accent}"
  presets:
    backgroundColor: "#e2eae5"
    textColor: "{colors.muted}"
    rounded: "{rounded.group}"
    padding: "4px"
  preset-selected:
    backgroundColor: "{colors.ink}"
    textColor: "{colors.paper}"
    rounded: "{rounded.preset}"
  field:
    backgroundColor: "{colors.paper}"
    textColor: "{colors.fg}"
    rounded: "{rounded.field}"
    padding: "10px 12px"
  night-review:
    backgroundColor: "{colors.night}"
    textColor: "{colors.ivory}"
    rounded: "{rounded.radius}"
    padding: "clamp(28px, 3vw, 40px) clamp(30px, 3.25vw, 46px)"
  night-arrow:
    backgroundColor: "#052d3280"
    rounded: "{rounded.circle}"
    size: "35px"
  panel:
    backgroundColor: "{colors.paper}"
    rounded: "{rounded.radius}"
  session-track:
    backgroundColor: "#edf2ef"
    height: "12px"
    rounded: "{rounded.track}"
  trend-bar:
    backgroundColor: "{colors.bar}"
  trend-bar-short:
    backgroundColor: "{colors.bar-short}"
  trend-bar-selected:
    backgroundColor: "{colors.dawn}"
  report-summary:
    backgroundColor: "{colors.ink}"
    textColor: "{colors.paper}"
    rounded: "{rounded.summary}"
    padding: "22px"
---

# Design System: Néa Reporter

## Overview

**Creative North Star: "Alpine dawn almanac"**

The lake and mountains frame a single journal entry. The dark shore gives the date and readings a quiet background. Apricot light on the water reappears in the charts, where it helps the reader find the same night.

Below the landscape, thin rules divide white paper into rows and columns. A reader can scan down a column to compare nights or follow a row across to its source. The report keeps that alignment on paper.

**Key characteristics**

- One landscape with live text over the shaded shore.
- Serif dates and tabular figures with units on the same line.
- A selected date shared across the chart, legend and session times.
- Flat panels with fine borders and generous outside margins.

## Colors

Deep teal gives the controls and charts a common color. Pale green separates white panels, and apricot draws the eye to one night.

### Primary

- **Petroleum ink** fills primary buttons, selected periods and summary bands.
- **Teal** marks links, the current page and the active metric. **Soft mint** highlights the column under the pointer or keyboard focus.
- **Lake teal** fills nightly bars. **Muted teal** marks nights under four hours in the usage chart. **Sea green** marks the recorded intervals within each session row.

### Secondary

- **Apricot** connects the selected bar, legend key and session intervals. In the history table a small apricot dot beside the duration indicates use under four hours.
- **Night blue** backs the landscape. **Ivory** carries the date and measurements, with **mist** for labels and units.

### Neutral

- **Dark text**, **secondary text** and **muted text** distinguish values, supporting details and captions.
- **Mineral paper** surrounds **white** panels. Use the stronger border on inputs and the softer border between rows.

**The Selected Date Rule.** Outline the apricot marks in ink and place a small pointer above the selected bar. Show the date and value in the legend and bold the matching date in the session list.

## Typography

Newsreader sets the date, page titles and report heading. DM Sans carries the controls, tables and measurements. Both variable families load locally. Use tabular numerals for readings and a monospace face for waveform axes.

### Hierarchy

- **Date and headline** use closely spaced serif letters. In a range spanning years, show the year at 0.64em. Shorten the day and month on small screens.
- **Readings and averages** put the larger nightly value above the smaller period comparison. Set units in lighter, smaller type with normal tracking.
- **Section and title** distinguish the main trend and history sections from dialogs and smaller groups.
- **Body, control and helper** step down by one pixel per level. Keep the table headings and chart labels quieter than the readings.

**The Units Rule.** Keep a value and its unit together. If a column shares a unit, put it in the heading or repeat it beside each value.

## Layout

Center the page within 1200px and leave 4.5vw on each side until the width cap applies. Limit the report to 1010px. Use the shared inset for aligned panel edges and the larger gap between panels. Leave 8–12px between related controls.

- At 1050px and above, place the event list beside the waveforms. Below that width it follows the plots.
- At 1000px, reduce side margins to 24px and the panel gap to 15px. At 900px, move session times below the trend chart.
- At 800px, move navigation to its own row. At 760px, crop the landscape above a dark field for the date and readings.
- At 700px, stack report inputs and use two columns for facts. At 650px, the session picker also uses two columns for its readings.
- At 600px, use 15px side margins, 16px insets and 13px panel gaps. At 580px, arrange readings and metric buttons in two columns. Narrow history tables retain the date, usage, AHI and access to details.

## Elevation & Depth

Panels sit flat against the page. A shaded area in the landscape keeps text legible. The native dialog sits above a dark translucent backdrop with a 3px blur.

**Shadow Vocabulary**

- A chart tooltip carries a short shadow (`0 6px 16px #042c3026`).
- Import notifications and the drop overlay use a wider shadow (`0 8px 26px #252a4930`).
- A dialog casts the broadest shadow (`0 20px 70px #092d3533`).

**The Overlay Rule.** Reserve shadows for temporary layers. Use a one-pixel divider between related measurements.

## Shapes

Panels, dialogs and the landscape share the largest corner radius, reduced to 14px on phones. Buttons and fields have tighter corners. The round night arrows sit beside the date. Give bars rounded tops and a flat baseline. Round both ends of a session interval to show its start and finish.

## Components

### Navigation and periods

The current page and active metric share a 3px teal underline. Hover changes the label color. A filled segment marks the chosen period, with a separate calendar button for custom dates. The removable Sample data chip uses dark brown text on pale peach and deepens on hover.

### Actions and forms

Use the filled button for sync, save and print, and the bordered button for import and export. Over the landscape, the main action is light and warms on hover. The adjacent text action opens details. Disable unavailable actions and dim the arrow at each end of the record.

Keep labels above white inputs. Increase input text to 16px on phones. A dashed border marks the drop area, which turns mint during a drag. Rotate the trailing chevron when a source or device section opens. Explain invalid dates in a red message next to the fields and disable Apply dates until the range is valid.

Keyboard focus uses a teal 3px outline with a 3px offset. Switch to pale apricot on dark backgrounds. Waveform controls use a tighter 2px outline and offset. Respect reduced motion for button transitions, loading and the brief change of readings.

### Night and trends

Keep the session time and source below the date. Separate the four readings with thin vertical rules. Show the waveform action when a recording is available. For a summary alone, keep Night details available.

Each period average selects a chart. Hover or focus reveals the date and reading, and the left and right arrow keys move between bars. Show the four-hour reference as a dashed line on the usage chart. Session intervals share a local time axis and leave gaps between recordings.

### History, waveforms and print

History uses sortable headings and a date button in each row. Hover tints the row and emphasizes the date. A note icon marks saved text. Keep filters and CSV export with the table heading.

The waveform picker places the session and its readings on one dark band. Align the time axes of the tracks below it. Pair event colors with short labels, and highlight the selected event row in mint.

The report uses a serif heading, a 2px rule and a dark summary band. Label sample recordings directly below the title. Print on white with 13mm margins, a pale summary and a separate page for the nightly log. Hide editing controls and repeat column headings across pages.

## Do's and Don'ts

### Do

- **Do** show the source and date alongside the measurements.
- **Do** keep gaps visible between separate sessions.
- **Do** pair a selected color with a label, underline or change in weight.

### Don't

- **Don't** bake readings or dates into the landscape.
- **Don't** turn an unavailable reading into zero. Use a dash and an accessible label.
- **Don't** split a row of related readings into separate floating cards.
