import crypto from "crypto";
import express from "express";
import fs from "fs";
import path from "path";
import { fileURLToPath } from "url";
import pino from "pino";
import QRCode from "qrcode";
import makeWASocket, {
  Browsers,
  DisconnectReason,
  downloadMediaMessage,
  extractMessageContent,
  fetchLatestBaileysVersion,
  fetchLatestWaWebVersion,
  useMultiFileAuthState,
  jidNormalizedUser,
} from "@whiskeysockets/baileys";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const PORT = Number(process.env.WA_BRIDGE_PORT || 5055);
const FLASK_WEBHOOK = process.env.CONTACTSHUB_WEBHOOK || "http://127.0.0.1:5050/api/wa-bridge/webhook";
const BRIDGE_SECRET = String(process.env.WA_BRIDGE_SECRET || "").trim();
const AUTH_DIR = process.env.WA_BRIDGE_AUTH_DIR || path.join(__dirname, "auth_info");
const MEDIA_DIR = String(process.env.WA_MEDIA_DIR || "").trim();
const DEFAULT_COUNTRY_CODE = String(process.env.WA_DEFAULT_COUNTRY_CODE || "228").replace(/\D+/g, "") || "228";

const logger = pino({ level: "warn" });
const app = express();
app.use(express.json({ limit: "16mb" }));

// Block DNS rebinding & enforce shared Bearer token
const ALLOWED_HOSTS = new Set([`127.0.0.1:${PORT}`, `localhost:${PORT}`, "127.0.0.1", "localhost"]);
app.use((req, res, next) => {
  const host = String(req.headers.host || "").toLowerCase();
  if (!ALLOWED_HOSTS.has(host)) {
    return res.status(403).json({ error: "Host non autorisé." });
  }
  if (BRIDGE_SECRET) {
    const auth = String(req.headers.authorization || "");
    const expected = `Bearer ${BRIDGE_SECRET}`;
    const aBuf = Buffer.from(auth);
    const eBuf = Buffer.from(expected);
    if (aBuf.length !== eBuf.length || !crypto.timingSafeEqual(aBuf, eBuf)) {
      return res.status(401).json({ error: "Authentification bridge invalide." });
    }
  }
  next();
});

let sock = null;
let connectionState = "disconnected"; // disconnected | connecting | qr | pairing | connected
let currentQrDataUrl = null;
let currentPairingCode = null;   // formatted "ABCD-1234"
let currentPairingRaw = null;    // raw "ABCD1234"
let currentPairingPhone = null;  // "+22890123456"
let pairingRequestedAt = 0;
let pendingPairingDigits = null;
let pendingPairingWaiters = [];
let lastError = null;

function formatPairingCode(raw) {
  const clean = String(raw || "").replace(/[^a-zA-Z0-9]/g, "").toUpperCase();
  if (clean.length === 8) return `${clean.slice(0, 4)}-${clean.slice(4)}`;
  return clean;
}

function clearPairingState() {
  currentPairingCode = null;
  currentPairingRaw = null;
  currentPairingPhone = null;
  pairingRequestedAt = 0;
  pendingPairingDigits = null;
}

function resolvePairingWaiters(val) {
  const waiters = pendingPairingWaiters.splice(0, pendingPairingWaiters.length);
  for (const w of waiters) {
    clearTimeout(w.timer);
    w.resolve(val);
  }
}

function rejectPairingWaiters(err) {
  const waiters = pendingPairingWaiters.splice(0, pendingPairingWaiters.length);
  for (const w of waiters) {
    clearTimeout(w.timer);
    w.reject(err);
  }
}

async function triggerPendingPairingCode() {
  if (!pendingPairingDigits || !sock || sock.authState?.creds?.registered) return;
  const digits = pendingPairingDigits;
  pendingPairingDigits = null;
  try {
    const rawCode = await sock.requestPairingCode(digits);
    const formatted = formatPairingCode(rawCode);
    currentPairingRaw = String(rawCode || "").replace(/[^a-zA-Z0-9]/g, "").toUpperCase();
    currentPairingCode = formatted;
    currentPairingPhone = `+${digits}`;
    pairingRequestedAt = Date.now();
    connectionState = "pairing";
    lastError = null;
    resolvePairingWaiters({
      ok: true,
      code: currentPairingCode,
      rawCode: currentPairingRaw,
      phone: currentPairingPhone,
      state: "pairing",
    });
  } catch (err) {
    const msg = String(err?.message || err || "Échec de génération du code d'appairage.");
    lastError = msg;
    rejectPairingWaiters(new Error(msg));
  }
}
let meInfo = null;
let isStarting = false;
let reconnectTimer = null;
let consecutiveFailures = 0;
let consecutive401 = 0;
let sessionResetRetried = false;
let manualLogout = false;
let shuttingDown = false;
let httpServer = null;

const CREDS_PATH = path.join(AUTH_DIR, "creds.json");
const CREDS_BACKUP_PATH = path.join(AUTH_DIR, "creds.backup.json");

// In-memory store for synced WhatsApp contacts, chats, messages, and LID -> PN resolution
const contactsMap = new Map(); // jid -> { jid, phone, name, notify }
const messagesMap = new Map(); // jid -> Array<{ id, jid, phone, fromMe, body, timestamp, pushName, type }>
const lidToPnMap = new Map();  // lidJid (@lid) -> phoneJid (@s.whatsapp.net)
const pnToLidMap = new Map();  // phoneJid (@s.whatsapp.net) -> lidJid (@lid)
const verifiedJidCache = new Map(); // phoneDigits -> { jid, lid, exists, ts }
const pendingLidMessages = new Map(); // lidJid (@lid) -> Array<{ id, lidJid, fromMe, body, timestamp, pushName }>
const LID_MAP_FILE = path.join(AUTH_DIR, "lid_map.json");
const syncStats = {
  receivedUpsert: 0,
  storedCount: 0,
  droppedNoPhone: 0,
  droppedNoBody: 0,
  webhookOkCount: 0,
  webhookFailCount: 0,
  lastWebhookError: null,
  lastSendError: null,
};

function loadLidMap() {
  try {
    if (fs.existsSync(LID_MAP_FILE)) {
      const obj = JSON.parse(fs.readFileSync(LID_MAP_FILE, "utf8"));
      for (const [k, v] of Object.entries(obj || {})) {
        if (k && v) {
          lidToPnMap.set(k, v);
          pnToLidMap.set(v, k);
        }
      }
    }
  } catch {}
}

let lidSaveTimer = null;
function scheduleSaveLidMap() {
  if (lidSaveTimer) return;
  lidSaveTimer = setTimeout(() => {
    lidSaveTimer = null;
    try {
      fs.mkdirSync(AUTH_DIR, { recursive: true });
      fs.writeFileSync(LID_MAP_FILE, JSON.stringify(Object.fromEntries(lidToPnMap)), "utf8");
    } catch {}
  }, 1500);
}

