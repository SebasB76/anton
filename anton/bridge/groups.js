// What Anton needs from WhatsApp to be a member of any group, added to Hermes' bridge next to /send-url-button:
//
// GET /anton/group/:id   the group's subject and participants, each with its phone, LID and admin flag.
// A synthetic event on the bridge's queue when someone adds Anton to a group (mediaType anton_added) or removes it
//   (anton_removed), so the plugin greets the group with no one having to call Anton.
// The recent messages a group admin shares with a new member (WhatsApp's «share chat history» when adding someone):
//   they arrive as a messageHistoryBundle, an encrypted file like any media. Decoded here into a JSON list
//   [{ts, sender, name, text}] and handed over as a anton_history event whose body ends with that file's path.
//   WhatsApp sends the bundle only to devices that declared supportGroupHistory when they were linked, so the
//   companion props are patched before pairing (only a device linked with this bridge running gets them).
import { getUrlFromDirectPath, hkdf, normalizeMessageContent, proto } from '@whiskeysockets/baileys';
import { createDecipheriv, createHash, createHmac } from 'crypto';
import { mkdirSync, writeFileSync } from 'fs';
import path from 'path';
import { inflateSync } from 'zlib';

const encodeProps = proto.DeviceProps.encode.bind(proto.DeviceProps);
proto.DeviceProps.encode = (props, writer) => {
  if (props?.historySyncConfig) props.historySyncConfig.supportGroupHistory = true;
  return encodeProps(props, writer);
};

const KEY_NAMES = ['History', 'Document', 'Message History', 'App State', 'Image', 'Video', 'Audio'];
const sha256 = (data) => createHash('sha256').update(data).digest();

async function downloadBundle(bundle) {
  const res = await fetch(getUrlFromDirectPath(bundle.directPath), { headers: { Origin: 'https://web.whatsapp.com' } });
  if (!res.ok) throw new Error(`download answered ${res.status}`);
  const file = Buffer.from(await res.arrayBuffer());
  const body = file.subarray(0, -10);
  const mac = file.subarray(-10);
  const mediaKey = typeof bundle.mediaKey === 'string' ? Buffer.from(bundle.mediaKey, 'base64') : Buffer.from(bundle.mediaKey);
  for (const name of KEY_NAMES) {
    const keys = Buffer.from(hkdf(mediaKey, 112, { info: `WhatsApp ${name} Keys` }));
    const iv = keys.subarray(0, 16);
    const signed = createHmac('sha256', keys.subarray(48, 80)).update(Buffer.concat([iv, body])).digest().subarray(0, 10);
    if (!signed.equals(mac)) continue;
    const decipher = createDecipheriv('aes-256-cbc', keys.subarray(16, 48), iv);
    return { plain: Buffer.concat([decipher.update(body), decipher.final()]), keys: name };
  }
  const intact = bundle.fileEncSha256 ? sha256(file).equals(Buffer.from(bundle.fileEncSha256)) : 'unknown';
  throw new Error(`no media key fits (${file.length} bytes, download intact: ${intact})`);
}

const bareId = (jid) => String(jid || '').replace(/[:@].*$/, '');

function textOf(message) {
  const m = message || {};
  return m.conversation || m.extendedTextMessage?.text || m.imageMessage?.caption || m.videoMessage?.caption
    || m.documentMessage?.caption || m.documentWithCaptionMessage?.message?.documentMessage?.caption
    || (m.imageMessage && '[foto]') || (m.videoMessage && '[video]') || (m.audioMessage && '[audio]')
    || (m.documentMessage && `[archivo: ${m.documentMessage.fileName || ''}]`) || (m.stickerMessage && '[sticker]')
    || (m.pollCreationMessage && `[encuesta] ${m.pollCreationMessage.name || ''}`)
    || (m.pollCreationMessageV3 && `[encuesta] ${m.pollCreationMessageV3.name || ''}`) || '';
}

// The bundle's plaintext, decompressed when it is: a HistorySync like the one a linked device gets at pairing, or a
// bare list of messages. Whatever does not decode is kept raw next to it, to read by hand.
function decodeBundle(buffer) {
  let plain = buffer;
  try { plain = inflateSync(buffer); } catch {}
  const items = [];
  const push = (info) => {
    const w = info?.message ? info : info?.message?.message ? info.message : null;
    if (!w) return;
    const text = textOf(w.message);
    if (!text) return;
    items.push({
      ts: Number(w.messageTimestamp?.low ?? w.messageTimestamp ?? 0),
      sender: w.key?.participant || w.participant || '',
      name: w.pushName || '',
      text,
    });
  };
  try {
    const sync = proto.HistorySync.decode(plain);
    for (const conv of sync.conversations || []) for (const m of conv.messages || []) push(m.message || m);
  } catch {}
  if (!items.length) {
    try {
      const conv = proto.Conversation.decode(plain);
      for (const m of conv.messages || []) push(m.message || m);
    } catch {}
  }
  return { items, plain };
}

