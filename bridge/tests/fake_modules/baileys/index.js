// Stand-in for the real Baileys library in tests: the bridge never connects; media bytes come from msg._data.
export default function makeWASocket() { throw new Error('tests never connect to WhatsApp') }
export async function useMultiFileAuthState() { return { state: {}, saveCreds() { } } }
export const DisconnectReason = { loggedOut: 401 }
export const Browsers = { ubuntu: (b) => ['Ubuntu', b, '1'] }
export async function downloadMediaMessage(msg) {
  if (!msg._data) throw new Error('media download failed')
  return Buffer.from(msg._data)
}
