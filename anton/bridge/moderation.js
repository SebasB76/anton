const ACK = 'CB:ack,class:message';
const PEOPLE = ['remove', 'add', 'promote', 'demote'];

const bareId = (jid) => String(jid || '').replace(/[:@].*$/, '');

class Refused extends Error {
  constructor(status) {
    super(`WhatsApp answered ${status}`);
    this.status = Number(status) || 0;
  }
}

async function messageKey(sock, messageStore, { chatId, target, author, mine }) {
  if (mine) return { remoteJid: chatId, id: target, fromMe: true };
  const seen = messageStore.get(target)?.key;
  if (seen?.remoteJid === chatId && seen.participant) {
    return { remoteJid: chatId, id: target, fromMe: false, participant: seen.participant };
  }
  const { participants } = await sock.groupMetadata(chatId);
  const member = participants.find((p) => [p.id, p.phoneNumber, p.lid].some((id) => id && bareId(id) === bareId(author)));
  return { remoteJid: chatId, id: target, fromMe: false, participant: member?.id || author };
}

async function revoke(sock, key, timeoutMs) {
  const answers = new Map();
  let check = () => {};
  const onAck = ({ attrs }) => {
    answers.set(attrs.id, attrs.error || '');
    check();
  };
  let timer;
  sock.ws.on(ACK, onAck);
  try {
    const sent = await sock.sendMessage(key.remoteJid, { delete: key });
    await new Promise((resolve, reject) => {
      timer = setTimeout(() => reject(new Error('no answer from WhatsApp')), timeoutMs);
      check = () => answers.has(sent.key.id) && resolve();
      check();
    });
    const error = answers.get(sent.key.id);
    if (error) throw new Refused(error);
  } finally {
    clearTimeout(timer);
    sock.ws.off(ACK, onAck);
  }
}

export function registerModeration(app, { getSock, isConnected, enqueueSend, messageStore, timeoutMs = 10000 }) {
  const run = async (sock, body) => {
    const { chatId, action, person, text } = body;
    if (action === 'delete') {
      const key = await messageKey(sock, messageStore, body);
      return enqueueSend(() => revoke(sock, key, timeoutMs));
    }
    if (action === 'subject') return sock.groupUpdateSubject(chatId, text);
    if (action === 'description') return sock.groupUpdateDescription(chatId, text);
    const [result] = await sock.groupParticipantsUpdate(chatId, [person], action);
    if (String(result?.status) !== '200') throw new Refused(result?.status);
  };

  app.post('/anton/moderate', async (req, res) => {
    const { chatId, action, target, person, text } = req.body || {};
    const complete = action === 'delete' ? target : PEOPLE.includes(action) ? person
      : ['subject', 'description'].includes(action) && text;
    if (!String(chatId).endsWith('@g.us') || !complete) return res.status(400).json({ error: 'chatId, action and its target' });
    if (!isConnected()) return res.status(503).json({ error: 'Not connected to WhatsApp' });
    try {
      await run(getSock(), req.body);
      res.json({ success: true });
    } catch (err) {
      const status = err.status || (typeof err.data === 'number' ? err.data : 0);
      console.warn(`[anton] ${action} in ${chatId}: ${err.message}`);
      if (status) res.json({ success: false, status, error: err.message });
      else res.status(504).json({ error: err.message });
    }
  });
}
