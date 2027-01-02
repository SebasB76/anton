// Hermes' WhatsApp bridge plus Anton's /send-url-button route and what it needs in groups (groups.js). anton/setup.py
// copies this file, url_button.js and groups.js next to Hermes' bridge.js and points whatsapp.bridge_script here;
// each start rebuilds the bridge from the bridge.js on disk, so a Hermes update reaches Anton at the next restart.
// Without its anchor (bridge.js changed shape) it runs bridge.js untouched: pages go as plain links.
import { readFileSync, writeFileSync } from 'fs';

const ANCHOR = '\n// Health check\n';
const ONE_VOTE_PER_OPTION = 'const dedupeId = `poll:${pollId}:${senderId}:';
const ONE_VOTE_PER_PERSON_AND_OPTION = 'const dedupeId = `poll:${pollId}:'
  + '${(aggregation || []).flatMap((option) => option.voters || [])[0] || senderId}:';
let source = readFileSync(new URL('./bridge.js', import.meta.url), 'utf8');
if (source.includes(ONE_VOTE_PER_OPTION)) source = source.replace(ONE_VOTE_PER_OPTION, () => ONE_VOTE_PER_PERSON_AND_OPTION);
else console.warn('[anton] bridge.js counts votes another way: check that two people can pick the same option');
const POLL = "app.get('/messages', (req, res) => {";
const HELD_POLL = "app.get('/messages', waitForMessages(messageQueue), (req, res) => {";
if (source.includes(POLL)) source = source.replace(POLL, () => HELD_POLL);
else console.warn('[anton] bridge.js answers /messages another way: messages wait for the next poll');
const DOWNLOAD = 'downloadMedia: async (mediaMsg) =>';
const NO_STICKERS = 'downloadMedia: getMessageContent(msg).stickerMessage ? null : async (mediaMsg) =>';
if (source.includes(DOWNLOAD)) source = source.replace(DOWNLOAD, () => NO_STICKERS);
else console.warn('[anton] bridge.js downloads media another way: stickers are downloaded too');
const firstImport = source.indexOf('\nimport ');

if (source.includes(ANCHOR) && firstImport !== -1) {
  const register = 'registerUrlButton(app, { getSock: () => sock, isConnected: () => !!sock && connectionState === '
    + "'connected', enqueueSend, trackSentMessageId, messageStore, timeoutMs: SEND_TIMEOUT_MS });\n"
    + 'registerGroups(app, { getSock: () => sock, messageQueue, maxQueue: MAX_QUEUE_SIZE, sessionDir: SESSION_DIR });\n'
    + 'registerProfile(app, { getSock: () => sock });\n'
    + 'registerModeration(app, { getSock: () => sock, isConnected: () => !!sock && connectionState === '
    + "'connected', enqueueSend, messageStore });\n";
  const patched = `${source.slice(0, firstImport)}\nimport { registerUrlButton } from './url_button.js';`
    + `\nimport { registerGroups } from './groups.js';`
    + `\nimport { waitForMessages } from './long_poll.js';`
    + `\nimport { registerProfile } from './profile.js';`
    + `\nimport { registerModeration } from './moderation.js';`
    + source.slice(firstImport).replace(ANCHOR, `\n${register}${ANCHOR}`);
  const generated = new URL('./bridge.anton.generated.js', import.meta.url);
  writeFileSync(generated, patched);
  await import(generated.href);
} else {
  console.warn('[anton] bridge.js has no anchor for /send-url-button: running it unchanged');
  await import(new URL('./bridge.js', import.meta.url).href);
}