function enqueuePendingLidMessage(lid, entry) {
  if (!lid || !entry) return;
  if (!pendingLidMessages.has(lid) && pendingLidMessages.size >= 200) {
    const oldestKey = pendingLidMessages.keys().next().value;
    if (oldestKey) pendingLidMessages.delete(oldestKey);
  }
  const list = pendingLidMessages.get(lid) || [];
  if (!list.some((x) => x.id === entry.id)) {
    list.push(entry);
    if (list.length > 50) list.splice(0, list.length - 50);
    pendingLidMessages.set(lid, list);
  }
}

function registerLidMapping(lidRaw, pnRaw) {
  if (!lidRaw || !pnRaw) return;
  const lid = jidNormalizedUser(String(lidRaw));
  const pn = String(pnRaw).includes("@") ? jidNormalizedUser(String(pnRaw)) : phoneToJid(pnRaw);
  if (lid.endsWith("@lid") && pn.endsWith("@s.whatsapp.net")) {
    pnToLidMap.set(pn, lid);
    const changed = lidToPnMap.get(lid) !== pn;
    if (changed) {
      lidToPnMap.set(lid, pn);
      scheduleSaveLidMap();
      // Migrate any previously stored @lid messages/contact under the real phone JID
      if (messagesMap.has(lid)) {
        const oldMsgs = messagesMap.get(lid) || [];
        const targetArr = messagesMap.get(pn) || [];
        const realPhone = jidToPhone(pn);
        for (const m of oldMsgs) {
          m.jid = pn;
          m.phone = realPhone;
          if (!targetArr.some((x) => x.id === m.id)) targetArr.push(m);
        }
        targetArr.sort((a, b) => a.timestamp - b.timestamp);
        messagesMap.set(pn, targetArr.slice(-200));
        messagesMap.delete(lid);
      }
      if (contactsMap.has(lid)) {
        const oldC = contactsMap.get(lid);
        const curC = contactsMap.get(pn) || { jid: pn, phone: jidToPhone(pn), name: "", notify: "" };
        contactsMap.set(pn, {
          jid: pn,
          phone: jidToPhone(pn),
          name: curC.name || oldC.name || "",
          notify: curC.notify || oldC.notify || "",
        });
        contactsMap.delete(lid);
      }
    }
    if (pendingLidMessages.has(lid)) {
      const pending = pendingLidMessages.get(lid) || [];
      pendingLidMessages.delete(lid);
      const realPhone = jidToPhone(pn);
      if (realPhone && pending.length) {
        const migrated = [];
        for (const pMsg of pending) {
          const norm = {
            id: pMsg.id,
            jid: pn,
            phone: realPhone,
            fromMe: Boolean(pMsg.fromMe),
            body: pMsg.body,
            timestamp: pMsg.timestamp,
            pushName: pMsg.pushName || "",
          };
          storeMessage(norm);
          migrated.push(norm);
        }
        if (migrated.length) {
          notifyFlask({ event: "messages", messages: migrated });
        }
      }
    }
  }
}

function harvestChatLid(ch) {
  if (!ch) return;
  const cid = String(ch.id || "");
  const lid = String(ch.lidJid || "");
  const pn = String(ch.pnJid || "");
  if (lid && cid.endsWith("@s.whatsapp.net")) registerLidMapping(lid, cid);
  if (cid.endsWith("@lid") && pn) registerLidMapping(cid, pn);
  if (lid && pn) registerLidMapping(lid, pn);
}

function resolveJid(rawJid, altJid = "") {
  if (!rawJid || typeof rawJid !== "string") return "";
  const norm = jidNormalizedUser(rawJid);
  if (altJid && typeof altJid === "string") {
    const normAlt = jidNormalizedUser(altJid);
    if (norm.endsWith("@lid") && normAlt.endsWith("@s.whatsapp.net")) {
      registerLidMapping(norm, normAlt);
      return normAlt;
    }
    if (normAlt.endsWith("@lid") && norm.endsWith("@s.whatsapp.net")) {
      registerLidMapping(normAlt, norm);
      return norm;
    }
  }
  if (norm.endsWith("@lid") && lidToPnMap.has(norm)) {
    return lidToPnMap.get(norm);
  }
  return norm;
}

function jidToPhone(jid) {
  if (!jid || typeof jid !== "string") return "";
  if (jid.endsWith("@g.us") || jid === "status@broadcast" || jid.endsWith("@newsletter")) return "";
  const resolved = resolveJid(jid);
  // Never turn an unresolved WhatsApp @lid privacy ID into a fake phone number!
  if (resolved.endsWith("@lid")) return "";
  const user = resolved.split("@")[0].split(":")[0];
  const digits = user.replace(/\D+/g, "");
  return digits.length >= 6 && digits.length <= 15 ? `+${digits}` : "";
}

function extractPrimaryDigits(phone) {
  const raw = String(phone || "").trim();
  if (!raw) return "";
  const parts = raw.split(/[\/,;|\\\r\n]+/).map((s) => s.trim()).filter(Boolean);
  let chosen = parts[0] || raw;
  if (parts.length > 1) {
    const validPart = parts.find((p) => p.replace(/\D+/g, "").length >= 7);
    if (validPart) chosen = validPart;
  }
  let digits = chosen.replace(/\D+/g, "");
  if (digits.startsWith("00")) digits = digits.slice(2);
  if (digits.length === 8 && ["2", "7", "9"].includes(digits[0])) {
    digits = `${DEFAULT_COUNTRY_CODE}${digits}`;
  }
  if (digits.length < 7 || digits.length > 15) return "";
  return digits;
}

function phoneToJid(phone) {
  const digits = extractPrimaryDigits(phone);
  if (!digits) return "";
  return `${digits}@s.whatsapp.net`;
}

function resolveTargetJid(rawJid, rawPhone) {
  const pnJid = phoneToJid(rawPhone);
  const cleanedRaw = String(rawJid || "").trim();
  if (cleanedRaw.endsWith("@g.us")) {
    return jidNormalizedUser(cleanedRaw);
  }
  if (pnJid) {
    // Still register any accompanying @lid <-> pn mapping for future sends
    if (cleanedRaw.endsWith("@lid")) {
      registerLidMapping(cleanedRaw, pnJid);
    }
    return pnJid;
  }
  if (cleanedRaw) {
    if (cleanedRaw.endsWith("@lid")) {
      const mapped = lidToPnMap.get(jidNormalizedUser(cleanedRaw));
      return mapped || jidNormalizedUser(cleanedRaw);
    }
    const userPart = cleanedRaw.split("@")[0].split(":")[0];
    const reNorm = phoneToJid(userPart);
    if (reNorm) return reNorm;
  }
  return "";
}

