"""Text rules: misheard words, command patterns, and turning an answer into something worth speaking."""
import random
import re

from common import log

SPEAK_MAX = 650     # 400 cut normal answers mid-way (24 Dec); longer ones end with a pointer to the screen
HALLUC = {"thank you", "thanks for watching", "thank you for watching", "thanks for listening", "please subscribe",
          "subscribe", "see you next time", "see you in the next video", "thanks",
          "you", "bye", "okay", "so", "yeah", "hmm", "uh", "oh", "um"}


def made_up(text, seconds):
    """More words than anybody can say in this time: the transcriber invented them. 30 Dec: 1.7 s after "pause", the last second of it
    silence, became "can you find the lyrics for the song ...?". On the 432 sentences in voice.log this finds 14, all of them such
    inventions ("I'll see you in the next video"). A recording ends with a second of silence."""
    return len(text.split()) > 3 + 5 * max(0.0, seconds - 1.0)


YES_NO_RE = re.compile(r"(?:yes|yeah|yep|sure|do it|go ahead|confirm|no|nope|cancel|evet|tamam|olur|yap|hayır|hayir|iptal)"
                       r"(?:,? (?:please|sir|jarvis))?", re.I)
SHORT_CMD_RE = re.compile(r"(?:pause|stop|resume|continue|next|skip|previous|louder|quieter|"
                          r"volume (?:up|down|\d{1,3}(?: ?(?:%|percent))?)|close (?:the )?doc\w*|wake up(?: jarvis)?|"
                          r"durdur|duraklat|dur|devam(?: et)?|sonraki(?: şarkı)?|geç|önceki|sesi? (?:aç|kıs|\d{1,3}))",
                          re.I)
CLOSE_DOC_RE = re.compile(r"^\W*(?:please\s+)?(?:close|clear|forget|end|drop)\W+(?:the\s+|that\s+|this\s+)?"
                          r"(?:doc|docs|dock|doc\.|document|dodge|pdf|file|duck)\b", re.I)

# "Okay, thank you Jarvis", "that's all for today", "teşekkürler, bu kadar": the talk is over, and he listens again only when he
# is called (29 Dec: thanked, he kept listening and answered a "meow"). The whole sentence must be made of such words, so
# "thanks, and what about ARC?" goes on.
_OVER = [
    (r"good ?night|i(?:'?m| am) (?:going|off) to (?:bed|sleep)|iyi geceler|iyi uykular", ["Good night, sir."]),
    (r"good ?bye|bye(?:[ -]bye)?|see you(?: later| soon| tomorrow)?|(?:talk|speak) to you (?:later|soon|tomorrow)|bay ?bay"
     r"|g[öo]r[üu][şs][üu]r[üu]z|ho[şs][çc]a ?kal|kendine iyi bak", ["Goodbye, sir.", "Until later, sir."]),
    (r"thanks?(?: you| u)?(?: (?:very|so) much| a lot)?|(?:i )?appreciate it|te[şs]ekk[üu]r(?:ler| ederi[mz])?|sa[ğg] ?ol(?:un)?"
     r"|eyvallah", ["Anytime, sir.", "My pleasure, sir.", "You are welcome, sir."]),
    (r"that(?:'?s| is|'?ll be| will be) (?:all|it|enough)|nothing(?: else| more)?|(?:i'?m|i am|we'?re|we are) (?:done|finished)"
     r"|never ?mind|enough|stop listening|(?:you can )?(?:go to sleep|rest|go now)|shut down|bu kadar|hepsi bu(?: kadar)?"
     r"|ba[şs]ka (?:bir ?[şs]ey )?yok|yeter(?:li)?|bo[şs] ?ver|dinleme(?:yi (?:b[ıi]rak|kes|bitir|kapat))?|(?:sohbet|konu[şs]ma) bitti"
     r"|sus(?:abilirsin)?|shut up|be quiet|go away", ["Very well, sir."])]
_IN_TURKISH = {"Good night, sir.": ["İyi geceler, sir."], "Goodbye, sir.": ["Görüşürüz, sir."], "Anytime, sir.": ["Rica ederim, sir.",
        "Ne demek, sir."],
               "Very well, sir.": ["Tamam, sir."]}
_TURKISH = re.compile(r"te[şs]ekk|\bsa[ğg] ?ol|eyvallah|\biyi (?:gece|uyku)|g[öo]r[üu][şs]|ho[şs][çc]a|kendine|bu kadar|hepsi "
                      r"bu|\byok|yeter|bo[şs] ?ver|"
                      r"dinleme|sohbet|konu[şs]|\bsus", re.I)
