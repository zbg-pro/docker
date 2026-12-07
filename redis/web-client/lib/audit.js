const fs = require('node:fs/promises');
const path = require('node:path');

function createAudit(filePath) {
  return {
    async record(entry) {
      await fs.mkdir(path.dirname(filePath), { recursive: true });
      const row = { time: new Date().toISOString(), ...entry };
      await fs.appendFile(filePath, `${JSON.stringify(row)}\n`, 'utf8');
    },
  };
}

module.exports = { createAudit };
