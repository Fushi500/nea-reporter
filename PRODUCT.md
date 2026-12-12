# Néa Reporter

<!-- impeccable:product-schema 1 -->

## Platform

web

## Users

The person using a SEFAM Néa Auto wants to check their own recordings and prepare a summary to take to an appointment.

## Product Purpose

Give someone a quick way to review the last recorded night, compare it with a longer period and locate specific readings from the device. Keep dates and the source of each reading clear.

## Operating Context

The app runs locally on a personal computer in a browser or a Linux desktop web app. One library belongs to one person. Bluetooth and SD imports may overlap. The most recent recorded night can be days or weeks before today.

## Capabilities and Constraints

- Read recordings over Bluetooth, from SD cards and ez Share, from archived captures, or from exported reports. Preserve the read-only device protocol.
- Bluetooth has minute readings. SD cards can have detailed airflow signals. Summary files may have no individual sessions or event logs.
- Keep generated examples separate from personal data. Do not send recordings to external services or check them into source control.
- Preserve custom dates, nightly notes, zoomable waveforms, printable reports, CSV export and explicit opt-in for printing personal notes.

## Evidence on Hand

The repository includes synthetic SD and Bluetooth generators, a local read-only demo API, sample screenshots, protocol notes and browser tests. Use only synthetic examples for public documentation.

## Product Principles

1. Show what was measured and when. Distinguish missing data from zero.
2. Keep the path from a summary to the source recording short.
3. Give descriptive comparisons without diagnoses, invented scores or treatment recommendations.
4. Let the user decide what to print or share.

## Accessibility & Inclusion

Preserve keyboard navigation, legible units, responsive layouts and alternatives to color-only indications.
