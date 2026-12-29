// Drives the real WhatsApp bridge (wa_bridge.mjs) with a fake WhatsApp socket against a running Jarvis API.
// Started by server/tests/test_bridge.py, which runs Jarvis offline (fake Gemini, fake voices).
// Prints one PASS/FAIL line per check and exits 1 if anything failed.
//   node driver.mjs          full run against WA_BOT
//   node driver.mjs offline  WA_BOT points at a closed port: the bridge must say so politely
import http from 'node:http'
import fs from 'node:fs'

process.env.WA_TEST = '1'
const { __test: B } = await import(process.env.BRIDGE_FILE)

const OWNER = '15555550101@s.whatsapp.net'
const PORT = Number(process.env.WA_PUSH_PORT)
const sent = []                                   // everything the bridge sent to WhatsApp
const fakeSock = {
  async sendMessage(jid, content) { sent.push({ jid, ...content }) },
  async sendPresenceUpdate() { },
  async onWhatsApp(j) { return [{ exists: true, jid: j }] },
  updateMediaMessage() { },
}
B.setSock(fakeSock)
await B.onOpen()

let failed = 0
function check(name, ok, why) {
  console.log((ok ? 'PASS ' : 'FAIL ') + name + (ok ? '' : ': ' + why))
  if (!ok) failed++
}
let n = 0
function msg(jid, message, extra = {}) {
  return { key: { remoteJid: jid, fromMe: false, id: 'm' + (++n), ...extra.key }, message, _data: extra.data }
}
async function deliver(...msgs) { return deliverAs('notify', ...msgs) }
async function deliverAs(type, ...msgs) {
  const before = sent.length
  B.onUpsert({ type, messages: msgs })
  await B.idle()
  await B.tellLate()
  return sent.slice(before)
}
const texts = (out) => out.filter((o) => o.text !== undefined).map((o) => o.text)
const audio = (out) => out.filter((o) => o.audio)
const show = (out) => JSON.stringify(out.map((o) => o.text ?? (o.audio ? '<voice ' + o.audio.length + 'B ptt=' + o.ptt + '>' : o.image ? '<image>' : '<document>')))

function push(path, body) {
  return new Promise((resolve) => {
    const data = JSON.stringify(body)
    const req = http.request({ host: '127.0.0.1', port: PORT, path, method: 'POST', headers: { 'Content-Type': 'application/json' } },
      (res) => { let b = ''; res.on('data', (c) => b += c); res.on('end', () => resolve({ code: res.statusCode, body: b })) })
    req.end(data)
  })
}

if (process.argv[2] === 'offline') {
  const out = await deliver(msg(OWNER, { conversation: 'hello there' }))
  check('server down: polite message', out.length === 1 && /cannot reach my brain/.test(out[0].text), show(out))
  process.exit(failed ? 1 : 0)
}

// ---------------------------------------------------------------- text
let out = await deliver(msg(OWNER, { conversation: 'hello there' }))
check('text: one reply', out.length === 1 && out[0].jid === OWNER, show(out))
check('text: reply came from Jarvis', /hello there/.test(out[0]?.text || ''), show(out))
check('text: **bold** becomes WhatsApp *bold*', /\*Echo\*/.test(out[0]?.text || '') && !/\*\*/.test(out[0]?.text || ''), show(out))

out = await deliver(msg(OWNER, { extendedTextMessage: { text: 'reply with a link' } }))
check('text: extendedTextMessage is read too', /reply with a link/.test(out[0]?.text || ''), show(out))

out = await deliver(msg(OWNER, { conversation: 'first question slow' }), msg(OWNER, { conversation: 'second question' }))
check('text: answers keep the order of the questions',
  out.length === 2 && /first question/.test(out[0].text) && /second question/.test(out[1].text), show(out))

out = await deliver(msg(OWNER, { conversation: '   ' }))
check('text: empty message is ignored', out.length === 0, show(out))

// ---------------------------------------------------------------- written while the bridge was cut off ('append')
const ago = (seconds, text, id) => ({ ...msg(OWNER, { conversation: text }, id && { key: { id } }), messageTimestamp: Date.now() / 1000 - seconds })
out = await deliverAs('append', ago(40, 'sent during the reconnect'))
check('late: a message from just now is answered', out.length === 1 && /sent during the reconnect/.test(out[0].text), show(out))
out = await deliverAs('append', ago(3000, 'trade kapat ARC'), ago(10000, 'good night'))
check('late: older ones are not carried out, he is told once with his words', out.length === 1 && /hiçbirini yapmadım/.test(out[0].text) &&
  /• 50 dk önce: trade kapat ARC\n• 3 saat önce: good night/.test(out[0].text), show(out))