async function resolveVerifiedTarget(rawJid, rawPhone) {
  const targetJid = resolveTargetJid(rawJid, rawPhone);
  if (!targetJid) {
    return { ok: false, error: "Numéro de téléphone invalide pour WhatsApp (vérifiez l'indicatif pays, ex: +228...)." };
  }
  if (targetJid.endsWith("@g.us")) {
    return { ok: true, jid: targetJid, lid: "" };
  }
  if (targetJid.endsWith("@lid")) {
    return { ok: true, jid: lidToPnMap.get(targetJid) || targetJid, lid: targetJid };
  }
  const digits = targetJid.split("@")[0].split(":")[0];
  let cached = verifiedJidCache.get(digits);
  const now = Date.now();
  if (cached && now - cached.ts < 10 * 60 * 1000) {
    if (!cached.exists) {
      return { ok: false, error: `Le numéro +${digits} n'est pas enregistré sur WhatsApp. Vérifiez le numéro ou son indicatif pays.` };
    }
    return { ok: true, jid: cached.jid || targetJid, lid: cached.lid || pnToLidMap.get(targetJid) || "" };
  }
  let fallbackLid = pnToLidMap.get(targetJid) || (String(rawJid || "").endsWith("@lid") ? jidNormalizedUser(String(rawJid)) : "");
  let resolvedJid = targetJid;
  if (sock && typeof sock.onWhatsApp === "function") {
    try {
      const res = await Promise.race([
        sock.onWhatsApp(digits),
        new Promise((_, reject) => setTimeout(() => reject(new Error("onWhatsApp_timeout")), 6000)),
      ]);
      if (Array.isArray(res)) {
        const hit = res.find((r) => r && r.exists);
        if (!hit) {
          if (verifiedJidCache.size >= 500) verifiedJidCache.delete(verifiedJidCache.keys().next().value);
          verifiedJidCache.set(digits, { exists: false, jid: targetJid, lid: "", ts: now });
          return { ok: false, error: `Le numéro +${digits} n'est pas enregistré sur WhatsApp. Vérifiez le numéro ou son indicatif pays.` };
        }
        if (hit.jid) resolvedJid = jidNormalizedUser(hit.jid);
        if (hit.lid) {
          fallbackLid = jidNormalizedUser(hit.lid);
          registerLidMapping(fallbackLid, resolvedJid);
        }
        if (verifiedJidCache.size >= 500) verifiedJidCache.delete(verifiedJidCache.keys().next().value);
        verifiedJidCache.set(digits, { exists: true, jid: resolvedJid, lid: fallbackLid, ts: now });
      }
    } catch {}
  }
  return { ok: true, jid: resolvedJid, lid: fallbackLid };
}

function clearRecipientSessions(jids) {
  try {
    if (!fs.existsSync(AUTH_DIR)) return 0;
    const users = new Set();
    for (const j of jids || []) {
      const u = String(j || "").split("@")[0].split(":")[0].replace(/\D+/g, "");
      if (u) users.add(u);
    }
    if (!users.size) return 0;
    let removed = 0;
    for (const f of fs.readdirSync(AUTH_DIR)) {
      if (!f.startsWith("session-")) continue;
      for (const u of users) {
        if (f.includes(`-${u}.`) || f.includes(`-${u}_`) || f.startsWith(`session-${u}`)) {
          try {
            fs.unlinkSync(path.join(AUTH_DIR, f));
            removed += 1;
          } catch {}
          break;
        }
      }
    }
    return removed;
  } catch {
    return 0;
  }
}

function isBadRequestError(err) {
  const msg = String(err?.message || err || "").toLowerCase();
  const code = Number(err?.output?.statusCode ?? err?.data ?? 0);
  return msg.includes("bad-request") || msg.includes("bad request") || code === 400;
}

async function sendWithRecovery(targetInfo, msgPayload, rawContext = {}) {
  const primaryJid = targetInfo.jid;
  const fallbackLid = targetInfo.lid || pnToLidMap.get(primaryJid) || "";
  try {
    const sent = await sock.sendMessage(primaryJid, msgPayload);
    return { sent, usedJid: primaryJid };
  } catch (err1) {
    const detail1 = {
      primaryJid,
      fallbackLid,
      rawJid: rawContext.rawJid || "",
      rawPhone: rawContext.rawPhone || "",
      err: String(err1?.message || err1),
      statusCode: err1?.output?.statusCode ?? err1?.data ?? null,
    };
    syncStats.lastSendError = `${detail1.err} (jid=${primaryJid})`;
    console.error("[WA-Bridge] sendMessage error:", JSON.stringify(detail1));
    if (!isBadRequestError(err1)) {
      throw err1;
    }

    // Retry 1: try mapped @lid JID if WhatsApp requires LID routing for this contact
    let lidToTry = fallbackLid;
    if (!lidToTry && primaryJid.endsWith("@s.whatsapp.net") && typeof sock.onWhatsApp === "function") {
      try {
        const res = await sock.onWhatsApp(primaryJid.split("@")[0]);
        const hit = Array.isArray(res) ? res.find((r) => r && r.exists && r.lid) : null;
        if (hit?.lid) {
          lidToTry = jidNormalizedUser(hit.lid);
          registerLidMapping(lidToTry, primaryJid);
        }
      } catch {}
    }
    if (lidToTry && lidToTry !== primaryJid) {
      try {
        const sent = await sock.sendMessage(lidToTry, msgPayload);
        return { sent, usedJid: lidToTry };
      } catch (errLid) {
        console.error("[WA-Bridge] sendMessage LID retry error:", String(errLid?.message || errLid));
      }
    }

    // Retry 2: clear corrupted Signal session files for this recipient only (never creds.json) and retry
    const cleared = clearRecipientSessions([primaryJid, lidToTry]);
    if (cleared > 0) {
      try {
        const sent = await sock.sendMessage(primaryJid, msgPayload);
        return { sent, usedJid: primaryJid };
      } catch (err2) {
        console.error("[WA-Bridge] sendMessage post-session-clear error:", String(err2?.message || err2));
        if (lidToTry && lidToTry !== primaryJid) {
          const sent = await sock.sendMessage(lidToTry, msgPayload);
          return { sent, usedJid: lidToTry };
        }
        throw err2;
      }
    }
    throw err1;
  }
}

function saveMediaBuffer(buf, mimetype, prefix = "wa_in") {
  if (!MEDIA_DIR || !buf || !buf.length || buf.length > 5 * 1024 * 1024) {
    return null;
  }
  const mt = String(mimetype || "").toLowerCase();
  let ext = ".bin";
  let mtype = "document";
  if (mt.includes("jpeg") || mt.includes("jpg")) { ext = ".jpg"; mtype = "image"; }
  else if (mt.includes("png")) { ext = ".png"; mtype = "image"; }
  else if (mt.includes("webp")) { ext = ".webp"; mtype = "image"; }
  else if (mt.includes("pdf")) { ext = ".pdf"; mtype = "document"; }
  else if (mt.includes("ogg")) { ext = ".ogg"; mtype = "audio"; }
  else if (mt.includes("mpeg") || mt.includes("mp3")) { ext = ".mp3"; mtype = "audio"; }
  else if (mt.includes("audio") || mt.includes("opus")) { ext = ".ogg"; mtype = "audio"; }
  else if (mt.includes("mp4")) { ext = ".mp4"; mtype = "document"; }
  else if (mt.includes("word") || mt.includes("docx")) { ext = ".docx"; mtype = "document"; }
  else if (mt.includes("sheet") || mt.includes("xlsx")) { ext = ".xlsx"; mtype = "document"; }
  try {
    fs.mkdirSync(MEDIA_DIR, { recursive: true });
    const fname = `${prefix}_${Date.now()}_${crypto.randomBytes(4).toString("hex")}${ext}`;
    fs.writeFileSync(path.join(MEDIA_DIR, fname), buf);
    return { media_url: `/uploads/${fname}`, media_type: mtype };
  } catch {
    return null;
  }
}

