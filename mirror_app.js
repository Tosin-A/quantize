/* Electron launcher for the MIRROR OS dashboard.
 *
 * Opens the Flask-served dashboard as a fullscreen desktop app:
 *   npm run mirror        (requires `python3 gcal_events.py` to be running)
 * Press Esc or Cmd+Q to quit.
 */

"use strict";

const { app, BrowserWindow, globalShortcut } = require("electron");

const DASHBOARD_URL = "http://127.0.0.1:5000/static/index.html";
const RETRY_MS = 3000;

function createWindow() {
  const win = new BrowserWindow({
    fullscreen: true,
    backgroundColor: "#151210", // matches --bg-deep, avoids white flash
    autoHideMenuBar: true,
    webPreferences: { contextIsolation: true },
  });

  win.loadURL(DASHBOARD_URL);

  // if Flask isn't up yet, keep retrying instead of showing an error page
  win.webContents.on("did-fail-load", () => {
    setTimeout(() => win.loadURL(DASHBOARD_URL), RETRY_MS);
  });

  return win;
}

app.whenReady().then(() => {
  createWindow();
  globalShortcut.register("Escape", () => app.quit());
});

app.on("window-all-closed", () => app.quit());