# only right after an answer: when he calls for it, he may mean a tab
_CLOSE = r"kapat(?:abilirsin)?|konu[şs]may[ıi] (?:kapat|bitir|kes)|close|turn off"
_AROUND = (r"ok(?:ay)?|alright|all right|great|perfect|nice|good(?: job| work)?|cool|well(?: done)?|got it|no|so|oh|then|and"
           r"|for (?:now|today|tonight|that|everything|your (?:help|time)|the help)|sir|man|bro|buddy|my friend"
           r"|tamam(?:d[ıi]r)?|peki|dedi[kmğ]\w*|ya+|lan|abi|art[ıi]k|hadi|i[şs]te|neyse"
           r"|g[üu]zel|s[üu]per|kanka|knk|[şs]imdilik|bug[üu]nl[üu]k|hay[ıi]r|[çc]ok|o zaman|her [şs]ey i[çc]in")


def ends(text):
    """Does he say goodbye in the last sentence, after something else? "Wake me at ten. Thanks." is done, and then he listens no longer.
    2 Jan: "O kadar bilmiyoruz. Teşekkürler şimdilik." was answered, and he listened on until he was thanked once more."""
    last = [s for s in re.split(r"(?<=[.!?…])\s+", text.strip()) if re.search(r"\w", s)][-1:]
    return bool(last) and "?" not in last[0] and farewell(last[0], True) is not None


def farewell(text, after_answer=False):
    """What to say when he ends the talk with this sentence, or None when he does not."""
    said = WAKE_RE.sub("sir", text.replace("’", "'")).replace("İ", "i").strip()
    if after_answer and re.fullmatch(r"\W*(?:(?:%s|%s)(?:\W+|$))+" % (_CLOSE, _AROUND), said[:100], re.I) and re.search(
            r"\b(?:%s)\b" % _CLOSE, said, re.I):
        return "Very well, sir." if re.search(r"close|turn", said, re.I) else "Tamam, sir."
    if len(said) > 100 or not re.fullmatch(r"\W*(?:(?:%s|%s)(?:\W+|$))+" % ("|".join(w for w, _ in _OVER), _AROUND), said, re.I):
        return None
    answers = next((some for words, some in _OVER if re.search(r"\b(?:%s)\b" % words, said, re.I)), None)
    return answers and random.choice(_IN_TURKISH[answers[0]] if _TURKISH.search(said) else answers)


def _local_failed(t):
    return t.startswith(("Something went wrong", "I could not", "I found nothing", "My YouTube", "I cannot"))


# "Yes, Jarvis", "okay, Jarvis", "thank you, Jarvis" are said to him, or about him, but call nobody (1 Jan: "yes, Jarvis" into the phone
# woke the laptop). The little detector cannot tell them from "hey jarvis", the written words can. What may be a misheard "hey" counts.
_NO_CALL = re.compile(r"(?:^|[^\w'’])(?:yes|no|nope|ok|okay|alright|thanks|thank you|you|the|my|this|that|about|with|for|to|of|and|is|"
                      r"called|named|love|evet|hay[ıi]r|yok|tamam|sa[ğg] ?ol|te[şs]ekk[üu]rler|benim|bizim|bu|[şs]u|ve|ile|bence|i[şs]te)"
                      r"[\s,]+$", re.I)


def call_only(raw):
    """What was written down after a wake-up, or nothing when he was not called in it."""
    m = WAKE_RE.search(raw or "")
    if m and _NO_CALL.search(raw[:m.start()]):
        log("not called, he only said the name:", raw[:60])
        return ""
    return raw


WAKE_RE = re.compile(r"\b(jarvis|jarvas|jervis|garvis|jarvus|harvis|jairus|jarvish|jarves|jarvez|jarvice|jarvic|gervis|jervas)\b", re.I)

