// Jarvis <-> WhatsApp bridge (Baileys 7.2.x).
// - Messages from the OWNER's WhatsApp go to Jarvis (/ask on 127.0.0.1:8765), the reply comes back.
// - Jarvis can push messages to the owner via POST http://127.0.0.1:8767/send {"text": "..."}.
// - Anyone else who writes to this number is ignored.
// Config: /home/jarvis/wa/config.env  (OWNER_NUMBER=<your main number>, BOT_NUMBER=<spare number>,
//         digits only with country code, e.g. 15555550102 / 15555550101)
// WA_DIR, WA_BOT and WA_PUSH_PORT override the folder, the bot address and the push port (used by the tests).
import makeWASocket, { useMultiFileAuthState, DisconnectReason, Browsers, downloadMediaMessage } from 'baileys'
import pino from 'pino'
import http from 'node:http'
import fs from 'node:fs'
import path from 'node:path'

const DIR = process.env.WA_DIR || '/home/jarvis/wa'
const AUTH = path.join(DIR, 'auth')
const OWNER_FILE = path.join(DIR, 'owner.json')
const BOT = process.env.WA_BOT || 'http://127.0.0.1:8765'
const ASK_URL = BOT + '/ask'
const SEND_PORT = Number(process.env.WA_PUSH_PORT || 8767)

function log(...a) { console.log(new Date().toISOString().slice(11, 19), ...a) }

function readConfig() {
  const cfg = {}
  try {
    for (const line of fs.readFileSync(path.join(DIR, 'config.env'), 'utf8').split('\n')) {
      const m = line.trim().match(/^([A-Z_]+)=(.*)$/)
      if (m) cfg[m[1]] = m[2].trim().replace(/\D/g, '')
    }
  } catch { }
  return cfg
}
const CFG = readConfig()
const OWNER = CFG.OWNER_NUMBER || ''
const BOT_NUMBER = CFG.BOT_NUMBER || ''
if (!OWNER || !BOT_NUMBER) {
  console.error('config.env is missing OWNER_NUMBER or BOT_NUMBER (digits only, with country code)')
  process.exit(1)
}

// The owner's chat id. Baileys 7 often addresses people by an opaque "@lid" id
// instead of their phone number, so we remember whichever id the owner writes from.
let owner = { jid: null, lid: null }
try { owner = { ...owner, ...JSON.parse(fs.readFileSync(OWNER_FILE, 'utf8')) } } catch { }
function saveOwner() { try { fs.writeFileSync(OWNER_FILE, JSON.stringify(owner)) } catch { } }

// The ids of the last messages: WhatsApp hands one over again when our receipt for it got lost, and "trade gir" must not run twice.
const SEEN_FILE = path.join(DIR, 'seen.json')
let seen = []
try { seen = [].concat(JSON.parse(fs.readFileSync(SEEN_FILE, 'utf8'))) } catch { }
function isNew(id) {
  if (seen.includes(id)) return false
  seen = [...seen, id].slice(-300)
  try { fs.writeFileSync(SEEN_FILE, JSON.stringify(seen)) } catch { }
  return true
}

const digits = (jid) => (jid || '').split('@')[0].split(':')[0]
function isOwner(key) {
  for (const j of [key.remoteJid, key.remoteJidAlt]) {
    if (j && j.endsWith('@s.whatsapp.net') && digits(j) === OWNER) {
      if (key.remoteJid && key.remoteJid.endsWith('@lid') && owner.lid !== key.remoteJid) {
        owner.lid = key.remoteJid; saveOwner()
      }
      return true
    }
  }
  return !!(owner.lid && key.remoteJid === owner.lid)
}

let sock = null
let connected = false
const outbox = []          // pushes queued while disconnected
let backoff = 2000

async function ownerJid() {
  if (owner.jid) return owner.jid
  try {
    const [r] = await sock.onWhatsApp(OWNER + '@s.whatsapp.net')
    if (r?.exists) { owner.jid = r.jid; saveOwner(); return r.jid }
  } catch (e) { log('onWhatsApp failed:', e?.message) }
  return OWNER + '@s.whatsapp.net'
}

async function sendToOwner(text) {
  if (!connected) { outbox.push(text); if (outbox.length > 50) outbox.shift(); return false }
  await sock.sendMessage(await ownerJid(), { text })
  return true
}

