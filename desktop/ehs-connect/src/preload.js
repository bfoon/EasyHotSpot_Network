'use strict';
const { contextBridge, ipcRenderer } = require('electron');
const ask = (ch) => (a) => ipcRenderer.invoke(ch, a), on = (ch) => (f) => { ipcRenderer.on(ch, (_e, d) => f(d)); };
contextBridge.exposeInMainWorld('ehs', {
  ...Object.fromEntries(['near', 'look', 'sweep', 'known', 'open', 'again', 'shut', 'forget', 'order', 'settings', 'browser', 'watch'].map((k) => [k, ask(k)])),
  onBox: on('box'), onUp: on('up'), onMoved: on('moved'), onKey: on('key'), onSweep: on('sweep'),
});
