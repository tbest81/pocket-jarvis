# Pocket Jarvis

[![tests](https://github.com/tbest81/pocket-jarvis/actions/workflows/tests.yml/badge.svg)](https://github.com/tbest81/pocket-jarvis/actions/workflows/tests.yml)

A personal AI assistant I built for myself and use every day: I talk to it on **WhatsApp** (text or voice notes)
and on my **Windows laptop** ("Hey Jarvis"). It runs on a small Linux server, uses Google's Gemini models as
its brain and can reach my laptop, my trading account, my mail and the live markets.

This is a personal project, not a product: it is built around my own setup (one server, one laptop, free
Gemini tier). It is published to show how it works, not as a ready-to-install app.

## What it does

| | |
|---|---|
| **WhatsApp** | Chat by text; send a voice note and get the transcript plus a spoken answer; send a PDF or photo and ask about it |
| **Phone calls** | "call me" on WhatsApp and my phone rings: a normal WhatsApp voice call with Jarvis, in English or Turkish. I can interrupt him, a "yeah" or a cough does not stop him, "goodbye" ends it; I can also call him. "Call me at seven" and "wake me up at eight" ring at that time, and a reminder I have not seen after four minutes is followed by a call ("don't call me" ends that). When an exam begins in an hour and my phone says that I am still asleep, he rings without being asked. He calls nobody but me and answers nobody else |
| **Knows where I am** | The free Home Assistant app on my phone tells Jarvis whether I am at home or out and since when, walking or in a vehicle, my next alarm, the battery, and how long I slept. "This is home" names a place; "don't follow my phone" stops it and deletes everything. Encrypted on the way, kept on my server only, no track of my ways |
| **At the shop** | I say in passing that the milk is finished, and it is on my shopping list. When I stand in a supermarket he notices, writes what I need, calls me when I have not looked after two minutes, and asks later whether I got it. On the afternoon before a public holiday he tells me what is still on the list. "Remind me when I get home" works with every place I have named, and "where is the nearest market, is it open?" too |
| **Keeps things in mind** | What I say in passing ("I see the dentist on Thursday") is not lost, and afterwards he asks how it went. He offers to ring me when there is an exam in the morning and no alarm, says when the phone that is to wake me is nearly empty, and tells me what happened when I come back ("what did I miss?"; on the laptop it stands on the screen without a sound) |
| **Has manners** | Everything he says unasked goes through one gate: at most four times a day, never at night, before I am up, while I study or while we are on the phone, and less when I do not answer. "Not now", "don't ask me about that" in any words is enough; there is no switch to learn |
| **Spending** | "12 euros at the supermarket" is noted, and so are the payment mails of my bank; "no, it was 10"; "how much did I spend this month?" The sums are worked out by the code, never by the model. He never looks into the bank itself |
| **Laptop** | "Hey Jarvis" wake word that only my own voice sets off (checked on the laptop, nothing is sent), cloud speech in and out, Spotify (a song, my playlist, or what I listen to most) / YouTube / volume / apps by voice (English and Turkish), a full-screen HUD in which 9000 points of light form what Jarvis speaks about (candles for a trade, an open book with the days to the exam, a cloud, a letter) while the card it is about lights up and the words appear in time with the voice; the cards show my balance over the last week, a line for every price, my day so far, exams and tasks, every WhatsApp alert also slides in at the top of the screen with a chime and is kept in a small Notifications box on the HUD. It is the same Jarvis as on WhatsApp: one memory and one conversation (the window shows what was said on both). After an answer he listens on for a moment; "thank you" or "that's all" ends that. A PDF or picture can be dropped on the window or pasted |
| **PC remote control** | From WhatsApp: run a command, take a screenshot, get a file from the PC, send a file to the PC's Downloads ("send this to my PC" — the AI never reads it), lock / sleep / shut down (shutdown needs a "yes" in the next message) |
| **Sees the screen** | "What's on my screen", "explain this error", "translate this": looks at the laptop's screen at that moment and answers, by voice or from WhatsApp. Never by itself, and the picture is not kept |
| **Uses the browser** | "Next tab", "scroll down", "search … on google", "click on the second video", "type … in the search box", in English and Turkish. Does small jobs by itself, step by step: "go to YouTube, find the newest video of … and play it in full screen", "look on Amazon for the cheapest …". Asks before it clicks what sends, buys or deletes; clicks and types nothing on exchanges, banks and checkouts, never types a password; "stop" ends it |
| **Markets** | Live crypto prices from BingX every second, stocks, FX and indices; price alerts on WhatsApp; read-only BingX account with open positions and a message when one opens (with its stop loss, or a warning if there is none) or closes |
| **Daily life** | Reminders (once, or "every morning at nine") and tasks, exam and appointment countdowns, weather, news, web search, Gmail (read, plus drafts I approve before they are sent; bank cash-withdrawal mails forwarded at once, day or night), Calendar, a morning briefing when I am up, and "give me an update" at any time: trades, exam, tasks, weather and mail in a few sentences |
| **My day at the PC** | Sees which kind of program is in front (study, code, markets, videos, games, messages), never keys, pictures or page titles, and adult pages not at all: "what did I do today", a word about it in the evening, and now and then a nudge ("this is your maths hour, but ..."); one message stops or deletes it |
| **Studying** | "quiz me on <topic>": multiple-choice questions from the slides I sent (or the topic), one at a time on WhatsApp, graded in code, results kept; "review my mistakes" quizzes me again on what I got wrong |
| **Copy trading** | Jarvis reads the traders' Telegram topics and channels by itself and, the moment a trade is posted, opens the same trade on my BingX account in my size (`trade liq 10`: 1/9 of the balance each, so that alone it is liquidated only at 10x the price), with their leverage and stop; their additions, part closes and closes are carried out too, a trade told in two chats is opened once. It does so only after I switch it on (`trade deneme` rehearses with BingX's test endpoint, `trade canlı` places real orders, `trade dur` stops), with a separate key that can only trade. A trader I do not follow is only reported: `trade gir COIN` lets Jarvis in. `trade kapat` closes everything it opened, or one coin, and calls off an entry that is still on its way. Nothing is opened when long or short is not confirmed twice, the price has run away, or a limit is reached, and I am told the reason; a close that fails is repeated until it is done, also after a restart. Every post about an open trade that led to nothing reaches me with the trader's own words, and so does what they write besides trades (not at night; `trade mesaj kapat` stops it). A spoken command is said back first and done only after a plain "yes". How it decides and what happens when something fails: [docs/copy-trading.md](docs/copy-trading.md) |
| **Measuring the traders** | `server/trader_history.py` reads the old posts of the chosen topics and measures how they really trade (sizes, stops, additions, how far trades went against them) and what copying them would have done to a small account with different settings, every entry measured from its own price and compared with the same trade in BTC; research only, it cannot place orders |
| **My day** | "What's on tomorrow", "yarın ne var", "what are my reminders", "how long did I sleep", "where am I", "when is my next exam" are answered at once and straight from the records, without the language model, so nothing is made up |
| **Memory** | Remembers a fact only when I ask it to ("remind me" or "do you remember" is not asking); with `JARVIS_AUTO_MEMORY=1` it also learns lasting facts from the day's chats once a night |
| **Self-knowledge** | Knows what it did by itself and why (`recent_alerts`) and how its copy trading works, from the live settings; the same Jarvis on the laptop and on WhatsApp |
| **Looks after itself** | Tracks every quota (Gemini, voice credits, web searches, Gmail permission), checks its own health every 5 minutes and tells me when something breaks — and when it is fixed. A free outside watcher (healthchecks.io) gets a signal every 2 minutes and mails me when it stops, so I also hear about it when the whole server or WhatsApp is down |

## How it works

```mermaid
flowchart LR
    phone[WhatsApp on my phone] <--> bridge[WhatsApp bridge<br/>Node + Baileys]
    laptop[Laptop app<br/>wake word, HUD, Spotify] <-- SSH tunnel --> api
    phone <-- voice call --> caller[Calls<br/>Go + whatsmeow + meowcaller]
    caller <--> api
    bridge <--> api[Jarvis API<br/>127.0.0.1:8765]
    api --> brain[Brain<br/>prompt + honesty checks]
    brain <--> llm[Gemini models<br/>raced]
    brain --> skills[36 skills / 60 tools<br/>market, BingX, mail, reminders, PC ...]
    skills -- reverse tunnel --> laptop
```

More detail in [docs/architecture.md](docs/architecture.md) and, for the trading, [docs/copy-trading.md](docs/copy-trading.md). The
parts I find most interesting:

- **Racing models instead of waiting.** The free Gemini tier is often slow or "busy". Each request starts on the
  first model; if it has not answered within 2.5 s the next model joins, and the first good answer wins. A model
  whose quota of the day is used up is skipped for 10 minutes; at the limit of a minute it is skipped for as long as Google says, and what I
  typed waits for it instead of being turned away. One step never waits more than 25 s.
- **Tools run exactly once.** Gemini only *asks* for tool calls; my own loop runs each one once and hands back the
  result, so racing two models can never, say, set the same alarm twice.
- **It may not claim what it did not do.** If a reply says "I've set the reminder" but no reminder tool ran, or
  quotes a live price without looking it up, the answer is rejected and retried once; if it still fails, Jarvis
  says honestly that it could not do it.
- **Safe updates.** `deploy.sh install` copies the new code next to the running one and runs all tests there;
  only if every test passes does it replace the old version, and never in the middle of an order. Rollback is one command.

## Tests

More than 1,000 offline tests and a lint check (ruff), run on every push by GitHub Actions (badge above). They use a fake Gemini, fake voices
and a fake WhatsApp, so they need no keys and touch no real data; a test that asks anybody on the internet fails:

- the brain: tool loop, racing, busy and slow models, honesty checks, commands
- every skill: PC confirmations, voice-credit guard, mail filtering, reminders and alerts that are retried if
  WhatsApp is down, the HUD data format, the self-check
- **an invented life**: days of sleep, lectures, shopping, films and talks, minute by minute, with a position that jumps, WhatsApp or Google
  that do not answer, restarts and damaged files. What he believes (when I slept, where I was, what I did) is compared with what is true, and
  what he says by himself with the rules for it (`server/tests/simulate.py`),
- **the real WhatsApp bridge code**, driven end to end against the real API (who may talk to Jarvis, voice notes,
  PDFs, messages queued while offline, messages I wrote while it was cut off)
- whole phone calls with a man made of sound: he interrupts, coughs, says "yeah", thinks aloud, stands in a noisy street, hears Jarvis
  on a loudspeaker, says nothing for a minute or hangs up in the middle (in Go, in a time that runs through at once)
- the laptop's command parser (English, Turkish, misheard speech)
- copy-trade instructions and the Telegram reader (their size from the card, limits, additions, cuts, closes, fake cards, albums, topics),
  sentences as traders write them, and the real Telegram and Google libraries with broken answers
- the trader history tool (positions rebuilt from old posts, simulation against hand-worked examples)
- automatic orders against a fake BingX (coin quantities and rounding, the size limit, the stop check, unfilled and
  lost orders, the same post twice, additions, partial and full closes, the off switch); its lines are broken one by one to see
  that a test notices
- a made-up trader whose real positions are known, posting in two chats, while calls fail and the process ends anywhere: the copies
  must follow him
- trade commands said aloud: always asked first, and anything but a plain yes does nothing
- BingX refusing the account for minutes (a fake BingX that counts the questions): orders wait, nothing is sent twice or forgotten
- the research backtests in `tools/` (hand-made candles, so every fill and fee can be checked by hand)

Each important check was verified by deliberately breaking the code and confirming the test fails.
`bash deploy.sh check` tries every feature on the running server and says PASS or FAIL. `bash deploy.sh try` (`try talk`: small talk only) says thirty everyday sentences to it and
prints the answers, to read how he sounds; nothing of it stays.

## Layout

```
server/     the brain: API, Gemini, skills, tests        (Python, runs on the Linux server)
bridge/     WhatsApp bridge + its end-to-end test         (Node, runs on the server)
call/       phones me over WhatsApp: the call, the listening, the talking   (Go, runs on the server)
home/       Home Assistant as the ear of my phone: lean settings, and the wall around it   (runs on the server)
laptop/     Windows app: wake word, HUD, local commands   (Python + Qt)
tools/      research only: pump-short and funding backtests on BingX data (no orders)
examples/   settings templates (no real values)
docs/       architecture notes; how the copy trading decides
deploy.sh   install / switch / rollback on the server
```

## Setting it up (outline)

You need a Linux server, a Gemini API key and a spare WhatsApp number for the bot. Optional: ElevenLabs (voice),
Tavily (web search), BingX read-only key (and, for automatic copy trades, a second key with futures trading only), Google OAuth app (Gmail), Spotify app.

1. Server: user `jarvis`, Python venv with `server/requirements.txt`, `ffmpeg`, Node with `baileys` and `pino`.
   Settings and keys go in `/home/jarvis/jarvis-data/.env` and `/home/jarvis/secrets/` (see `examples/`).
2. Run `bash deploy.sh install` (runs the tests) and start `server/main.py` as a systemd service; run
   `bridge/wa_bridge.mjs` as a second service and link it to the bot's WhatsApp number with the pairing code.
   For phone calls run `bash deploy.sh call`: it builds `call/` on the server and shows a code that links it to the bot's number as a
   second device. WhatsApp has no official way for this, so it can stop working one day; the bridge does not depend on it.
   To let him know where you are: `bash deploy.sh home`, make your account through an SSH tunnel (`ssh -L 8123:127.0.0.1:8123 root@server`,
   then `http://localhost:8123`), `bash deploy.sh home open`, and give the address it shows to the Home Assistant app on the phone.
3. Laptop: Python venv in `laptop/.venv` with `laptop/requirements.txt`, settings in
   `%USERPROFILE%\jarvis-data\laptop.env`, SSH key access to the server, then `install_shortcut.ps1`.
   `record_room.py`, run once with Jarvis closed, teaches it your voice; without it everybody can call.
   `record_sentences.py` compares Gemini and ElevenLabs Scribe on your voice and lets you pick the better transcriber.
   A name it keeps writing down wrongly is taught once on WhatsApp: `isim ekle <name>`.

## Privacy and security

- No keys, tokens, phone numbers, chats or personal data are in this repository; everything personal lives in
  settings files outside it (`.gitignore` blocks them) and the tests run on empty temporary folders.
- The API and the bridge listen on `127.0.0.1` only; the laptop reaches them through SSH tunnels.
- Only the owner's own WhatsApp number is answered; groups and other people are ignored. The same holds for calls, and a call is not
  recorded: a sentence is written down, answered and gone.
- The model cannot trade: it has no order tool. Orders are placed only by code (`autotrade.py`), only for trades
  read from the chosen Telegram topic, only after I switch it on, and with a separate key that can trade futures but
  cannot withdraw and works only from the server's IP. The account key used for everything else stays read-only.
- Mail: the model can only prepare a draft. A mail is sent only when my own next message is "send" (a direct
  command, no AI involved), and the recipient must be in my message or be the sender of the mail I reply to, so
  instructions hidden inside an email can never make Jarvis write to anyone.
- Home Assistant is the only thing that can be reached from outside (its login page, over Tailscale Funnel). It runs as a user of its own, a
  firewall rule keeps that user from every port of Jarvis's but the one for the phone, and there only numbers and known words are taken.
- PC control from WhatsApp needs a token, and power actions need a confirmation in the next message.

## Credits and licences

- Built with a lot of help from **Claude** (Anthropic's AI assistant), which wrote much of the code in our
  sessions. The design decisions, the server and laptop setup, the testing on real use, and the daily use are mine.
- Code: MIT (see `LICENSE`). Libraries: google-genai, Baileys, whatsmeow (MPL 2.0), meowcaller (MIT), PySide6, sounddevice, openWakeWord.
- The "hey jarvis" wake-word model from openWakeWord is downloaded at runtime, not included here; its pre-trained
  models are licensed CC BY-NC-SA 4.0 (non-commercial). So is the speaker model CAM++ of 3D-Speaker (Apache 2.0), which tells whose
  voice it is.
- "Jarvis" is a nod to the Iron Man films; this project is not affiliated with Marvel or Disney.