// Gemini writes **bold** and # headings; WhatsApp uses *bold*
function toWhatsApp(t) {
  return t.replace(/\*\*([\s\S]+?)\*\*/g, '*$1*').replace(/^#{1,6}\s*(.+)$/gm, '*$1*')
}

async function askJarvis(text, via) {
  const ctrl = new AbortController()
  const t = setTimeout(() => ctrl.abort(), 150000)
  try {
    const r = await fetch(ASK_URL, {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ text, source: 'whatsapp', via }), signal: ctrl.signal,
    })
    const d = await r.json()
    return (d.reply || '').trim() || '(empty reply)'
  } catch (e) {
    log('ask failed:', e?.message)
    return 'I cannot reach my brain right now, sir. Please try again in a moment.'
  } finally { clearTimeout(t) }
}

async function botCall(path, body, ms = 120000) {
  const ctrl = new AbortController()
  const t = setTimeout(() => ctrl.abort(), ms)
  try {
    const r = await fetch(BOT + path, {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body), signal: ctrl.signal,
    })
    const d = await r.json()
    if (d.error) throw new Error(d.error)
    return d
  } finally { clearTimeout(t) }
}

async function sendVoice(jid, text, voice) {
  const d = await botCall('/tts', voice ? { text, voice } : { text }, 120000)
  if (!d.ogg_b64) return false
  await sock.sendMessage(jid, { audio: Buffer.from(d.ogg_b64, 'base64'), mimetype: 'audio/ogg; codecs=opus', ptt: true })
  return true
}

async function download(msg) {
  return downloadMediaMessage(msg, 'buffer', {}, { logger: pino({ level: 'warn' }), reuploadRequest: sock.updateMediaMessage })
}

// One message at a time, in order. His trade commands have their own line: "trade dur" must not wait for the answer to a long question.
const TRADE = /^\W*(?:trades?|[iİıI][sşSŞ]lem(?:ler)?)(?:[^\wşŞıİ]|$)/i
const textOf = (msg) => msg.message?.conversation || msg.message?.extendedTextMessage?.text || ''
const lines = { chat: Promise.resolve(), trade: Promise.resolve() }
function handleIncoming(msg) {
  const line = TRADE.test(textOf(msg)) ? 'trade' : 'chat'
  lines[line] = lines[line].then(async () => {
    const jid = msg.key.remoteJid
    const m = msg.message || {}
    const docMsg = m.documentMessage || m.documentWithCaptionMessage?.message?.documentMessage
    const img = m.imageMessage
    const text = textOf(msg)

    // /voice  -> list voices;  /voice thomas -> switch and play a sample
    if (/^\/voice\b/i.test(text.trim())) {
      const v = text.trim().split(/\s+/)[1]
      if (!v) {
        await sock.sendMessage(jid, { text: 'Voices: finley, daniel, george (ElevenLabs); ryan, thomas (free, Microsoft Edge).\nSwitch with e.g. /voice finley' })
        return
      }
      let d
      try { d = await botCall('/set_voice', { voice: v }) }
      catch (e) { await sock.sendMessage(jid, { text: 'Could not set that voice: ' + e.message }); return }
      await sock.sendMessage(jid, { text: 'Voice set to ' + d.voice })
      try {
        const t = await botCall('/tts', { text: 'Very well, sir. This is how I will sound from now on.', voice: d.voice, strict: true })
        await sock.sendMessage(jid, { audio: Buffer.from(t.ogg_b64, 'base64'), mimetype: 'audio/ogg; codecs=opus', ptt: true })
      } catch (e) {
        await sock.sendMessage(jid, { text: 'Saved, but the sample failed (' + e.message + '). Until that is fixed I will fall back to the free voice.' })
      }
      return
    }

    // voice note: Gemini listens -> Jarvis answers -> answer comes back as text + voice note
    if (m.audioMessage) {
      try { await sock.sendPresenceUpdate('recording', jid) } catch { }
      let heard = ''
      try {
        const buf = await download(msg)
        heard = (await botCall('/transcribe', { audio_b64: buf.toString('base64'), mime: m.audioMessage.mimetype || 'audio/ogg' })).text || ''
      } catch (e) { log('transcribe failed:', e?.message) }
      if (!heard) { await sock.sendMessage(jid, { text: 'I could not make that out, sir. Could you say it again?' }); return }
      log('in (voice):', heard.slice(0, 80))
      // VOICE_ONLY_REPLY: show what was heard right away, answer by voice only
      await sock.sendMessage(jid, { text: '_' + heard + '_' })
      const reply = toWhatsApp(await askJarvis(heard, 'wa-voice'))
      let spoken = false
      try { spoken = await sendVoice(jid, reply) } catch (e) { log('tts failed:', e?.message) }
      if (!spoken || reply.length > 400) await sock.sendMessage(jid, { text: reply })   // voice failed or was cut short
      try { await sock.sendPresenceUpdate('paused', jid) } catch { }
      log('out (voice):', reply.slice(0, 80))
      return
    }

    // document or photo: becomes the active document, caption = the question
    if (docMsg || img) {
      try { await sock.sendPresenceUpdate('composing', jid) } catch { }
      let reply
      try {
        const buf = await download(msg)
        const d = await botCall('/doc', {
          data_b64: buf.toString('base64'),
          mime: (docMsg || img).mimetype || '',
          name: docMsg?.fileName || 'photo.jpg',
          caption: (docMsg || img).caption || '',
        }, 180000)
        reply = toWhatsApp(d.reply || '(empty reply)')
      } catch (e) { reply = 'I could not read that file, sir: ' + (e?.message || e) }
      await sock.sendMessage(jid, { text: reply })
      try { await sock.sendPresenceUpdate('paused', jid) } catch { }
      log('out (doc):', reply.slice(0, 80))
      return
    }

    if (!text.trim()) return
    log('in :', text.slice(0, 80))
    try { await sock.sendPresenceUpdate('composing', jid) } catch { }
    const reply = toWhatsApp(await askJarvis(text))
    try { await sock.sendPresenceUpdate('paused', jid) } catch { }
    await sock.sendMessage(jid, { text: reply })
    log('out:', reply.slice(0, 80))
  }).catch((e) => log('handle error:', e?.message))
}