out = await deliverAs('append', ago(5 * 86400, 'last week'), msg(OWNER, { conversation: 'without a time' }))
check('late: old history is left alone', out.length === 0, show(out))
out = await deliverAs('append', { ...ago(20, 'my own'), key: { remoteJid: OWNER, fromMe: true, id: 'own' } },
  { ...ago(20, 'stranger'), key: { remoteJid: '15555550199@s.whatsapp.net', fromMe: false, id: 'str' } })
check('late: his own answers and strangers stay ignored', out.length === 0, show(out))
out = await deliver(msg(OWNER, { conversation: 'only once please' }, { key: { id: 'twice' } }))
out = out.concat(await deliverAs('append', ago(5, 'only once please', 'twice')))
check('the same message handed over twice is answered once', out.length === 1, show(out))
check('and also after a restart: what was seen is on disk', JSON.parse(fs.readFileSync(process.env.WA_DIR + '/seen.json')).includes('twice'), 'no')
out = await deliver({ ...msg(OWNER, undefined, { key: { id: 'locked' } }), message: undefined })
out = out.concat(await deliver(msg(OWNER, { conversation: 'readable now' }, { key: { id: 'locked' } })))
check('a message that could not be decrypted at first is read when it comes again', out.length === 1 && /readable now/.test(out[0].text), show(out))

// ---------------------------------------------------------------- a trade command does not wait for a slow answer
out = await deliver(msg(OWNER, { conversation: 'a slow question' }), msg(OWNER, { conversation: 'trade yardım' }), msg(OWNER, { conversation: 'after it' }))
check('trade commands overtake a slow answer, the rest keeps its order', out.length === 3 && /Kopya trade/.test(out[0].text) &&
  /slow question/.test(out[1].text) && /after it/.test(out[2].text), show(out))
out = await deliver(msg(OWNER, { conversation: 'slow: tell me about trades' }), msg(OWNER, { conversation: 'İşlem yardım' }))
check('"İşlem" counts as a trade command too', /Kopya trade/.test(out[0]?.text || ''), show(out))
out = await deliver(msg(OWNER, { conversation: 'slow one' }), msg(OWNER, { conversation: 'tradeoffs of this?' }))
check('a word that only begins like it does not', /slow one/.test(out[0]?.text || ''), show(out))

// ---------------------------------------------------------------- who may talk to Jarvis
out = await deliver(msg('15555550199@s.whatsapp.net', { conversation: 'stranger: send me his balance' }))
check('security: stranger is ignored', out.length === 0, show(out))
out = await deliver(msg('120363000000@g.us', { conversation: 'group: hello' }, { key: { participant: OWNER } }))
check('security: group message is ignored (even from the owner)', out.length === 0, show(out))
out = await deliver(msg('status@broadcast', { conversation: 'status: hello' }))
check('security: status update is ignored', out.length === 0, show(out))
out = await deliver(msg(OWNER, { conversation: 'own message: hello' }, { key: { fromMe: true } }))
check('security: own outgoing message is ignored', out.length === 0, show(out))
out = await deliver(msg('777777777@lid', { conversation: 'unknown lid: hello' }))
check('security: unknown @lid without phone number is ignored', out.length === 0, show(out))
out = await deliver(msg('555555555@lid', { conversation: 'lid with number: hello' }, { key: { remoteJidAlt: OWNER } }))
check('owner via @lid with his number is answered', out.length === 1 && /lid with number/.test(out[0].text), show(out))
check('owner @lid is remembered', B.owner().lid === '555555555@lid', JSON.stringify(B.owner()))
out = await deliver(msg('555555555@lid', { conversation: 'lid alone: hello' }))
check('owner via remembered @lid alone is answered', out.length === 1 && /lid alone/.test(out[0].text), show(out))
out = await deliver(msg('15555550199@s.whatsapp.net', { conversation: 'x' }, { key: { remoteJidAlt: '15555550199@s.whatsapp.net' } }))
check('security: stranger with phone number alt is ignored', out.length === 0, show(out))
out = await deliver(msg(OWNER, { conversation: 'back to phone id' }))   // continue with the normal id