async function tryDownloadIncomingMedia(msg) {
  if (!MEDIA_DIR || !sock || !msg?.message) return null;
  let m = msg.message;
  if (m.deviceSentMessage?.message) m = m.deviceSentMessage.message;
  try { m = extractMessageContent(m) || m; } catch {}
  if (!m) return null;
  let mediaObj = null;
  if (m.imageMessage) mediaObj = m.imageMessage;
  else if (m.audioMessage) mediaObj = m.audioMessage;
  else if (m.documentMessage) mediaObj = m.documentMessage;
  if (!mediaObj) return null;
  const fsize = Number(mediaObj.fileLength?.low ?? mediaObj.fileLength ?? 0);
  if (fsize > 5 * 1024 * 1024) return null;
  try {
    const buf = await downloadMediaMessage(msg, "buffer", {}, { logger, reuploadRequest: sock.updateMediaMessage });
    return saveMediaBuffer(buf, mediaObj.mimetype || "", "wa_in");
  } catch {
    return null;
  }
}

function extractMessageText(msg) {
  let m = msg?.message;
  if (!m) return "";
  if (m.deviceSentMessage?.message) {
    m = m.deviceSentMessage.message;
  }
  try {
    m = extractMessageContent(m) || m;
  } catch {}
  if (!m) return "";
  if (m.conversation) return m.conversation;
  if (m.extendedTextMessage?.text) return m.extendedTextMessage.text;
  if (m.imageMessage) return m.imageMessage.caption ? `📷 ${m.imageMessage.caption}` : "📷 [Image]";
  if (m.videoMessage) return m.videoMessage.caption ? `🎥 ${m.videoMessage.caption}` : "🎥 [Vidéo]";
  if (m.audioMessage) return "🎤 [Message vocal]";
  if (m.documentMessage) return `📄 ${m.documentMessage.fileName || "[Document]"}`;
  if (m.stickerMessage) return "🏷️ [Sticker]";
  if (m.locationMessage) return "📍 [Localisation]";
  if (m.contactMessage) return `👤 ${m.contactMessage.displayName || "[Contact]"}`;
  if (m.buttonsResponseMessage?.selectedDisplayText) return m.buttonsResponseMessage.selectedDisplayText;
  if (m.listResponseMessage?.title) return m.listResponseMessage.title;
  if (m.pollCreationMessage?.name) return `📊 ${m.pollCreationMessage.name}`;
  if (m.reactionMessage?.text) return m.reactionMessage.text;
  return "";
}

function normalizeMessage(msg, { allowPendingLid = false } = {}) {
  if (msg?.key?.participant && msg?.key?.participantPn) {
    registerLidMapping(msg.key.participant, msg.key.participantPn);
  }
  if (msg?.key?.participantLid && msg?.key?.participantPn) {
    registerLidMapping(msg.key.participantLid, msg.key.participantPn);
  }
  if (msg?.key?.senderLid && msg?.key?.senderPn) {
    registerLidMapping(msg.key.senderLid, msg.key.senderPn);
  }
  const rawJid = msg?.key?.remoteJid;
  if (!rawJid || rawJid === "status@broadcast" || rawJid.endsWith("@g.us") || rawJid.endsWith("@newsletter")) {
    return null;
  }
  const body = extractMessageText(msg);
  if (!body) {
    syncStats.droppedNoBody += 1;
    return null;
  }
  let tsRaw = Number(msg.messageTimestamp?.low ?? msg.messageTimestamp ?? 0);
  if (tsRaw > 1e12) tsRaw = Math.floor(tsRaw / 1000);
  if (!Number.isFinite(tsRaw) || tsRaw <= 0) tsRaw = Math.floor(Date.now() / 1000);
  const fromMe = Boolean(msg.key.fromMe);
  const altJid = fromMe
    ? (msg?.key?.remoteJidAlt || msg?.message?.deviceSentMessage?.destinationJid || "")
    : (msg?.key?.remoteJidAlt || msg?.key?.senderPn || "");
  const jid = resolveJid(rawJid, altJid);
  const phone = jidToPhone(jid);
  const msgId = msg.key.id || `${jid}_${tsRaw}_${Math.random().toString(36).slice(2, 7)}`;
  if (!phone) {
    syncStats.droppedNoPhone += 1;
    if (allowPendingLid && jid.endsWith("@lid")) {
      enqueuePendingLidMessage(jid, {
        id: msgId,
        lidJid: jid,
        fromMe,
        body,
        timestamp: tsRaw,
        pushName: msg.pushName || "",
      });
    }
    return null;
  }
  return {
    id: msgId,
    jid,
    phone,
    fromMe,
    body,
    timestamp: tsRaw,
    pushName: msg.pushName || "",
  };
}

function storeContact(c) {
  if (!c?.id) return null;
  if (c.id.endsWith("@g.us") || c.id === "status@broadcast" || c.id.endsWith("@newsletter")) return null;
  // Capture WhatsApp LID <-> Phone Number mappings from Baileys contact objects (c.jid holds PN in LID mode)
  const altPn = String(c?.jid || c?.phoneNumber || c?.pn || "");
  if (c.lid && c.id.endsWith("@s.whatsapp.net")) {
    registerLidMapping(c.lid, c.id);
  }
  if (c.lid && altPn) {
    registerLidMapping(c.lid, altPn);
  }
  if (c.id.endsWith("@lid") && altPn) {
    registerLidMapping(c.id, altPn);
  }
  const jid = resolveJid(c.id, altPn);
  const phone = jidToPhone(jid);
  if (!phone) return null;
  const prev = contactsMap.get(jid) || { jid, phone, name: "", notify: "" };
  const merged = {
    jid,
    phone,
    name: c.name || c.verifiedName || prev.name || "",
    notify: c.notify || prev.notify || "",
  };
  contactsMap.set(jid, merged);
  return merged;
}

function storeMessage(norm) {
  if (!norm) return;
  const arr = messagesMap.get(norm.jid) || [];
  if (!arr.some((x) => x.id === norm.id)) {
    syncStats.storedCount += 1;
    arr.push(norm);
    arr.sort((a, b) => a.timestamp - b.timestamp);
    if (arr.length > 200) arr.splice(0, arr.length - 200);
    messagesMap.set(norm.jid, arr);
  }
  if (!contactsMap.has(norm.jid)) {
    contactsMap.set(norm.jid, {
      jid: norm.jid,
      phone: norm.phone,
      name: "",
      notify: norm.fromMe ? "" : norm.pushName || "",
    });
  } else if (!norm.fromMe && norm.pushName) {
    const prev = contactsMap.get(norm.jid);
    if (!prev.notify) {
      prev.notify = norm.pushName;
      contactsMap.set(norm.jid, prev);
    }
  }
}