async function start() {
  const { state, saveCreds } = await useMultiFileAuthState(AUTH)
  sock = makeWASocket({
    auth: state,
    logger: pino({ level: 'warn' }),
    browser: Browsers.ubuntu('Chrome'),   // pairing codes are only accepted for a real browser name
    markOnlineOnConnect: false,   // don't stop the phone from getting notifications
  })
  sock.ev.on('creds.update', saveCreds)

  let pairingAt = 0
  sock.ev.on('connection.update', async (u) => {
    const { connection, lastDisconnect, qr } = u
    // a pairing code only lives about a minute: issue a fresh one every ~2 minutes until linked
    if (qr && !sock.authState.creds.registered && Date.now() - pairingAt > 120000) {
      pairingAt = Date.now()
      try {
        const code = await sock.requestPairingCode(BOT_NUMBER)
        const pretty = code.match(/.{1,4}/g).join('-')
        log('PAIRING CODE:', pretty)
        console.log('\n  >>> Enter it within 1 minute in WhatsApp BUSINESS (not normal WhatsApp):')
        console.log('  >>> Linked devices > Link a device > "Link with phone number instead" > ' + pretty)
        console.log('  >>> Too late? Just wait, a new code appears here every ~2 minutes.\n')
        fs.writeFileSync(path.join(DIR, 'pairing.txt'), pretty + '\n')
      } catch (e) { log('pairing code request failed:', e?.message) }
    }
    if (connection === 'open') {
      backoff = 2000
      log('connected to WhatsApp')
      try { fs.unlinkSync(path.join(DIR, 'pairing.txt')) } catch { }
      await onOpen()
    }
    if (connection === 'close') {
      connected = false
      const code = lastDisconnect?.error?.output?.statusCode
      if (code === DisconnectReason.loggedOut) {
        log('LOGGED OUT by WhatsApp. Delete', AUTH, 'and pair again.')
        process.exit(2)
      }
      log('connection closed (' + code + '), reconnecting in', backoff / 1000, 's')
      setTimeout(start, backoff)
      backoff = Math.min(backoff * 2, 60000)
    }
  })

  sock.ev.on('messages.upsert', onUpsert)
}

// connected: send what was queued while offline
async function onOpen() {
  connected = true
  // a message leaves the queue only once it was sent; when the connection drops meanwhile the rest waits for the next one
  while (connected && outbox.length) {
    try { await sock.sendMessage(await ownerJid(), { text: outbox[0] }) } catch (e) { log('queued message not sent:', e?.message); break }
    outbox.shift()
  }
}

