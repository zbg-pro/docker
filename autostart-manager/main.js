const { app, BrowserWindow, ipcMain, dialog } = require('electron');
const path = require('node:path');
const { makeTasks } = require('./lib/tasks');

let tasks;

function registerIpc() {
  ipcMain.handle('tasks:list', () => tasks.list());

  ipcMain.handle('dialog:chooseScript', async () => {
    const r = await dialog.showOpenDialog({
      title: '选择要开机运行的脚本',
      filters: [
        { name: 'Shell 脚本', extensions: ['sh', 'command'] },
        { name: '所有文件', extensions: ['*'] },
      ],
      properties: ['openFile'],
    });
    return r.canceled || !r.filePaths.length ? null : r.filePaths[0];
  });

  ipcMain.handle('tasks:add', (_e, payload) => tasks.add(payload));
  ipcMain.handle('tasks:remove', (_e, name) => tasks.remove(name));
  ipcMain.handle('tasks:toggle', (_e, name, enabled) => tasks.toggle(name, enabled));
  ipcMain.handle('tasks:run', (_e, name) => tasks.runNow(name));
  ipcMain.handle('tasks:log', (_e, name, lines) => tasks.getLog(name, lines));
}

function createWindow() {
  const win = new BrowserWindow({
    width: 780,
    height: 600,
    title: '开机自启动管家',
    webPreferences: {
      preload: path.join(__dirname, 'preload.js'),
      contextIsolation: true,
      nodeIntegration: false,
    },
  });
  win.loadFile(path.join(__dirname, 'renderer', 'index.html'));
}

app.whenReady().then(async () => {
  tasks = makeTasks();
  await tasks.syncOnStartup();
  registerIpc();
  createWindow();
});

app.on('window-all-closed', () => app.quit());
