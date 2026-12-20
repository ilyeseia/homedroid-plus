// Encrypted OmniRoute DB backup to Tele2Drive (WebDAV PUT), and the matching decrypt for a restore.
//   node t2d-backup.mjs loop <pid>          hourly while <pid> lives (started by homedroid-start.sh)
//   node t2d-backup.mjs once                one backup now
//   node t2d-backup.mjs decrypt <in> <out>  restore: Tele2Drive file -> storage.sqlite (stop OmniRoute first)
//   node t2d-backup.mjs selftest
// File format: "ORB1" | 12-byte IV | AES-256-GCM(gzip(sqlite snapshot)) | 16-byte tag.
import { createCipheriv, createDecipheriv, createHash, randomBytes } from "node:crypto";
import { readFileSync, writeFileSync, unlinkSync, existsSync } from "node:fs";
import { gzipSync, gunzipSync } from "node:zlib";

const DATA = process.env.DATA_DIR || "/var/lib/omniroute";
const DB = `${DATA}/storage.sqlite`;
const KEY_FILE = "/etc/omniroute/backup.key";
const TOKEN_FILE = "/etc/tele2drive/token";
const BASE = process.env.OMNIROUTE_BACKUP_BASE || "http://127.0.0.1:8098/backups/omniroute";
const INTERVAL_MS = Number(process.env.OMNIROUTE_BACKUP_INTERVAL_MS || 3600000); // hourly: each upload goes to Telegram
const MAGIC = Buffer.from("ORB1");

export function encrypt(plain, key) {
  const iv = randomBytes(12);
  const c = createCipheriv("aes-256-gcm", key, iv);
  const body = Buffer.concat([c.update(gzipSync(plain)), c.final()]);
  return Buffer.concat([MAGIC, iv, body, c.getAuthTag()]);
}

export function decrypt(blob, key) {
  if (!blob.subarray(0, 4).equals(MAGIC)) throw new Error("not an OmniRoute backup (bad magic)");
  const d = createDecipheriv("aes-256-gcm", key, blob.subarray(4, 16));
  d.setAuthTag(blob.subarray(blob.length - 16));
  return gunzipSync(Buffer.concat([d.update(blob.subarray(16, blob.length - 16)), d.final()]));
}

const readKey = () => Buffer.from(readFileSync(KEY_FILE, "utf8").trim(), "hex");
const log = (m) => console.log(`[t2d-backup] ${m}`);

let lastHash = null;
async function once() {
  if (!existsSync(DB)) return log(`no database yet at ${DB}`);
  const { default: Database } = await import("better-sqlite3");
  const tmp = `${DATA}/.t2d-snapshot.sqlite`;
  const db = new Database(DB, { readonly: true, fileMustExist: true });
  try { await db.backup(tmp); } finally { db.close(); }  // consistent snapshot while OmniRoute writes
  const plain = readFileSync(tmp);
  unlinkSync(tmp);
  const hash = createHash("sha256").update(plain).digest("hex");
  if (hash === lastHash) return log("unchanged since last upload, skipped");
  const auth = { Authorization: `Bearer ${readFileSync(TOKEN_FILE, "utf8").trim()}` };
  for (const dir of [BASE.slice(0, BASE.lastIndexOf("/")), BASE]) {
    await fetch(`${dir}/`, { method: "MKCOL", headers: auth }).catch(() => {}); // 405 = already there
  }
  const res = await fetch(`${BASE}/omniroute-db.enc`, { method: "PUT", headers: auth, body: encrypt(plain, readKey()) });
  if (!res.ok) throw new Error(`upload failed: HTTP ${res.status}`);
  lastHash = hash;
  log(`uploaded ${plain.length} bytes (encrypted) to ${BASE}/omniroute-db.enc`);
}

const alive = (pid) => { try { process.kill(pid, 0); return true; } catch { return false; } };
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const safeOnce = () => once().catch((e) => log(`backup failed: ${e.message}`));

const [cmd, a, b] = process.argv.slice(2);
if (cmd === "loop") {
  const pid = Number(a);
  log(`encrypted DB backup -> Tele2Drive (${BASE}), every ${INTERVAL_MS / 60000} min`);
  let next = Date.now() + 120000; // first one after OmniRoute has created/migrated its DB
  while (alive(pid)) {
    if (Date.now() >= next) { await safeOnce(); next = Date.now() + INTERVAL_MS; }
    await sleep(30000);
  }
} else if (cmd === "once") {
  await once();
} else if (cmd === "decrypt") {
  writeFileSync(b, decrypt(readFileSync(a), readKey()), { mode: 0o600 });
  log(`decrypted ${a} -> ${b}`);
} else if (cmd === "selftest") {
  const key = randomBytes(32), plain = randomBytes(5000);
  const blob = encrypt(plain, key);
  if (!decrypt(blob, key).equals(plain)) throw new Error("roundtrip mismatch");
  blob[20] ^= 1;
  let rejected = false;
  try { decrypt(blob, key); } catch { rejected = true; }
  if (!rejected) throw new Error("tampered backup was accepted");
  log("selftest ok");
} else {
  console.error("usage: node t2d-backup.mjs loop <pid> | once | decrypt <in> <out> | selftest");
  process.exit(2);
}