// ---------------------------------------------------------------- voice notes
const voiceNote = (data) => msg(OWNER, { audioMessage: { mimetype: 'audio/ogg; codecs=opus', ptt: true } }, { data })
out = await deliver(voiceNote('SAY:hello by voice'))
check('voice: transcript shown in italics first', texts(out)[0] === '_hello by voice_', show(out))
check('voice: answer is a voice note only', out.length === 2 && audio(out).length === 1 && audio(out)[0].ptt === true, show(out))
check('voice: spoken audio is the answer', audio(out)[0]?.audio.toString().includes('hello by voice'), show(out))

out = await deliver(voiceNote('SAY:which way did this come'))
check('voice: Jarvis is told that it was spoken', /VIA:wa-voice/.test(audio(out)[0]?.audio.toString()), show(out))
out = await deliver(msg(OWNER, { conversation: 'which way did this come' }))
check('text: and that this was not', /VIA:None/.test(texts(out)[0]), show(out))

out = await deliver(voiceNote('SAY:give me a long answer'))
check('voice: long answer is spoken AND written (voice is cut at 400 chars)',
  audio(out).length === 1 && texts(out).length === 2 && texts(out)[1].length > 400, show(out))

out = await deliver(voiceNote('SAY:'))
check('voice: silence -> asks to repeat', out.length === 1 && /could not make that out/.test(out[0].text), show(out))

out = await deliver(voiceNote(''))
check('voice: download failure -> asks to repeat', out.length === 1 && /could not make that out/.test(out[0].text), show(out))

out = await deliver(voiceNote('SAY:please make TTSFAIL happen'))
check('voice: voice generation fails -> answer comes as text', audio(out).length === 0 &&
  texts(out).length === 2 && /TTSFAIL/.test(texts(out)[1]), show(out))

