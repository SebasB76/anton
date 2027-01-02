// What Anton needs from WhatsApp to be a member of any group, added to Hermes' bridge next to /send-url-button:
//
// GET /anton/group/:id   the group's subject and participants, each with its phone, LID and admin flag.
// A synthetic event on the bridge's queue when someone adds Anton to a group (mediaType anton_added) or removes it
//   (anton_removed), so the plugin greets the group with no one having to call Anton. Another (anton_admins) when an
//   admin is made or removed, so the plugin reads the group's admins again.
// The recent messages a group admin shares with a new member (WhatsApp's «share chat history» when adding someone):
//   they arrive as a messageHistoryBundle, an encrypted file like any media. Decoded here into a JSON list
//   [{ts, sender, name, text}] and handed over as a anton_history event whose body ends with that file's path.
//   WhatsApp sends the bundle only to devices that declared supportGroupHistory when they were linked, so the
//   companion props are patched before pairing (only a device linked with this bridge running gets them).
import { getUrlFromDirectPath, hkdf, normalizeMessageContent, proto } from '@whiskeysockets/baileys';
import { createDecipheriv, createHash, createHmac } from 'crypto';
import { mkdirSync, writeFileSync } from 'fs';
import path from 'path';
import protobuf from 'protobufjs/minimal.js';
import { inflateSync } from 'zlib';

const encodeProps = proto.DeviceProps.encode.bind(proto.DeviceProps);
proto.DeviceProps.encode = (props, writer) => {
  if (props?.historySyncConfig) props.historySyncConfig.supportGroupHistory = true;
  return encodeProps(props, writer);
};

const sha256 = (data) => createHash('sha256').update(data).digest();

async function downloadBundle(bundle) {
  const res = await fetch(getUrlFromDirectPath(bundle.directPath), { headers: { Origin: 'https://web.whatsapp.com' } });
  if (!res.ok) throw new Error(`download answered ${res.status}`);
  const file = Buffer.from(await res.arrayBuffer());
  if (bundle.fileEncSha256?.length && !sha256(file).equals(Buffer.from(bundle.fileEncSha256))) {
    throw new Error(`the download (${file.length} bytes) does not match the bundle`);
  }
  const body = file.subarray(0, -10);
  const keys = Buffer.from(hkdf(Buffer.from(bundle.mediaKey), 112, { info: 'Group History' }));
  const iv = keys.subarray(0, 16);
  const signed = createHmac('sha256', keys.subarray(48, 80)).update(Buffer.concat([iv, body])).digest().subarray(0, 10);
  if (!signed.equals(file.subarray(-10))) throw new Error(`its MAC does not match (${file.length} bytes)`);
  const decipher = createDecipheriv('aes-256-cbc', keys.subarray(16, 48), iv);
  return Buffer.concat([decipher.update(body), decipher.final()]);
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

// The bundle's plaintext is a deflated list: fields 1, 3, 4 and 5 are messages, field 2 holds more of them in its own
// field 1.
function decodeBundle(buffer) {
  const plain = inflateSync(buffer);
  const infos = [];
  const read = (bytes, fields) => {
    const reader = protobuf.Reader.create(bytes);
    while (reader.pos < reader.len) {
      const tag = reader.uint32();
      const field = tag >>> 3;
      if ((tag & 7) !== 2) reader.skipType(tag & 7);
      else if (fields.has(field)) infos.push(proto.WebMessageInfo.decode(reader.bytes()));
      else if (field === 2 && fields.size > 1) read(reader.bytes(), new Set([1]));
      else reader.skip(reader.uint32());
    }
  };
  read(plain, new Set([1, 3, 4, 5]));
  const items = infos.map((w) => ({
    ts: Number(w.messageTimestamp?.low ?? w.messageTimestamp ?? 0),
    sender: w.key?.participant || w.participant || '',
    name: w.pushName || '',
    text: textOf(normalizeMessageContent(w.message)),
  })).filter((item) => item.text);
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

  let notice = { chatId: '', at: 0 };
  const groupOf = (msg, bundle) => {
    const direct = [msg.key.remoteJid, bundle.contextInfo?.remoteJid].find((jid) => String(jid || '').endsWith('@g.us'));
    if (direct) return direct;
    const since = Date.now() - 15 * 60 * 1000;
    return notice.at > since ? notice.chatId : '';
  };

  async function onBundle(sock, msg, bundle) {
    const chatId = groupOf(msg, bundle);
    console.log(`[anton] group history bundle from ${msg.key.remoteJid} for ${chatId || 'no group'}: `
      + JSON.stringify(bundle.messageHistoryMetadata || {}));
    if (!chatId) return;
    try {
      const decoded = decodeBundle(await downloadBundle(bundle));
      const mine = ownIds(sock);
      const items = decoded.items.filter((item) => !mine.has(bareId(item.sender)));
      const { plain } = decoded;
      mkdirSync(outDir, { recursive: true });
      const file = path.join(outDir, `${bareId(chatId)}-${Date.now()}.json`);
      writeFileSync(file, JSON.stringify(items));
      if (!items.length) writeFileSync(`${file}.raw`, plain);
      console.log(`[anton] group history bundle for ${bareId(chatId)}: ${items.length} messages `
        + `(${plain.length} bytes)`);
      enqueue({ chatId, senderId: msg.key.participant || msg.key.remoteJid || '', mediaType: 'anton_history',
                body: `[anton history] ${file}` });
    } catch (err) {
      console.warn(`[anton] could not read a group history bundle: ${err.message}`);
    }
  }

  function attach(sock) {
    const sendMessage = sock.sendMessage.bind(sock);
    sock.sendMessage = (jid, content, ...rest) => sendMessage(
      jid, content?.text && content.linkPreview === undefined ? { ...content, linkPreview: null } : content, ...rest);
    sock.ev.on('group-participants.update', ({ id, author, authorPn, participants, action }) => {
      if (action === 'promote' || action === 'demote') {
        enqueue({ chatId: id, senderId: authorPn || author || '', mediaType: 'anton_admins', body: '[anton admins]' });
        return;
      }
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
          if (String(chatId).endsWith('@g.us')) notice = { chatId, at: Date.now() };
          console.log(`[anton] group history notice in ${chatId}: `
            + JSON.stringify(m.messageHistoryNotice.messageHistoryMetadata || {}));
        }
        if (m.messageHistoryBundle) onBundle(sock, msg, m.messageHistoryBundle);
        if (msg.messageStubType === proto.WebMessageInfo.StubType.CIPHERTEXT) {
          console.warn(`[anton] could not decrypt a message in ${msg.key.remoteJid} from `
            + `${msg.key.participant || msg.key.remoteJid}: ${(msg.messageStubParameters || []).join(' ')}`);
          if (String(msg.key.remoteJid).endsWith('@g.us') && !msg.key.fromMe) {
            enqueue({ chatId: msg.key.remoteJid, messageId: msg.key.id, mediaType: 'anton_gap', body: '[anton gap]',
                      senderId: [msg.key.participantAlt, msg.key.participant].find(
                        (id) => String(id || '').endsWith('@s.whatsapp.net')) || msg.key.participant || '',
                      senderName: msg.pushName || '',
                      timestamp: Number(msg.messageTimestamp?.low ?? msg.messageTimestamp ?? 0) });
          }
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
        isCommunity: !!meta.isCommunity,
        isCommunityAnnounce: !!meta.isCommunityAnnounce,
        announce: !!meta.announce,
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