async function notifyFlask(payload) {
  try {
    const headers = { "Content-Type": "application/json" };
    if (BRIDGE_SECRET) {
      headers["X-WA-Bridge-Secret"] = BRIDGE_SECRET;
    }
    const controller = new AbortController();
    const t = setTimeout(() => controller.abort(), 4000);
    const res = await fetch(FLASK_WEBHOOK, {
      method: "POST",
      headers,
      body: JSON.stringify(payload),
      signal: controller.signal,
    }).finally(() => clearTimeout(t));
    if (!res.ok) {
      const errTxt = (await res.text().catch(() => "")).slice(0, 180);
      syncStats.webhookFailCount += 1;
      syncStats.lastWebhookError = `HTTP ${res.status}: ${errTxt || res.statusText}`;
      console.error("[WA-Bridge] Webhook rejected:", syncStats.lastWebhookError);
      return false;
    }
    syncStats.webhookOkCount += 1;
    syncStats.lastWebhookError = null;
    return true;
  } catch (err) {
    syncStats.webhookFailCount += 1;
    syncStats.lastWebhookError = String(err?.message || err);
    console.error("[WA-Bridge] Webhook failed:", syncStats.lastWebhookError);
    return false;
  }
}

async function harvestGroupLids() {
  if (connectionState !== "connected" || !sock) return;
  try {
    const groupsObj = await sock.groupFetchAllParticipating();
    for (const g of Object.values(groupsObj || {})) {
      for (const p of g?.participants || []) {
        const rawId = String(p?.id || "");
        const altPn = String(p?.jid || p?.phoneNumber || p?.pn || "");
        if (p?.lid && altPn) registerLidMapping(p.lid, altPn);
        if (p?.lid && rawId.endsWith("@s.whatsapp.net")) registerLidMapping(p.lid, rawId);
        if (rawId.endsWith("@lid") && altPn) registerLidMapping(rawId, altPn);
      }
    }
  } catch {}
}

async function pushHistoryInChunks(contactsList, messagesList) {
  const sortedMsgs = [...(messagesList || [])].sort((a, b) => (a.timestamp || 0) - (b.timestamp || 0));
  const newestMsgs = sortedMsgs.slice(-1500);
  const topContacts = (contactsList || []).slice(0, 1500);
  let allOk = true;
  if (topContacts.length) {
    const ok = await notifyFlask({ event: "history_sync", contacts: topContacts, messages: [] });
    if (!ok) allOk = false;
  }
  const chunkSize = 400;
  for (let i = 0; i < newestMsgs.length; i += chunkSize) {
    const chunk = newestMsgs.slice(i, i + chunkSize);
    const ok = await notifyFlask({ event: "history_sync", contacts: [], messages: chunk });
    if (!ok) allOk = false;
  }
  return { allOk, newestMsgs, topContacts };
}

function compareWaVersions(a, b) {
  for (let i = 0; i < 3; i += 1) {
    const diff = Number(a[i] || 0) - Number(b[i] || 0);
    if (diff !== 0) return diff;
  }
  return 0;
}

async function resolveLatestWaVersion() {
  const candidates = [];
  const results = await Promise.allSettled([
    fetchLatestWaWebVersion(),
    fetchLatestBaileysVersion(),
  ]);
  for (const res of results) {
    if (res.status === "fulfilled" && Array.isArray(res.value?.version) && res.value.version.length >= 3) {
      candidates.push(res.value.version.slice(0, 3).map((n) => Number(n)));
    }
  }
  if (!candidates.length) {
    return [2, 3000, 1056670190];
  }
  candidates.sort(compareWaVersions);
  return candidates[candidates.length - 1];
}

function isValidJsonFile(filePath) {
  try {
    if (!fs.existsSync(filePath)) return false;
    const raw = fs.readFileSync(filePath, "utf8").trim();
    if (!raw) return false;
    JSON.parse(raw);
    return true;
  } catch {
    return false;
  }
}

function hasSavedCreds() {
  return isValidJsonFile(CREDS_PATH) || isValidJsonFile(CREDS_BACKUP_PATH);
}

function backupCreds() {
  try {
    if (!isValidJsonFile(CREDS_PATH)) return;
    const raw = fs.readFileSync(CREDS_PATH, "utf8").trim();
    const tmp = `${CREDS_BACKUP_PATH}.tmp`;
    fs.writeFileSync(tmp, raw, "utf8");
    fs.renameSync(tmp, CREDS_BACKUP_PATH);
  } catch {}
}

function sanitizeCorruptAuthDir() {
  if (!fs.existsSync(AUTH_DIR)) return;
  if (isValidJsonFile(CREDS_PATH)) {
    return;
  }
  // If creds.json is missing or corrupted, restore from backup without wiping session keys
  if (isValidJsonFile(CREDS_BACKUP_PATH)) {
    try {
      const bak = fs.readFileSync(CREDS_BACKUP_PATH, "utf8").trim();
      fs.writeFileSync(CREDS_PATH, bak, "utf8");
      console.warn("[WA-Bridge] Restored creds.json from creds.backup.json");
      return;
    } catch {}
  }
  // Remove only corrupt creds.json if no valid backup exists (do NOT wipe pre-keys/sessions blindly)
  if (fs.existsSync(CREDS_PATH)) {
    try {
      fs.unlinkSync(CREDS_PATH);
    } catch {}
  }
}