// What he writes while the bridge is cut off (a restart, a lost connection) comes after the reconnect, marked 'append' instead of
// 'notify'. Until 29 Dec it was dropped without a word, a "trade kapat ARC" too. What is older than FRESH is not carried out any
// more: he may have done it by hand meanwhile. He is told instead.
const FRESH = 10 * 60, KNOWN = 2 * 86400          // seconds
let late = [], lateTimer = null
function tooLate(msg, age) {
  late.push('• ' + (age < 7200 ? Math.round(age / 60) + ' dk' : Math.round(age / 3600) + ' saat') + ' önce: ' +
    (textOf(msg).slice(0, 200) || '(ses, resim ya da dosya)'))
  clearTimeout(lateTimer)
  lateTimer = setTimeout(tellLate, 3000)
}
async function tellLate() {
  clearTimeout(lateTimer)
  const rows = late.splice(0)
  if (!rows.length) return
  try {
    await sendToOwner('⏰ Bağlantım kopukken yazdıkların şimdi geldi. Eski oldukları için hiçbirini yapmadım, hâlâ istiyorsan tekrar yaz:\n' +
      rows.slice(-10).join('\n'))
  } catch (e) { log('late messages not told:', e?.message) }
}

// only the owner's private messages reach Jarvis; groups, status, channels and strangers are ignored
function onUpsert({ messages, type }) {
  for (const msg of messages) {
    const jid = msg.key.remoteJid || ''
    if (msg.key.fromMe || jid.endsWith('@g.us') || jid === 'status@broadcast' || jid.endsWith('@newsletter')) continue
    const age = type === 'notify' ? 0 : Date.now() / 1000 - Number(msg.messageTimestamp || 0)
    if (!msg.message || age > KNOWN) continue                  // not readable yet (it comes again), or old history
    if (!isOwner(msg.key)) { log('ignored message from a non-owner'); continue }
    if (owner.jid !== jid) { owner.jid = jid; saveOwner() }
    if (!isNew(msg.key.id)) { log('the same message again, ignored'); continue }
    if (age > FRESH) tooLate(msg, age)
    else handleIncoming(msg)
  }
}

// local push endpoint for the Python bot (only reachable from this server)
http.createServer((req, res) => {
  if (req.method !== 'POST' || (req.url !== '/send' && req.url !== '/say' && req.url !== '/media')) { res.writeHead(404); return res.end() }
  let body = ''
  req.on('data', (c) => { body += c; if (body.length > 30000000) req.destroy() })
  req.on('end', async () => {
    try {
      const parsed = JSON.parse(body || '{}')
      if (req.url === '/media') {          // image or document to the owner (screenshots, PC files)
        if (!connected) { res.writeHead(503); return res.end('not connected') }
        const buf = Buffer.from(parsed.b64 || '', 'base64')
        if (!buf.length) { res.writeHead(400); return res.end('no data') }
        const msg = parsed.kind === 'image'
          ? { image: buf, caption: parsed.caption || '' }
          : { document: buf, fileName: parsed.filename || 'file', mimetype: parsed.mimetype || 'application/octet-stream', caption: parsed.caption || '' }
        await sock.sendMessage(await ownerJid(), msg)
        res.writeHead(200); return res.end('sent')
      }
      const { text, voice } = parsed
      if (!text) { res.writeHead(400); return res.end('no text') }
      if (req.url === '/say') {           // spoken message (voice note) to the owner
        if (!connected) { res.writeHead(503); return res.end('not connected') }
        const ok = await sendVoice(await ownerJid(), String(text), voice)
        res.writeHead(ok ? 200 : 500); return res.end(ok ? 'spoken' : 'tts failed')
      }
      const ok = await sendToOwner(String(text))
      res.writeHead(ok ? 200 : 202); res.end(ok ? 'sent' : 'queued')
    } catch (e) { res.writeHead(500); res.end(String(e?.message || e)) }
  })
}).listen(SEND_PORT, '127.0.0.1', () => log('push endpoint on 127.0.0.1:' + SEND_PORT))

// the tests drive the bridge with a fake WhatsApp socket instead of connecting
export const __test = {
  onUpsert, onOpen, idle: () => Promise.all(Object.values(lines)), owner: () => owner, outbox, tellLate,
  setSock(s) { sock = s }, disconnect() { connected = false },
}
if (process.env.WA_TEST !== '1') start()
