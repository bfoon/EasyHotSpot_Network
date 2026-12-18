'use strict';
const { contextBridge, ipcRenderer } = require('electron');

const on = (ch) => (fn) => {
  const h = (_e, d) => fn(d);
  ipcRenderer.on(ch, h);
  return () => ipcRenderer.removeListener(ch, h);
};

contextBridge.exposeInMainWorld('ehs', {
  neighbours: () => ipcRenderer.invoke('discovery:list'),
  ask: () => ipcRenderer.invoke('discovery:ask'),
  sweep: (range) => ipcRenderer.invoke('discovery:sweep', range),
  localNetworks: () => ipcRenderer.invoke('net:local'),
  settings: () => ipcRenderer.invoke('settings:get'),
  setSettings: (s) => ipcRenderer.invoke('settings:set', s),
  boxes: () => ipcRenderer.invoke('boxes:list'),
  saveBox: (rec) => ipcRenderer.invoke('boxes:save', rec),
  removeBox: (key) => ipcRenderer.invoke('boxes:remove', key),
  connect: (req) => ipcRenderer.invoke('connect', req),
  trustNew: (host, key) => ipcRenderer.invoke('trust:new', { host, key }),
  openExternal: (url) => ipcRenderer.invoke('open:external', url),
  info: () => ipcRenderer.invoke('app:info'),
  onBox: on('discovery:box'),
  onDiscoveryError: on('discovery:error'),
  onSweep: on('sweep:progress'),
  onStatus: on('status'),
});
