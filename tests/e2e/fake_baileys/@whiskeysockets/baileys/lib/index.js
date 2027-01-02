import fs from 'node:fs';
import path from 'node:path';

export const DisconnectReason = { loggedOut: 401, restartRequired: 515 };
export const Browsers = { ubuntu: (browser) => ['Ubuntu', browser, '22.04'] };
export const proto = {
  DeviceProps: { encode: () => null },
  WebMessageInfo: { StubType: { CIPHERTEXT: 2 } },
};
export const normalizeMessageContent = (message) => message;
export const getUrlFromDirectPath = (directPath) => directPath;
export const hkdf = () => Buffer.alloc(112);

export async function fetchLatestBaileysVersion() {
  return { version: [2, 3000, 0] };
}

export async function useMultiFileAuthState(dir) {
  const file = path.join(dir, 'creds.json');
  const creds = fs.existsSync(file) ? JSON.parse(fs.readFileSync(file, 'utf8')) : { registered: false };
  const saveCreds = () => fs.writeFileSync(file, JSON.stringify(creds));
  saveCreds();
  return { state: { creds, dir }, saveCreds };
}

export function makeWASocket({ auth }) {
  const handlers = {};
  const emit = (name, data) => (handlers[name] || []).forEach((handler) => handler(data));
  const typedOnPhone = path.join(auth.dir, 'typed-on-phone');
  let code = '';
  setTimeout(() => emit('connection.update', { qr: 'stand-in-qr' }), 50);
  const phone = setInterval(() => {
    if (!code || !fs.existsSync(typedOnPhone) || fs.readFileSync(typedOnPhone, 'utf8').trim() !== code) return;
    clearInterval(phone);
    Object.assign(auth.creds, { me: { id: '593970000077:1@s.whatsapp.net' }, registered: true });
    emit('creds.update', {});
    emit('connection.update', { connection: 'open' });
  }, 100);
  return {
    ev: { on: (name, handler) => (handlers[name] ||= []).push(handler) },
    requestPairingCode: async (number, wanted) => {
      code = wanted;
      return wanted;
    },
  };
}
