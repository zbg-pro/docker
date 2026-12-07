// UI 验证脚本：真实加载 renderer + preload + 真实 IPC，执行 showLog 检查日志抽屉
const { app, BrowserWindow, ipcMain } = require('electron');
const path = require('node:path');
const { makeTasks } = require('../lib/tasks');

app.whenReady().then(async () => {
  const tasks = makeTasks();
  ipcMain.handle('tasks:list', () => tasks.list());
  ipcMain.handle('tasks:log', (_e, name, lines) => tasks.getLog(name, lines));

  const win = new BrowserWindow({ show: false, webPreferences: {
    preload: path.join(__dirname, '..', 'preload.js'),
    contextIsolation: true,
    nodeIntegration: false,
  }});
  await win.loadFile(path.join(__dirname, '..', 'renderer', 'index.html'));
  const result = await win.webContents.executeJavaScript(`
    showLog('consul').then(() => {
      const d = document.querySelector('#log-drawer');
      return { display: getComputedStyle(d).display, text: d.textContent.slice(0, 50) };
    });
  `);
  console.log('VERIFY_RESULT:' + JSON.stringify(result));
  app.quit();
});
