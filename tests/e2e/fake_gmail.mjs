import { spawnSync } from "node:child_process";
import { existsSync, readFileSync, writeFileSync } from "node:fs";
import vm from "node:vm";

const [, , programFile, mailboxFile, stateFile, server, entry] = process.argv;
const state = existsSync(stateFile) ? JSON.parse(readFileSync(stateFile, "utf8")) : { properties: {}, triggers: [], posts: [] };
const mailbox = JSON.parse(readFileSync(mailboxFile, "utf8")).map((mail) => ({
  getId: () => mail.id,
  getDate: () => new Date(mail.at),
  getFrom: () => mail.from,
  getSubject: () => mail.subject,
  getBody: () => mail.body,
}));
const FETCH = `const [url, options] = JSON.parse(require("fs").readFileSync(0, "utf8"));
fetch(url, options).then(async (r) => process.stdout.write(JSON.stringify([r.status, await r.text()])));`;

const google = {
  console,
  GmailApp: {
    search(query, start, size) {
      const names = query.match(/from:\(([^)]*)\)/)[1].toLowerCase().split(" or ");
      const after = Number(query.match(/after:(\d+)/)[1]) * 1000;
      const threads = new Map();
      for (const message of mailbox.filter((m) => m.getDate().getTime() >= after && names.some((name) => m.getFrom().toLowerCase().includes(name)))) {
        threads.set(message.getSubject(), [...(threads.get(message.getSubject()) || []), message]);
      }
      return [...threads.values()].slice(start, start + size).map((messages) => ({ getMessages: () => messages }));
    },
    getMessageById: (id) => mailbox.find((message) => message.getId() === id) || null,
  },
  PropertiesService: { getScriptProperties: () => ({
    getProperty: (name) => state.properties[name] ?? null,
    setProperty(name, value) {
      if (value.length > 9000) throw new Error("Argument too large: value");
      state.properties[name] = value;
    },
    deleteAllProperties: () => { state.properties = {}; },
  }) },
  LockService: { getScriptLock: () => ({ tryLock: () => true, releaseLock() {} }) },
  ScriptApp: {
    getProjectTriggers: () => [...state.triggers],
    deleteTrigger: (trigger) => { state.triggers = state.triggers.filter((each) => each !== trigger); },
    newTrigger: (name) => ({ timeBased: () => ({ everyMinutes: (minutes) => ({ create: () => state.triggers.push({ name, minutes }) }) }) }),
  },
  UrlFetchApp: { fetch(url, { method, headers, contentType, payload }) {
    state.posts.push(...JSON.parse(payload).mails.map((mail) => mail.id));
    const target = new URL(url);
    const options = { method: method.toUpperCase(), headers: { ...headers, "Content-Type": contentType }, body: payload };
    const done = spawnSync(process.execPath, ["-e", FETCH], { input: JSON.stringify([server + target.pathname, options]), encoding: "utf8" });
    const [status, text] = JSON.parse(done.stdout);
    return { getResponseCode: () => status, getContentText: () => text };
  } },
};
try {
  vm.runInNewContext(`${readFileSync(programFile, "utf8")}\n${entry}();`, google);
} catch (error) {
  console.log(error.message);
}
writeFileSync(stateFile, JSON.stringify(state));
