# BUSY Bar Setup Guide

Connect a BUSY Bar so FiestaBoard shows your pages on it.

## Overview

**What it does:** your pages appear on the bar's front screen, and step aside when you start a busy session.

**Prerequisites:**

- A BUSY Bar with firmware 1.3.1 or later, on the same network as FiestaBoard
- FiestaBoard 10.3.0 or later

## Quick Setup

1. **Turn on access.** Connect the bar to a computer by USB and open `http://10.0.4.20`. On the **Network** tab, turn on **HTTP API access** and set a password. Use one you use nowhere else: FiestaBoard talks to the bar over plain HTTP, so the password crosses your network unencrypted.
2. **Install.** In FiestaBoard, open **Displays → Marketplace** and paste this repository's URL under **Bring your own display**.
3. **Add the bar.** Choose **Displays → Add a display → BUSY Bar**, then **Find my bar**. Enter the password and press **Test connection**.
4. **Show a page.** Assign a page to the new display.

To find the address yourself, look on the bar under **Settings → Wi-Fi → your network → View IP Address**. Reserve that address in your router so it does not change.

## Configuration Reference

See [Configuration](../README.md#configuration) in the README.

## Troubleshooting

| Problem | What to do |
|---|---|
| Find my bar finds nothing | Type the address. If you opened FiestaBoard at `localhost`, enter your network too, for example `192.168.1.0/24` |
| "HTTP API access is turned off" | Do step 1 |
| "did not accept the password" | Enter the password from step 1, not your BUSY account password |
| The page is not showing | End the busy session or close the app on the bar, then wait 30 seconds |
| Pages keep coming back after you dismiss them | Turn off **Restore automatically** for the display |
| "Not contacted" in a development setup | Add the bar's address to `FIESTABOARD_OUTPUTS_ALLOW_HOSTS` |