async function startSocket() {
  if (isStarting || shuttingDown) return;
  isStarting = true;
  if (reconnectTimer) {
    clearTimeout(reconnectTimer);
    reconnectTimer = null;
  }
  if (sock) {
    try {
      sock.end();
    } catch {}
    sock = null;
  }
  lastError = null;
  connectionState = "connecting";

  try {
    sanitizeCorruptAuthDir();
    fs.mkdirSync(AUTH_DIR, { recursive: true });
    const hadExistingCreds = hasSavedCreds();
    const { state, saveCreds } = await useMultiFileAuthState(AUTH_DIR);
    const version = await resolveLatestWaVersion();

    sock = makeWASocket({
      version,
      auth: state,
      logger,
      printQRInTerminal: false,
      browser: Browsers.ubuntu("Chrome"),
      connectTimeoutMs: 25000,
      defaultQueryTimeoutMs: 60000,
      keepAliveIntervalMs: 25000,
      retryRequestDelayMs: 2000,
      syncFullHistory: !hadExistingCreds,
      markOnlineOnConnect: false,
    });

    sock.ev.on("creds.update", async () => {
      try {
        await saveCreds();
      } catch {}
      backupCreds();
    });

    sock.ev.on("connection.update", async (update) => {
      const { connection, lastDisconnect, qr } = update;
      if (qr) {
        consecutiveFailures = 0;
        sessionResetRetried = false;
        lastError = null;
        if (currentPairingCode && Date.now() - pairingRequestedAt < 180000) {
          connectionState = "pairing";
        } else {
          connectionState = "qr";
        }
        try {
          currentQrDataUrl = await QRCode.toDataURL(qr, { width: 280, margin: 2 });
        } catch (err) {
          lastError = String(err);
        }
        if (pendingPairingDigits) {
          triggerPendingPairingCode();
        }
      }
      if (connection === "open") {
        consecutiveFailures = 0;
        consecutive401 = 0;
        manualLogout = false;
        sessionResetRetried = false;
        clearPairingState();
        resolvePairingWaiters({ ok: true, state: "connected", alreadyConnected: true });
        connectionState = "connected";
        currentQrDataUrl = null;
        lastError = null;
        backupCreds();
        const user = sock.user || {};
        meInfo = {
          id: user.id || "",
          name: user.name || "",
          phone: jidToPhone(user.id || ""),
        };
        if (user.lid && user.id) {
          registerLidMapping(user.lid, user.id);
        }
        notifyFlask({ event: "connected", me: meInfo });
        setTimeout(() => { harvestGroupLids(); }, 3000);
      }
      if (connection === "close") {
        connectionState = "disconnected";
        currentQrDataUrl = null;
        meInfo = null;
        if (shuttingDown || manualLogout) {
          return;
        }
        const statusCode = lastDisconnect?.error?.output?.statusCode;
        const isLoggedOut =
          statusCode === DisconnectReason.loggedOut ||
          statusCode === 401;
        const isReplaced =
          statusCode === DisconnectReason.connectionReplaced ||
          statusCode === 440;
        const isRestartRequired =
          statusCode === DisconnectReason.restartRequired ||
          statusCode === 515;

        if (isRestartRequired) {
          currentPairingCode = null;
          currentPairingRaw = null;
          lastError = "Appairage validé ! Finalisation de la connexion WhatsApp…";
          reconnectTimer = setTimeout(() => {
            startSocket();
          }, 800);
        } else if (isLoggedOut) {
          consecutive401 += 1;
          if (hadExistingCreds && consecutive401 === 1) {
            lastError = "Vérification de la session WhatsApp… reconnexion dans 6s.";
            reconnectTimer = setTimeout(() => {
              startSocket();
            }, 6000);
          } else {
            consecutive401 = 0;
            try {
              fs.rmSync(AUTH_DIR, { recursive: true, force: true });
            } catch {}
            if (!sessionResetRetried) {
              sessionResetRetried = true;
              lastError = "Session déconnectée depuis votre téléphone. Génération d'un nouveau QR Code…";
              reconnectTimer = setTimeout(() => {
                startSocket();
              }, 1500);
            } else {
              rejectPairingWaiters(new Error("Session déconnectée depuis votre téléphone. Veuillez réessayer."));
              clearPairingState();
              lastError = "Session déconnectée depuis votre téléphone. Cliquez sur Connecter pour générer un nouveau QR.";
            }
          }
        } else if (isReplaced) {
          consecutiveFailures += 1;
          const delayMs = Math.min(60000, Math.round(10000 * Math.pow(1.4, Math.min(consecutiveFailures - 1, 5))));
          lastError = `Reprise de session en cours (redéploiement)… reconnexion dans ${Math.round(delayMs / 1000)}s`;
          reconnectTimer = setTimeout(() => {
            startSocket();
          }, delayMs);
        } else {
          consecutiveFailures += 1;
          const delayMs = Math.min(60000, Math.round(3000 * Math.pow(1.6, Math.min(consecutiveFailures - 1, 7))));
          const codeHint = statusCode ? ` (code ${statusCode})` : "";
          lastError = `Connexion interrompue${codeHint}, reconnexion automatique dans ${Math.round(delayMs / 1000)}s…`;
          reconnectTimer = setTimeout(() => {
            startSocket();
          }, delayMs);
        }
      }
    });

    sock.ev.on("messaging-history.set", ({ chats = [], contacts = [], messages = [] }) => {
      for (const ch of chats) {
        harvestChatLid(ch);
      }
      const syncedContacts = [];
      for (const c of contacts) {
        const sc = storeContact(c);
        if (sc) syncedContacts.push(sc);
      }
      const syncedMessages = [];
      for (const m of messages) {
        const nm = normalizeMessage(m, { allowPendingLid: true });
        if (nm) {
          storeMessage(nm);
          syncedMessages.push(nm);
        }
      }
      if (syncedContacts.length || syncedMessages.length) {
        pushHistoryInChunks(syncedContacts, syncedMessages);
      }
    });

    sock.ev.on("chats.upsert", (chats) => {
      for (const ch of chats || []) harvestChatLid(ch);
    });

    sock.ev.on("chats.update", (updates) => {
      for (const ch of updates || []) harvestChatLid(ch);
    });

    sock.ev.on("contacts.upsert", (contacts) => {
      const synced = [];
      for (const c of contacts) {
        const sc = storeContact(c);
        if (sc) synced.push(sc);
      }
      if (synced.length) {
        notifyFlask({ event: "contacts", contacts: synced });
      }
    });

    sock.ev.on("contacts.update", (updates) => {
      const synced = [];
      for (const c of updates) {
        const sc = storeContact(c);
        if (sc) synced.push(sc);
      }
      if (synced.length) {
        notifyFlask({ event: "contacts", contacts: synced });
      }
    });

    sock.ev.on("messages.upsert", async ({ messages = [] }) => {
      syncStats.receivedUpsert += messages.length;
      const incoming = [];
      for (const m of messages) {
        const nm = normalizeMessage(m, { allowPendingLid: true });
        if (nm) {
          const mediaSaved = await tryDownloadIncomingMedia(m);
          if (mediaSaved) {
            nm.media_url = mediaSaved.media_url;
            nm.media_type = mediaSaved.media_type;
          }
          storeMessage(nm);
          incoming.push(nm);
        }
      }
      if (incoming.length) {
        notifyFlask({ event: "messages", messages: incoming });
      }
    });
  } catch (err) {
    connectionState = "disconnected";
    lastError = String(err?.message || err);
  } finally {
    isStarting = false;
  }
}

// ---------------- HTTP API ----------------

app.get("/status", (req, res) => {
  let msgCount = 0;
  for (const arr of messagesMap.values()) msgCount += arr.length;
  res.json({
    state: connectionState,
    qr: currentQrDataUrl,
    pairingCode: currentPairingCode,
    pairingRawCode: currentPairingRaw,
    pairingPhone: currentPairingPhone,
    pairingRequestedAt,
    me: meInfo,
    hasSavedSession: hasSavedCreds(),
    manualLogout,
    counts: {
      contacts: contactsMap.size,
      chats: messagesMap.size,
      messages: msgCount,
    },
    syncStats: {
      ...syncStats,
      pendingLidChats: pendingLidMessages.size,
      lidMapSize: lidToPnMap.size,
    },
    lastError,
  });
});

