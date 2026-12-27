const SERVER = "__SERVER__";
const KEY = "__KEY__";
const OTHER_SENDERS = "__SENDERS__";

function connect() {
  ScriptApp.getProjectTriggers().forEach((trigger) => ScriptApp.deleteTrigger(trigger));
  PropertiesService.getScriptProperties().deleteAllProperties();
  ScriptApp.newTrigger("forwardBankNotices").timeBased().everyMinutes(5).create();
  forwardBankNotices();
  console.log("Conectado. Anton ya lee los avisos de tu banco. Puedes cerrar esta pestaña.");
}

const BANKS = ["bancobolivariano", "bancodelaustro", "bancodelpacifico", "bancoguayaquil", "bancointernacional", "bancomachala",
  "bancopichincha", "bankard", "bolivariano", "deuna", "deunaapp", "dinersclub", "peigo", "pichincha", "produbanco",
  "tarjetasbancopichincha"];
const BANK_ADDRESS = new RegExp(`@([\\w-]+\\.)*(${BANKS.join("|")})\\.(com|com\\.ec|fin\\.ec|ec|app)$`, "i");
const ONE_TIME_CODE = /\b(c[oó]digo|clave|token|pin|otp)\b(([^.,;]|\.\d){0,100}?\bes\b\s*:?|[^.,;:]{0,40}:)\s*\d{4,8}\b/i;
const CODE_ON_ITS_OWN = /\b(c[oó]digo|clave|token|pin|otp)\b[^\n.]{0,40}\n\d(\s?\d){3,7}(\n|$)/i;
const CODE_IN_SUBJECT = /\b(c[oó]digos?|claves?|token|otp|contrase[nñ]a)\b/i;
const NOT_A_SECRET = /c[oó]digo\s+(de\s+)?(autorizaci[oó]n|transacci[oó]n|comercio|referencia|operaci[oó]n|qr)/gi;
const DAY = 24 * 60 * 60 * 1000;
const FIRST_DAYS = 120;
const THREADS_PER_PAGE = 25;
const NOTICES_PER_POST = 20;
const LONGEST_RUN = 4 * 60 * 1000;

function forwardBankNotices() {
  const lock = LockService.getScriptLock();
  if (!lock.tryLock(0)) return;
  const memory = PropertiesService.getScriptProperties();
  const started = Date.now();
  const since = Number(memory.getProperty("since")) || started - FIRST_DAYS * DAY;
  const sent = JSON.parse(memory.getProperty("sent") || "[]");
  const others = OTHER_SENDERS.split(",").map((address) => address.trim().toLowerCase()).filter(Boolean);
  const senders = [...BANKS.flatMap((bank) => [bank, `${bank}.com`]), ...others];
  const search = `from:(${senders.join(" OR ")}) after:${Math.floor(since / 1000)}`;
  let page = Number(memory.getProperty("page")) || 0;
  let again = [];
  let done = false;
  while (!done && Date.now() - started < LONGEST_RUN) {
    const threads = GmailApp.search(search, page, THREADS_PER_PAGE);
    const messages = threads.flatMap((thread) => thread.getMessages())
      .filter((message) => message.getDate().getTime() >= since && !sent.includes(message.getId()))
      .filter((message) => isFromBank(message, others));
    done = threads.length < THREADS_PER_PAGE;
    const notices = messages.filter((message) => !hasOneTimeCode(message));
    again = again.concat(postAll(notices, done, messages.length - notices.length));
    sent.push(...messages.map((message) => message.getId()));
    memory.setProperty("sent", JSON.stringify(sent.slice(-400)));
    page = done ? 0 : page + THREADS_PER_PAGE;
    memory.setProperty("page", String(page));
  }
  if (done) memory.setProperty("since", String(started - DAY));
  const asked = again.map((id) => GmailApp.getMessageById(id)).filter((message) => message && !hasOneTimeCode(message));
  if (asked.length) postAll(asked, done, 0);
  lock.releaseLock();
}

function isFromBank(message, others) {
  const from = message.getFrom();
  const address = (from.match(/<([^<>]+)>\s*$/) || [null, from])[1].trim().toLowerCase();
  return BANK_ADDRESS.test(address) || others.includes(address);
}

function hasOneTimeCode(message) {
  const subject = message.getSubject().replace(NOT_A_SECRET, " ");
  const body = message.getBody().replace(/<(style|script|title)\b[\s\S]*?<\/\1>|<!--[\s\S]*?-->/gi, " ").replace(/\s+/g, " ");
  const lines = `${subject}\n${body.replace(/<[^>]*>/g, "\n").replace(/&nbsp;|&zwnj;/g, " ")}`
    .replace(/ *\n\s*/g, "\n").replace(NOT_A_SECRET, " ");
  return CODE_IN_SUBJECT.test(subject) || CODE_ON_ITS_OWN.test(lines) || ONE_TIME_CODE.test(lines.replace(/\s+/g, " "));
}

function asNotice(message) {
  return {
    id: message.getId(),
    at: message.getDate().getTime(),
    subject: message.getSubject(),
    body: message.getBody()
      .replace(/<(style|script|head|title)\b[\s\S]*?<\/\1>/gi, " ")
      .replace(/<!--[\s\S]*?-->/g, " ")
      .replace(/<(\/?[a-z][a-z0-9]*)\b[^>]*>/gi, "<$1>")
      .slice(0, 20000),
  };
}

function postAll(messages, done, skipped) {
  const again = [];
  for (let first = 0; first === 0 || first < messages.length; first += NOTICES_PER_POST) {
    const isLast = first + NOTICES_PER_POST >= messages.length;
    const mails = messages.slice(first, first + NOTICES_PER_POST).map(asNotice);
    again.push(...post(mails, done && isLast, isLast ? skipped : 0).again);
  }
  return again;
}

function post(mails, done, skipped) {
  const response = UrlFetchApp.fetch(SERVER, {
    method: "post",
    contentType: "application/json",
    headers: { Authorization: `Bearer ${KEY}` },
    payload: JSON.stringify({ mails, done, skipped }),
    muteHttpExceptions: true,
  });
  if (response.getResponseCode() === 410) {
    ScriptApp.getProjectTriggers().forEach((trigger) => ScriptApp.deleteTrigger(trigger));
    throw new Error("Anton ya no lleva estas cuentas: este código se apagó. Pídele un enlace nuevo en tu grupo.");
  }
  if (response.getResponseCode() !== 200) throw new Error("Anton no respondió. Lo intento otra vez en 5 minutos.");
  return JSON.parse(response.getContentText());
}
