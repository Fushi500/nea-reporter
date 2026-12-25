# Néa Reporter in Blood

## Goal, in Darius's words (24 Dec 2026)

> "Nu imi pasa ca nu ne ajuta, vreau sa fie portat ambele pe blood. Layer cure, ecran comun, fleet, nea-reporter."

> "direct c , nu imi pasa de react , nu imi pasa sa fie neaparat o aplicatie, e important doar sa fie cat mai rapida si eficienta."

> "a da si tot ui ul e garbage , poti sa il regandesti tu complet, fara nicio limitare si daca exista chestii care sunt gen trebuie sa faci neaparat x sau neaparat asa uita de ele"

> "arata mai bine doar ca nu inteleg nimic din el ca nu sunt specialist , putem sa avem si o interfata mai simpla cu date si pentru mine un pleb care nu stie la ce se uita ?" (25 Dec 2026)

> "dai idea generala la thread ul principal ca vreau si un "simple" mode cu ui care arata datele vizual si animatii interesante." (25 Dec 2026)

"C" was the offer he picked: everything in Blood, including the SD card, the reports and printing, without a smaller Mac-only version first.

- **What decides between two ways of doing something: which one is faster and uses less.** Measure both, don't argue.
- React can go. The form is free: a window or a page.
- The old look is gone too: layout, navigation, fonts, photo and wording. `DESIGN.md`, `PRODUCT.md` and `.impeccable` describe the React version and bind nothing here. Start from what someone wants to know in the morning.
- The Python version keeps working until he says otherwise. It is also the reference for every number.

## Rules that don't move

- **The device is medical and only ever read.** The commands allowed are exactly `ALLOWED_READ_OPCODES` in `ingest/nea_ingest/sefam_ble.py`. A test compares the two lists. Never send a write, prescription, clock or erase command.
- **His therapy data is private.** It stays on his devices. Never in commits, reports, screenshots, prompts to other models or web requests. This repository is public. Tests use only generated recordings.
- **Same numbers as Python** on the same generated input before anything is replaced. A test that does not read Python's own result does not prove this.
- `~/nea-reporter` on the Mac is in use. Don't change or delete it.
- The Bluetooth sync runs on the Mac, from a normal app or Terminal, not over SSH.
- Everything is Blood, in the version pinned in `workspace.blood`. The exceptions are what a browser or Apple's Bluetooth cannot take in Blood. Keep them small and say why in the file.
- Wrap builds, tests and measurements with `~/fleet/bin/fleet-run --build|--light -- <command>`.

## The simple screen

It opens first, in Romanian, for someone who is not a specialist. The detailed screen stays behind "Vreau toate detaliile".

- The night is seen, not read. One verdict, three things (mask worn, breathing, air let out), the last seven nights.
- Movement comes only from the night's data and explains it. No libraries. No CPU once it has ended or while the page is hidden. With reduced motion the finished picture is there at once.
- Marks: under 5 events an hour, over 4 hours of wear, leaks by the device's own marking. The rules and their tests are in `blood/app/src/verdict.blood`.
- No diagnosis, no advice to change the pressure. Over the limit several nights in a row: "arată-i medicului", with the doctor's sheet.
- Never "ai dormit": the device only knows how long the mask was worn. No abbreviations. Missing data is called missing, never good.
- His nights come over Bluetooth: figures by the minute, no airflow and no length for a stop. Never invent one.
