'use strict';
const { contextBridge, ipcRenderer } = require('electron');
const ask = (ch) => (a) => ipcRenderer.invoke(ch, a), on = (ch) => (f) => { ipcRenderer.on(ch, (_e, d) => f(d)); };
contextBridge.exposeInMainWorld('ehs', {
  ...Object.fromEntries(['near', 'look', 'known', 'open', 'again', 'switch', 'state', 'data', 'keep', 'folder', 'sync', 'signout', 'settings', 'tabs', 'closing', 'closed', 'show', 'browser', 'ready', 'knock'].map((k) => [k, ask(k)])),
  onBox: on('box'), onState: on('state'), onTab: on('tab'), onKey: on('key'), onToast: on('toast'), onDone: on('done'), onEmpty: on('empty'), onGo: on('go'), platform: process.platform,
});