export function registerGroups(app, { getSock, messageQueue, maxQueue, sessionDir }) {
  const outDir = path.join(sessionDir, '..', 'anton-history');
  const seen = new WeakSet();
  const enqueue = (event) => {
    messageQueue.push({
      messageId: `anton:${event.mediaType}:${Date.now()}`, senderName: '', chatName: event.chatId.replace(/@.*/, ''),
      isGroup: true, hasMedia: false, mime: '', fileName: '', mediaUrls: [], mentionedIds: [], quotedMessageId: '',
      quotedParticipant: '', quotedRemoteJid: '', quotedText: '', hasQuotedMessage: false, botIds: [],
      timestamp: Math.floor(Date.now() / 1000), ...event,
    });
    if (messageQueue.length > maxQueue) messageQueue.shift();
  };
  const ownIds = (sock) => new Set([bareId(sock.user?.id), bareId(sock.user?.lid)].filter(Boolean));

  const notices = [];
  const groupOf = (msg, bundle) => {
    const direct = [msg.key.remoteJid, bundle.contextInfo?.remoteJid].find((jid) => String(jid || '').endsWith('@g.us'));
    if (direct) return direct;
    const since = Date.now() - 15 * 60 * 1000;
    return notices.filter((n) => n.at > since).pop()?.chatId || '';
  };

  async function onBundle(sock, msg, bundle) {
    const chatId = groupOf(msg, bundle);
    console.log(`[anton] group history bundle from ${msg.key.remoteJid} for ${chatId || 'no group'}: `
      + JSON.stringify(bundle.messageHistoryMetadata || {}));
    if (!chatId) return;
    try {
      const downloaded = await downloadBundle(bundle);
      const { items, plain } = decodeBundle(downloaded.plain);
      mkdirSync(outDir, { recursive: true });
      const file = path.join(outDir, `${bareId(chatId)}-${Date.now()}.json`);
      writeFileSync(file, JSON.stringify(items));
      if (!items.length) writeFileSync(`${file}.raw`, plain);
      console.log(`[anton] group history bundle for ${bareId(chatId)}: ${items.length} messages `
        + `(${downloaded.keys} keys, ${plain.length} bytes)`);
      enqueue({ chatId, senderId: msg.key.participant || msg.key.remoteJid || '', mediaType: 'anton_history',
                body: `[anton history] ${file}` });
    } catch (err) {
      console.warn(`[anton] could not read a group history bundle: ${err.message}`);
    }
  }

  function attach(sock) {
    sock.ev.on('group-participants.update', ({ id, author, authorPn, participants, action }) => {
      const mine = ownIds(sock);
      const ids = (participants || []).flatMap((p) => (typeof p === 'string' ? [p] : [p.id, p.phoneNumber, p.lid]));
      if (!ids.some((p) => mine.has(bareId(p)))) return;
      if (action === 'add' || action === 'remove') {
        enqueue({ chatId: id, senderId: authorPn || author || '', mediaType: action === 'add' ? 'anton_added' : 'anton_removed',
                  body: `[anton ${action === 'add' ? 'added' : 'removed'}]` });
      }
    });
    sock.ev.on('groups.upsert', (groups) => {
      for (const g of groups || []) {
        enqueue({ chatId: g.id, senderId: g.authorPn || g.author || '', mediaType: 'anton_added', body: '[anton added]' });
      }
    });
    sock.ev.on('messages.upsert', ({ messages }) => {
      for (const msg of messages || []) {
        const m = normalizeMessageContent(msg.message) || {};
        if (m.messageHistoryNotice) {
          const chatId = msg.key.remoteJid;
          if (String(chatId).endsWith('@g.us')) notices.push({ chatId, at: Date.now() });
          console.log(`[anton] group history notice in ${chatId}: `
            + JSON.stringify(m.messageHistoryNotice.messageHistoryMetadata || {}));
        }
        if (m.messageHistoryBundle) onBundle(sock, msg, m.messageHistoryBundle);
        if (msg.messageStubType === proto.WebMessageInfo.StubType.CIPHERTEXT) {
          console.warn(`[anton] could not decrypt a message in ${msg.key.remoteJid} from `
            + `${msg.key.participant || msg.key.remoteJid}: ${(msg.messageStubParameters || []).join(' ')}`);
        }
      }
    });
  }

  setInterval(() => {
    const sock = getSock();
    if (sock && !seen.has(sock)) {
      seen.add(sock);
      attach(sock);
    }
  }, 500);

  app.get('/anton/group/:id', async (req, res) => {
    const sock = getSock();
    if (!sock || !req.params.id.endsWith('@g.us')) return res.status(404).json({ error: 'group' });
    try {
      const meta = await sock.groupMetadata(req.params.id);
      res.json({
        subject: meta.subject || '',
        description: meta.desc || '',
        participants: (meta.participants || []).map((p) => ({
          id: p.id, phone: p.phoneNumber || (String(p.id).endsWith('@s.whatsapp.net') ? p.id : ''),
          lid: p.lid || (String(p.id).endsWith('@lid') ? p.id : ''), admin: !!p.admin,
        })),
      });
    } catch (err) {
      res.status(500).json({ error: err.message });
    }
  });
}