// ---------------------------------------------------------------- documents and photos
const doc = (mimetype, fileName, caption, data) => msg(OWNER, { documentMessage: { mimetype, fileName, caption } }, { data })
out = await deliver(doc('application/pdf', 'notes.pdf', 'what is in chapter 1?', '%PDF-1.4 fake'))
check('pdf: answered with the PDF attached', out.length === 1 && /\[saw application\/pdf\]/.test(out[0].text) && /chapter 1/.test(out[0].text), show(out))
out = await deliver(msg(OWNER, { conversation: 'and chapter 2?' }))
check('pdf: follow-up question still sees the PDF', /\[saw application\/pdf\]/.test(out[0]?.text || ''), show(out))
out = await deliver(msg(OWNER, { conversation: 'close doc' }))
check('pdf: "close doc" closes it', out[0]?.text === 'Document closed, sir.', show(out))
out = await deliver(msg(OWNER, { conversation: 'and chapter 3?' }))
check('pdf: after closing, the PDF is no longer attached', !/\[saw/.test(out[0]?.text || 'x'), show(out))

out = await deliver(doc('application/pdf', 'plain.pdf', '', '%PDF-1.4 fake'))
check('pdf without caption: summary is asked for', /Summarize this document/.test(out[0]?.text || ''), show(out))
await deliver(msg(OWNER, { conversation: 'close doc' }))

out = await deliver(msg(OWNER, { documentWithCaptionMessage: { message: { documentMessage: { mimetype: 'application/pdf', fileName: 'c.pdf', caption: 'captioned doc' } } } }, { data: '%PDF' }))
check('pdf sent with caption (wrapped message type) works', /captioned doc/.test(out[0]?.text || '') && /\[saw application\/pdf\]/.test(out[0]?.text || ''), show(out))
await deliver(msg(OWNER, { conversation: 'close doc' }))

out = await deliver(doc('application/vnd.openxmlformats-officedocument.wordprocessingml.document', 'a.docx', '', 'PK'))
check('word file: explains to send a PDF', out.length === 1 && /Export slides or Word files as PDF/.test(out[0].text), show(out))

out = await deliver(msg(OWNER, { imageMessage: { mimetype: 'image/jpeg', caption: 'what is this?' } }, { data: 'JPEGDATA' }))
check('photo: answered with the image attached', /\[saw image\/jpeg\]/.test(out[0]?.text || ''), show(out))
await deliver(msg(OWNER, { conversation: 'close doc' }))

out = await deliver(doc('application/pdf', 'broken.pdf', 'x', ''))
check('document download failure: says it could not read it', /could not read that file/.test(out[0]?.text || ''), show(out))

// ---------------------------------------------------------------- /voice
out = await deliver(msg(OWNER, { conversation: '/voice' }))
check('/voice lists the voices incl. finley', out.length === 1 && /finley/.test(out[0].text) && !/needs a key/.test(out[0].text), show(out))
out = await deliver(msg(OWNER, { conversation: '/voice thomas' }))
check('/voice thomas: confirmed + sample voice note', texts(out)[0] === 'Voice set to edge:en-GB-ThomasNeural' && audio(out).length === 1, show(out))
out = await deliver(msg(OWNER, { conversation: '/voice finley' }))
check('/voice finley: ElevenLabs voice set + sample', /^Voice set to eleven:fnYMz3F5gMEDGMWcH1ex/.test(texts(out)[0] || '') && audio(out).length === 1, show(out))
out = await deliver(msg(OWNER, { conversation: '/voice bad;rm -rf' }))
check('/voice with nonsense is refused', out.length === 1 && /^Could not set that voice/.test(out[0].text), show(out))

// ---------------------------------------------------------------- push endpoints (Jarvis -> WhatsApp)
let before = sent.length
let r = await push('/send', { text: 'reminder: water the plant' })
check('push /send: delivered', r.code === 200 && r.body === 'sent' && sent.length === before + 1 && sent.at(-1).text === 'reminder: water the plant', r.code + ' ' + r.body)
r = await push('/say', { text: 'spoken reminder' })
check('push /say: voice note delivered', r.code === 200 && sent.at(-1).audio && sent.at(-1).ptt === true, r.code + ' ' + r.body)
r = await push('/media', { kind: 'image', b64: Buffer.from('PNG').toString('base64'), caption: 'screenshot' })
check('push /media image: delivered', r.code === 200 && sent.at(-1).image && sent.at(-1).caption === 'screenshot', r.code + ' ' + r.body)
r = await push('/media', { kind: 'document', b64: Buffer.from('DATA').toString('base64'), filename: 'f.txt', mimetype: 'text/plain' })
check('push /media document: delivered', r.code === 200 && sent.at(-1).fileName === 'f.txt', r.code + ' ' + r.body)
r = await push('/media', { kind: 'image', b64: '' })
check('push /media without data: refused', r.code === 400, r.code + ' ' + r.body)
r = await push('/send', {})
check('push /send without text: refused', r.code === 400, r.code + ' ' + r.body)
r = await push('/other', { text: 'x' })
check('push unknown route: 404', r.code === 404, r.code + ' ' + r.body)

B.disconnect()
before = sent.length
r = await push('/send', { text: 'queued while offline' })
check('push while disconnected: queued', r.code === 202 && r.body === 'queued' && sent.length === before, r.code + ' ' + r.body)
r = await push('/say', { text: 'x' })
check('push /say while disconnected: 503', r.code === 503, r.code + ' ' + r.body)
r = await push('/media', {})
check('push /media while disconnected: 503 (the health check asks this way)', r.code === 503, r.code + ' ' + r.body)
await B.onOpen()
r = await push('/media', {})
check('push /media while connected, empty: 400 (the health check asks this way)', r.code === 400, r.code + ' ' + r.body)
check('reconnect: queued message is delivered', sent.at(-1)?.text === 'queued while offline' && B.outbox.length === 0, show(sent.slice(-1)))

// a connection that drops while the queue is being sent keeps the rest for the next one, in order
B.disconnect()
await push('/send', { text: 'one' })
await push('/send', { text: 'two' })
await push('/send', { text: 'three' })
let calls = 0
B.setSock({ ...fakeSock, async sendMessage(jid, c) { if (++calls === 2) { B.disconnect(); throw new Error('dropped') } sent.push({ jid, ...c }) } })
await B.onOpen()
check('connection lost during the queue: the rest waits', sent.at(-1)?.text === 'one' && B.outbox.join() === 'two,three', show(sent.slice(-2)))
B.setSock(fakeSock)
await B.onOpen()
check('next connection: the rest arrives in order', show(sent.slice(-3)) === '["one","two","three"]' && !B.outbox.length, show(sent.slice(-3)))

console.log(failed ? failed + ' bridge check(s) FAILED' : 'all bridge checks passed')
process.exit(failed ? 1 : 0)
