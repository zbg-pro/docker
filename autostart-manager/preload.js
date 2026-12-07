const { contextBridge, ipcRenderer } = require('electron');

contextBridge.exposeInMainWorld('api', {
  list: () => ipcRenderer.invoke('tasks:list'),
  chooseScript: () => ipcRenderer.invoke('dialog:chooseScript'),
  add: (payload) => ipcRenderer.invoke('tasks:add', payload),
  remove: (name) => ipcRenderer.invoke('tasks:remove', name),
  toggle: (name, enabled) => ipcRenderer.invoke('tasks:toggle', name, enabled),
  run: (name) => ipcRenderer.invoke('tasks:run', name),
  getLog: (name, lines) => ipcRenderer.invoke('tasks:log', name, lines),
});