app.post("/connect", async (req, res) => {
  manualLogout = false;
  consecutiveFailures = 0;
  consecutive401 = 0;
  if (req.body?.reset === true) {
    if (reconnectTimer) {
      clearTimeout(reconnectTimer);
      reconnectTimer = null;
    }
    if (sock) {
      try {
        sock.end();
      } catch {}
      sock = null;
    }
    connectionState = "disconnected";
    currentQrDataUrl = null;
    rejectPairingWaiters(new Error("Réinitialisation de la session demandée."));
    clearPairingState();
    meInfo = null;
    lastError = null;
    consecutiveFailures = 0;
    sessionResetRetried = false;
    isStarting = false;
    try {
      fs.rmSync(AUTH_DIR, { recursive: true, force: true });
    } catch {}
    startSocket();
    return res.json({ ok: true, state: "connecting" });
  }
  if (connectionState === "connected") {
    return res.json({ ok: true, state: connectionState, me: meInfo });
  }
  if (connectionState === "qr" && currentQrDataUrl) {
    return res.json({ ok: true, state: "qr", qr: currentQrDataUrl });
  }
  consecutiveFailures = 0;
  sessionResetRetried = false;
  if (!isStarting) {
    startSocket();
  }
  res.json({ ok: true, state: connectionState });
});

app.post("/pairing-code", async (req, res) => {
  const digits = extractPrimaryDigits(req.body?.phone || "");
  if (!digits || digits.length < 8 || digits.length > 15) {
    return res.status(400).json({
      ok: false,
      error: "Numéro WhatsApp invalide. Saisissez l'indicatif pays + le numéro (ex: +228 90 12 34 56).",
    });
  }
  const doReset = req.body?.reset === true;
  if (connectionState === "connected" && !doReset) {
    return res.status(400).json({
      ok: false,
      error: "Un compte WhatsApp est déjà connecté. Déconnectez d'abord ou réinitialisez la session pour connecter un autre numéro.",
    });
  }

  manualLogout = false;
  consecutiveFailures = 0;
  consecutive401 = 0;
  sessionResetRetried = false;
  rejectPairingWaiters(new Error("Nouvelle demande de code d'appairage."));
  clearPairingState();

  const waitForCode = () =>
    new Promise((resolve, reject) => {
      const timer = setTimeout(() => {
        pendingPairingWaiters = pendingPairingWaiters.filter((w) => w.timer !== timer);
        reject(new Error("Délai dépassé lors de la génération du code d'appairage WhatsApp. Veuillez réessayer."));
      }, 25000);
      pendingPairingWaiters.push({ resolve, reject, timer });
    });

  if (doReset || (hasSavedCreds() && connectionState !== "qr")) {
    if (reconnectTimer) {
      clearTimeout(reconnectTimer);
      reconnectTimer = null;
    }
    if (sock) {
      try { sock.end(); } catch {}
      sock = null;
    }
    connectionState = "disconnected";
    currentQrDataUrl = null;
    meInfo = null;
    lastError = null;
    isStarting = false;
    try {
      fs.rmSync(AUTH_DIR, { recursive: true, force: true });
    } catch {}
  }

  currentPairingPhone = `+${digits}`;
  pendingPairingDigits = digits;

  try {
    const promise = waitForCode();
    if (sock && connectionState === "qr" && !sock.authState?.creds?.registered && !doReset) {
      triggerPendingPairingCode();
    } else if (!isStarting) {
      startSocket();
    }
    const result = await promise;
    return res.json(result);
  } catch (err) {
    return res.status(400).json({
      ok: false,
      error: String(err?.message || err || "Impossible de générer le code d'appairage WhatsApp."),
    });
  }
});

app.post("/logout", async (req, res) => {
  manualLogout = true;
  if (reconnectTimer) {
    clearTimeout(reconnectTimer);
    reconnectTimer = null;
  }
  rejectPairingWaiters(new Error("Session déconnectée."));
  clearPairingState();
  try {
    if (sock) await sock.logout();
  } catch {}
  try {
    sock?.end?.();
  } catch {}
  sock = null;
  connectionState = "disconnected";
  currentQrDataUrl = null;
  meInfo = null;
  lastError = null;
  contactsMap.clear();
  messagesMap.clear();
  try {
    fs.rmSync(AUTH_DIR, { recursive: true, force: true });
  } catch {}
  res.json({ ok: true });
});

app.get("/contacts", (req, res) => {
  res.json({ items: Array.from(contactsMap.values()) });
});

app.get("/chats", (req, res) => {
  const chats = [];
  for (const [jid, msgs] of messagesMap.entries()) {
    const last = msgs[msgs.length - 1];
    const c = contactsMap.get(jid) || { jid, phone: jidToPhone(jid), name: "", notify: "" };
    chats.push({
      jid,
      phone: c.phone,
      name: c.name || c.notify || c.phone,
      lastMessage: last?.body || "",
      lastTimestamp: last?.timestamp || 0,
      lastFromMe: Boolean(last?.fromMe),
      messageCount: msgs.length,
    });
  }
  chats.sort((a, b) => b.lastTimestamp - a.lastTimestamp);
  res.json({ items: chats });
});

app.get("/messages", (req, res) => {
  const jid = req.query.jid ? jidNormalizedUser(String(req.query.jid)) : phoneToJid(req.query.phone || "");
  if (!jid) return res.json({ items: [] });
  res.json({ items: messagesMap.get(jid) || [] });
});

app.post("/send", async (req, res) => {
  if (connectionState !== "connected" || !sock) {
    return res.status(400).json({ error: "WhatsApp n'est pas connecté. Scannez d'abord le QR Code." });
  }
  const text = String(req.body?.text || "").trim();
  const rawPhone = req.body?.phone || "";
  const rawJid = req.body?.jid || "";
  if (!text || (!rawPhone && !rawJid)) {
    return res.status(400).json({ error: "Numéro de téléphone et message requis." });
  }
  const target = await resolveVerifiedTarget(rawJid, rawPhone);
  if (!target.ok) {
    return res.status(400).json({ error: target.error });
  }
  const canonicalJid = target.jid.endsWith("@lid") ? (lidToPnMap.get(target.jid) || target.jid) : target.jid;
  try {
    const { sent } = await sendWithRecovery(target, { text }, { rawJid, rawPhone });
    const ts = Math.floor(Date.now() / 1000);
    const norm = {
      id: sent?.key?.id || `out_${ts}_${Math.random().toString(36).slice(2, 7)}`,
      jid: canonicalJid,
      phone: jidToPhone(canonicalJid) || (extractPrimaryDigits(rawPhone) ? `+${extractPrimaryDigits(rawPhone)}` : ""),
      fromMe: true,
      body: text,
      timestamp: ts,
      pushName: meInfo?.name || "Moi",
    };
    storeMessage(norm);
    await notifyFlask({ event: "messages", messages: [norm] });
    res.json({ ok: true, message: norm });
  } catch (err) {
    if (isBadRequestError(err)) {
      const disp = jidToPhone(canonicalJid) || rawPhone || canonicalJid;
      return res.status(400).json({
        error: `WhatsApp a refusé l'envoi vers ${disp} (bad-request). Vérifiez le numéro avec indicatif (ex: +228...) ou reconnectez la session si le problème persiste.`,
      });
    }
    res.status(500).json({ error: String(err?.message || err) });
  }
});