# Whisper often garbles longer/less-common crypto terms into real dictionary
# words it knows ("Ethereum" -> "Eterio"/"Aeternium"). A blind fuzzy-match
# against a coin-name list was tried and rejected here: it also mis-fires on
# ordinary words ("reminder" -> "render" at 0.86 similarity, "weather" ->
# "tether" at 0.77, "please" -> "pepe" at 0.60), which would silently break
# unrelated commands like setting reminders. So this uses two safer layers
# instead: (1) exact ticker-word matching, only applied when the sentence
# already contains a clear crypto-context word, and (2) an explicit, easily
# extended list of mishearings actually observed in voice.log. It won't catch
# every possible coin sight-unseen, but it never corrupts unrelated commands,
# and extending it when a new coin trips it up is a one-line addition.
# Only tickers that aren't also ordinary Turkish/English words, so they never
# get pulled out of a song title, a Turkish sentence, or any other command
# ("sol"=left, "ada"=island, "ton", "dot", "uni", "sui", "sei", "atom", "link"
# are all real words in everyday use and were deliberately left out).
_COIN_TICKERS = {
    "btc": "bitcoin", "eth": "ethereum", "xrp": "ripple", "doge": "dogecoin",
    "ltc": "litecoin", "avax": "avalanche", "matic": "polygon", "trx": "tron",
    "shib": "shiba inu", "xmr": "monero", "xlm": "stellar",
    "bnb": "binance coin", "usdt": "tether", "usdc": "usd coin",
}
_CRYPTO_TRIGGERS = {"price", "worth", "coin", "crypto", "trading", "chart", "ath",
                     "portfolio", "position", "pump", "dump", "buy", "sell", "token",
                     "market", "ticker", "value", "bingx", "futures"}
_MISHEAR = {
    r"\b(eterio|etherio|aeternium|aeterium|etherium|etherum|ethirium|atherium|a theorem|a theorum|ether ium)\b": "ethereum",
    r"\bbit coin\b": "bitcoin",
    r"\b(prayer|praise|prize)\b": "price",
    r"\ba+\.?a+\.?t+\.?h+\.?\b": "ATH",
    r"\ball time high\b": "ATH",
    r"\bonun olsun\b": "on olsun",                 # "yok, 10 olsun", said of an alarm (2 Jan)
}


# "Play Uzi's, uh, newest video": ElevenLabs writes down every "uh", and with it no command was recognised (30 Dec)
_UH = re.compile(r"\s*,?\s*\b(?:u+h+m*|u+m+|e+rm+|h+m+|ı+h+|ıı+|ee+)\b\s*[,.…]*\s*", re.I)


def _fix_misheard(text):
    without = _UH.sub(" ", text).strip()
    text = without if len(without.split()) > 1 else text                 # ("Uh-huh" alone is a word)
    lower = text.lower()
    has_crypto_context = any(re.search(r"\b" + re.escape(t) + r"\b", lower) for t in _CRYPTO_TRIGGERS)
    if has_crypto_context:
        words = text.split()
        for idx, w in enumerate(words):
            m = re.match(r"^([A-Za-z]+)([’']s)?[,.!?]*$", w)
            if m and m.group(1).lower() in _COIN_TICKERS:
                words[idx] = _COIN_TICKERS[m.group(1).lower()] + (m.group(2) or "")
        text = " ".join(words)
    for pat, repl in _MISHEAR.items():
        text = re.sub(pat, repl, text, flags=re.I)
    return text


def _speakable(t):
    t = re.sub(r"[*_`#]+", "", t)
    t = re.sub(r"\s*,\s*sir\s*,", ",", t, flags=re.I)
    t = t.strip()  # sir-once
    if t and not re.search(r"\bsir\b", t, flags=re.I):
        m = re.search(r"[.!?]*\s*$", t)
        end = m.group(0).strip() or "."
        body = t[: len(t) - len(m.group(0))].rstrip(" ,;:")
        t = body + ", sir" + end
    return t


# what the transcriber writes when there was no real speech ("<noise>", "[inaudible]", "(silence)")
NONSPEECH = re.compile(r"^\W*(?:[<\[(][^>\])]*[>\])]|noise|silence|inaudible|unintelligible|music|no speech)?\W*$", re.I)


def _tts_chunks(text):
    """Split into sentences, merging very short ones, so the first one can play sooner."""
    parts = [x for x in re.split(r"(?<=[.!?])\s+", text) if x.strip()]
    chunks = []
    for part in parts:
        if chunks and len(chunks[-1]) < 40:
            chunks[-1] += " " + part
        else:
            chunks.append(part)
    return chunks or [text]


def spoken_part(text):
    """What is read aloud: all of it, or for a long answer its first sentences and then a short pointer to the
    screen, so it never just stops mid-thought (the whole answer is in Recent; saves voice credits)."""
    if len(text) <= SPEAK_MAX:
        return text
    cut = text[:SPEAK_MAX]
    end = max(cut.rfind(". "), cut.rfind("! "), cut.rfind("? "))
    head = cut[:end + 1] if end > SPEAK_MAX // 3 else cut.rsplit(" ", 1)[0] + "..."
    turkish = any(ch in text for ch in "çğışöüÇĞİŞÖÜ")
    return head + (" Devamı ekranda, sir." if turkish else " The rest is on the screen, sir.")