app.post("/send-media", async (req, res) => {
  if (connectionState !== "connected" || !sock) {
    return res.status(400).json({ error: "WhatsApp n'est pas connecté. Scannez d'abord le QR Code." });
  }
  const rawPhone = req.body?.phone || "";
  const rawJid = req.body?.jid || "";
  const b64 = String(req.body?.base64 || "").trim();
  const mimetype = String(req.body?.mimetype || "application/octet-stream").trim();
  const filename = String(req.body?.filename || "fichier").trim();
  const caption = String(req.body?.caption || "").trim();
  if (!b64 || (!rawPhone && !rawJid)) {
    return res.status(400).json({ error: "Destinataire et fichier requis." });
  }
  const target = await resolveVerifiedTarget(rawJid, rawPhone);
  if (!target.ok) {
    return res.status(400).json({ error: target.error });
  }
  const canonicalJid = target.jid.endsWith("@lid") ? (lidToPnMap.get(target.jid) || target.jid) : target.jid;
  try {
    const buf = Buffer.from(b64, "base64");
    const msgPayload = mimetype.startsWith("image/")
      ? { image: buf, caption }
      : { document: buf, mimetype, fileName: filename, caption };
    const { sent } = await sendWithRecovery(target, msgPayload, { rawJid, rawPhone });
    const ts = Math.floor(Date.now() / 1000);
    const label = mimetype.startsWith("image/") ? `📷 ${caption || filename}` : `📄 ${filename}${caption ? " — " + caption : ""}`;
    const mediaSaved = saveMediaBuffer(buf, mimetype, "wa_out");
    const norm = {
      id: sent?.key?.id || `outm_${ts}_${Math.random().toString(36).slice(2, 7)}`,
      jid: canonicalJid,
      phone: jidToPhone(canonicalJid) || (extractPrimaryDigits(rawPhone) ? `+${extractPrimaryDigits(rawPhone)}` : ""),
      fromMe: true,
      body: label,
      timestamp: ts,
      pushName: meInfo?.name || "Moi",
      ...(mediaSaved || {}),
    };
    storeMessage(norm);
    await notifyFlask({ event: "messages", messages: [norm] });
    res.json({ ok: true, message: norm });
  } catch (err) {
    if (isBadRequestError(err)) {
      const disp = jidToPhone(canonicalJid) || rawPhone || canonicalJid;
      return res.status(400).json({
        error: `WhatsApp a refusé l'envoi du fichier vers ${disp} (bad-request). Vérifiez le numéro avec indicatif.`,
      });
    }
    res.status(500).json({ error: String(err?.message || err) });
  }
});

app.get("/groups", async (req, res) => {
  if (connectionState !== "connected" || !sock) {
    return res.status(400).json({ ok: false, error: "WhatsApp n'est pas connecté. Scannez d'abord le QR Code.", items: [] });
  }
  try {
    const groupsObj = await sock.groupFetchAllParticipating();
    const groups = [];
    for (const [gjid, g] of Object.entries(groupsObj || {})) {
      const rawParts = Array.isArray(g?.participants) ? g.participants : [];
      const participants = [];
      const seenPhones = new Set();
      for (const p of rawParts) {
        const rawId = String(p?.id || "");
        // Baileys 6.7.x puts real phone JID in p.jid for @lid groups
        const rawAlt = String(p?.jid || p?.phoneNumber || p?.pn || "").trim();
        const altPn = rawAlt && !rawAlt.includes("@") ? phoneToJid(rawAlt) : rawAlt;
        if (p?.lid && altPn) registerLidMapping(p.lid, altPn);
        if (p?.lid && rawId.endsWith("@s.whatsapp.net")) registerLidMapping(p.lid, rawId);
        if (rawId.endsWith("@lid") && altPn) registerLidMapping(rawId, altPn);
        let resolved = resolveJid(rawId, altPn);
        if ((!resolved || resolved.endsWith("@lid")) && altPn && altPn.endsWith("@s.whatsapp.net")) {
          resolved = jidNormalizedUser(altPn);
        }
        const phone = jidToPhone(resolved);
        if (!phone) continue;
        const digits = phone.replace(/\D+/g, "");
        if (digits.length < 7 || digits.length > 13 || seenPhones.has(phone)) continue;
        seenPhones.add(phone);
        const cInfo = contactsMap.get(resolved) || contactsMap.get(p?.lid) || contactsMap.get(rawId) || {};
        participants.push({
          jid: resolved,
          phone,
          name: cInfo.name || cInfo.notify || p?.notify || "",
          isAdmin: Boolean(p?.admin),
        });
      }
      groups.push({
        jid: gjid,
        subject: g?.subject || "Groupe sans nom",
        description: (g?.desc || "").slice(0, 220),
        size: rawParts.length,
        phoneCount: participants.length,
        maskedCount: Math.max(0, rawParts.length - participants.length),
        addressingMode: g?.addressingMode || "",
        isCommunityAnnounce: Boolean(g?.isCommunityAnnounce),
        participants,
      });
    }
    groups.sort((a, b) => b.phoneCount - a.phoneCount || a.subject.localeCompare(b.subject));
    res.json({ ok: true, items: groups });
  } catch (err) {
    res.status(500).json({ ok: false, error: String(err?.message || err), items: [] });
  }
});

app.post("/sync", async (req, res) => {
  const allContacts = Array.from(contactsMap.values());
  const allMessages = [];
  for (const arr of messagesMap.values()) {
    allMessages.push(...arr);
  }
  const { allOk, newestMsgs, topContacts } = await pushHistoryInChunks(allContacts, allMessages);
  res.json({
    ok: true,
    webhookOk: allOk,
    webhookError: allOk ? null : syncStats.lastWebhookError,
    contacts: allContacts.length,
    messages: newestMsgs.length,
    payload_contacts: allOk ? undefined : topContacts,
    payload_messages: allOk ? undefined : newestMsgs,
  });
});

httpServer = app.listen(PORT, "127.0.0.1", () => {
  loadLidMap();
  console.log(`ContactsHub WA Bridge listening on http://127.0.0.1:${PORT}`);
  // Auto-reconnect if session credentials already exist
  if (hasSavedCreds()) {
    startSocket();
  }
  // Permanent session watchdog: recover from any unexpected disconnected state
  setInterval(() => {
    if (!shuttingDown && !manualLogout && !isStarting && !reconnectTimer && connectionState === "disconnected" && hasSavedCreds()) {
      startSocket();
    }
  }, 45000);
});

function gracefulShutdown(sig) {
  if (shuttingDown) return;
  shuttingDown = true;
  console.log(`[WA-Bridge] Received ${sig}, saving session cleanly...`);
  if (reconnectTimer) {
    clearTimeout(reconnectTimer);
    reconnectTimer = null;
  }
  backupCreds();
  try {
    // Close WebSocket WITHOUT calling sock.logout() so WhatsApp session remains paired
    sock?.ws?.close?.();
  } catch {}
  try {
    httpServer?.close?.();
  } catch {}
  setTimeout(() => process.exit(0), 300);
}

process.on("SIGTERM", () => gracefulShutdown("SIGTERM"));
process.on("SIGINT", () => gracefulShutdown("SIGINT"));
